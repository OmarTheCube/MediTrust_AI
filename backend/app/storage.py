"""Local file store for uploads. Files are never served publicly; previews go through the
access-checked /files/* endpoints in routers/records.py."""
import hashlib
import io
import uuid
from dataclasses import dataclass
from pathlib import Path

from fastapi import HTTPException, UploadFile
from PIL import Image

from .config import settings

ALLOWED = {
    "image/jpeg": ".jpg", "image/png": ".png", "image/webp": ".webp", "application/pdf": ".pdf",
}
MAX_BYTES = 15 * 1024 * 1024
PREVIEW_DIR = "previews"


def _guess_mime(data: bytes, declared: str | None) -> str:
    if data[:4] == b"%PDF":
        return "application/pdf"
    if data[:3] == b"\xff\xd8\xff":
        return "image/jpeg"
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return declared or "application/octet-stream"


@dataclass
class Upload:
    data: bytes
    mime: str
    sha256: str
    filename: str

    def store(self, folder: str) -> str:
        """Write the file and return its path relative to the storage folder."""
        rel = Path(folder) / f"{uuid.uuid4().hex}{ALLOWED[self.mime]}"
        dest = settings.storage_dir / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(self.data)
        return rel.as_posix()


async def read_upload(file: UploadFile) -> Upload:
    """Read and validate an upload without writing it, so a refused request leaves no file behind."""
    data = await file.read(MAX_BYTES + 1)
    if not data:
        raise HTTPException(400, "The file is empty")
    if len(data) > MAX_BYTES:
        raise HTTPException(413, "The file is larger than 15 MB")
    mime = _guess_mime(data, file.content_type)
    if mime not in ALLOWED:
        raise HTTPException(415, "Only JPEG, PNG, WEBP images or PDF files are accepted")
    return Upload(data, mime, hashlib.sha256(data).hexdigest(), file.filename or "")


def absolute(rel: str) -> Path:
    return settings.storage_dir / rel


def mime_of(rel: str) -> str:
    return "application/pdf" if rel.lower().endswith(".pdf") else "image"


def to_images(data: bytes, mime: str, max_pages: int = 3) -> list[Image.Image]:
    """Decode an upload into PIL images (PDF pages are rendered with pdfium)."""
    if mime == "application/pdf":
        import pypdfium2 as pdfium
        pdf = pdfium.PdfDocument(data)
        pages = []
        for i in range(min(len(pdf), max_pages)):
            pages.append(pdf[i].render(scale=2.5).to_pil().convert("RGB"))
        return pages
    img = Image.open(io.BytesIO(data))
    img.load()
    return [img.convert("RGB")]


def preview_png(rel: str, mime: str) -> bytes:
    """PNG preview of the first page, so every client can display any upload as an image.
    Rendered once and kept under storage/previews (uploads never change)."""
    if not rel:
        raise HTTPException(404, "No file was uploaded")
    src = absolute(rel)
    if not src.is_file():
        raise HTTPException(404, "The file is missing from storage")
    cached = settings.storage_dir / PREVIEW_DIR / f"{rel}.png"
    if cached.is_file():
        return cached.read_bytes()
    img = to_images(src.read_bytes(), mime, max_pages=1)[0]
    img.thumbnail((1600, 2200))
    out = io.BytesIO()
    img.save(out, format="PNG")
    png = out.getvalue()
    cached.parent.mkdir(parents=True, exist_ok=True)
    cached.write_bytes(png)
    return png
