"""Tesseract OCR wrapper returning text lines with a confidence in [0, 1]."""
import os
import shutil
from dataclasses import dataclass

from PIL import Image, ImageOps

from ..config import settings

# Where the Windows installers put Tesseract when it is not added to PATH.
_WINDOWS_DEFAULTS = [r"C:\Program Files\Tesseract-OCR\tesseract.exe",
                     r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
                     os.path.expandvars(r"%LOCALAPPDATA%\Programs\Tesseract-OCR\tesseract.exe")]


def _tesseract_cmd() -> str | None:
    if settings.tesseract_cmd:
        return settings.tesseract_cmd
    if shutil.which("tesseract"):
        return None  # on PATH: pytesseract finds it itself
    return next((p for p in _WINDOWS_DEFAULTS if os.path.isfile(p)), None)


@dataclass
class Line:
    text: str
    confidence: float  # mean word confidence of the line, 0..1
    words: list[tuple[str, float]] | None = None  # (word, confidence 0..1)

    def conf_until(self, end: int) -> float:
        """Mean confidence of the words that make up text[:end] (label and value, not trailing columns)."""
        if not self.words:
            return self.confidence
        pos, confs = 0, []
        for w, c in self.words:
            if pos >= end:
                break
            confs.append(c)
            pos += len(w) + 1
        return round(sum(confs) / len(confs), 4) if confs else self.confidence


class OcrUnavailable(RuntimeError):
    pass


def _tess():
    try:
        import pytesseract
    except ImportError as exc:  # pragma: no cover
        raise OcrUnavailable("pytesseract is not installed") from exc
    cmd = _tesseract_cmd()
    if cmd:
        pytesseract.pytesseract.tesseract_cmd = cmd
    try:
        pytesseract.get_tesseract_version()
    except Exception as exc:
        raise OcrUnavailable(
            "Tesseract OCR is not installed or not on PATH. Install it, or set TESSERACT_CMD, "
            "or set VLM_PROVIDER=mock to run without OCR.") from exc
    return pytesseract


def _prepare(img: Image.Image) -> Image.Image:
    g = ImageOps.grayscale(img)
    # Tesseract works best around 300 dpi; upscale small photos.
    if g.width < 1400:
        scale = 1400 / g.width
        g = g.resize((int(g.width * scale), int(g.height * scale)), Image.LANCZOS)
    return ImageOps.autocontrast(g)


def available_languages() -> set[str]:
    try:
        return set(_tess().get_languages(config=""))
    except Exception:
        return set()


def read_lines(images: list[Image.Image], lang: str = "eng") -> list[Line]:
    tess = _tess()
    langs = available_languages()
    use = "+".join(code for code in lang.split("+") if code in langs) or "eng"
    lines: list[Line] = []
    for img in images:
        data = tess.image_to_data(_prepare(img), lang=use, config="--psm 6",
                                  output_type=tess.Output.DICT)
        groups: dict[tuple, list[tuple[str, float]]] = {}
        order: list[tuple] = []
        for i, word in enumerate(data["text"]):
            word = (word or "").strip()
            conf = float(data["conf"][i])
            if not word or conf < 0:
                continue
            key = (data["block_num"][i], data["par_num"][i], data["line_num"][i])
            if key not in groups:
                groups[key] = []
                order.append(key)
            groups[key].append((word, conf))
        for key in order:
            words = groups[key]
            text = " ".join(w for w, _ in words)
            conf = sum(c for _, c in words) / len(words) / 100.0
            lines.append(Line(text=text, confidence=round(conf, 4),
                              words=[(w, round(c / 100.0, 4)) for w, c in words]))
    return lines
