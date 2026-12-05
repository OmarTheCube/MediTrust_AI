"""Egyptian national ID: OCR of the 14-digit number plus deterministic structure checks.

Structure (14 digits): C YYMMDD GG SSS G K
  C   century digit (2 = 1900s, 3 = 2000s)
  YYMMDD birth date, GG governorate code, SSS sequence,
  G   gender digit (odd = male, even = female), K check digit.
"""
import re
from datetime import date

from PIL import Image

from .ocr import OcrUnavailable, read_lines

GOVERNORATES = {
    "01": "Cairo", "02": "Alexandria", "03": "Port Said", "04": "Suez", "11": "Damietta",
    "12": "Dakahlia", "13": "Sharqia", "14": "Qalyubia", "15": "Kafr El Sheikh", "16": "Gharbia",
    "17": "Monufia", "18": "Beheira", "19": "Ismailia", "21": "Giza", "22": "Beni Suef",
    "23": "Faiyum", "24": "Minya", "25": "Asyut", "26": "Sohag", "27": "Qena", "28": "Aswan",
    "29": "Luxor", "31": "Red Sea", "32": "New Valley", "33": "Matrouh", "34": "North Sinai",
    "35": "South Sinai", "88": "Born abroad",
}
_ARABIC_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩۰۱۲۳۴۵۶۷۸۹", "01234567890123456789")


def normalize(nid: str) -> str:
    """Western digits, no spaces: the form that is stored and compared."""
    return re.sub(r"\s+", "", (nid or "").translate(_ARABIC_DIGITS))


def parse(nid: str) -> dict:
    """Validate structure. Returns {valid, errors, birth_date, gender, governorate}.

    The last digit is a check digit, but its algorithm is not published, so it is not verified here:
    guessing it would turn real cards away. The OCR match and the admin review cover that gap."""
    errors = []
    nid = normalize(nid)
    if not re.fullmatch(r"\d{14}", nid):
        return {"valid": False, "errors": ["must be exactly 14 digits"]}
    century = {"2": 1900, "3": 2000}.get(nid[0])
    birth = None
    if century is None:
        errors.append("invalid century digit")
    else:
        try:
            birth = date(century + int(nid[1:3]), int(nid[3:5]), int(nid[5:7]))
            if birth > date.today():
                errors.append("birth date is in the future")
        except ValueError:
            errors.append("invalid birth date")
    gov = GOVERNORATES.get(nid[7:9])
    if gov is None:
        errors.append("unknown governorate code")
    return {"valid": not errors, "errors": errors,
            "birth_date": birth.isoformat() if birth else None,
            "gender": "male" if int(nid[12]) % 2 else "female",
            "governorate": gov}


def read_number(images: list[Image.Image]) -> tuple[str | None, float, str]:
    """OCR the card and return (best 14-digit candidate, confidence, raw text)."""
    try:
        lines = read_lines(images, lang="eng+ara")
    except OcrUnavailable:
        return None, 0.0, ""
    best, best_conf = None, 0.0
    for line in lines:
        digits = re.sub(r"[^0-9]", "", line.text.translate(_ARABIC_DIGITS))
        for m in re.finditer(r"\d{14}", digits):
            if line.confidence > best_conf:
                best, best_conf = m.group(0), line.confidence
    return best, round(best_conf, 4), "\n".join(line.text for line in lines)
