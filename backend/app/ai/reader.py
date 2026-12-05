"""Reads a medical document (Chapter 4, Section 4.1.5).

Every reader returns the same result:
    {doc_type, type_confidence, ocr_confidence, specialty, fields:[{attribute, label, value,
     unit, confidence, specialty}], text, provider}

Design (see ARCHITECTURE.md):
  * Strategy: three interchangeable readers with one `read(images)` method:
        VisionModelReader  a vision-language model (VLM_PROVIDER claude, gemini, chatgpt, grok or local)
        TesseractReader    local OCR plus rule-based classification (the default, no API key)
        MockReader         reads nothing and sends the whole document to a physician
  * Chain of Responsibility: `ReaderChain` asks each reader in turn and the first that answers wins. A model
    that fails or is unreachable hands over to Tesseract; a machine without Tesseract hands over to the mock.
    The result records what happened, e.g. provider "tesseract (fallback from claude)".
  * Factory: `reader_from_settings()` builds the chain from VLM_PROVIDER.
"""
import json
import logging
import re
from abc import ABC, abstractmethod

from PIL import Image

from ..config import settings
from . import catalog as C
from . import model_api, rules_reader
from .ocr import OcrUnavailable, read_lines

log = logging.getLogger("meditrust.reader")

CLOUD_TIMEOUT = 90
LOCAL_TIMEOUT = 300   # a model on a laptop can take minutes per page

PROMPT = f"""You read medical documents for a records app. Look at the image and reply with JSON only:
{{"doc_type": "lab_result" | "clinical_result" | "other",
  "type_confidence": number 0..1,
  "specialty": one of {json.dumps(C.SPECIALTIES)},
  "fields": [{{"attribute": code, "label": text, "value": text, "unit": text, "confidence": number 0..1}}]}}
doc_type: lab_result for laboratory test reports; clinical_result for prescriptions, clinical or
discharge reports; other for anything else (photos, IDs, invoices, letters).
Attribute codes: {", ".join(sorted(set(C.ATTRIBUTE_LABELS)))}. Use "allergy" (one per allergen),
"medication" (value = drug name and dose, e.g. "Amoxicillin 500 mg"), "condition" for diagnoses,
"blood_group" as one field that combines the ABO group and the Rh factor, e.g. "A+" (never a separate
field for the Rh factor). Skip fields you cannot read. confidence is your certainty that the value
is read exactly right. Never guess a value. Return an empty fields list for doc_type other."""


# ------------------------------------------------------------------ the model's reply
def _parse_json(text: str) -> dict:
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        raise ValueError("model did not return JSON")
    return json.loads(m.group(0))


def _unit_interval(value) -> float:
    try:
        return round(max(0.0, min(float(value), 1.0)), 4)
    except (TypeError, ValueError):
        return 0.0


def _normalize(raw: dict, provider: str) -> dict:
    """The model's JSON, checked and trimmed to the reader result (models do not always follow the prompt)."""
    doc_type = raw.get("doc_type") if raw.get("doc_type") in ("lab_result", "clinical_result", "other") else "other"
    spec = raw.get("specialty") if raw.get("specialty") in C.SPECIALTIES else "Internal Medicine"
    fields = []
    if doc_type != "other":
        for f in raw.get("fields") or []:
            attr = str(f.get("attribute", "")).strip().lower()
            value = str(f.get("value", "")).strip()
            if not attr or not value:
                continue
            label = str(f.get("label") or C.ATTRIBUTE_LABELS.get(attr, attr))
            fields.append({"attribute": attr[:48], "label": label[:128], "value": value[:255],
                           "unit": str(f.get("unit") or "")[:32],
                           "confidence": _unit_interval(f.get("confidence", 0)), "specialty": spec})
        fields = C.merge_blood_group_fields(fields)
    tconf = _unit_interval(raw.get("type_confidence", 0))
    return {"doc_type": doc_type, "type_confidence": tconf, "ocr_confidence": tconf,
            "specialty": spec if doc_type != "other" else None,
            "fields": fields, "text": "", "provider": provider}


# ------------------------------------------------------------------ readers (strategies)
class DocumentReader(ABC):
    name: str
    # Failures after which the next reader in the chain may try; anything else is a bug and propagates.
    recoverable: tuple[type[Exception], ...] = ()

    @abstractmethod
    def read(self, images: list[Image.Image]) -> dict: ...


class VisionModelReader(DocumentReader):
    """A vision-language model reads the page and returns the fields as JSON."""
    recoverable = (Exception,)   # network, quota, bad JSON, missing settings: Tesseract takes over

    def __init__(self, provider: str):
        self.name = provider

    def read(self, images):
        api = model_api.from_settings()
        text = api.read_images(images, PROMPT, timeout=LOCAL_TIMEOUT if api.is_local else CLOUD_TIMEOUT)
        return _normalize(_parse_json(text), api.label)


class TesseractReader(DocumentReader):
    """Local OCR and the rules in rules_reader.py."""
    name = "tesseract"
    recoverable = (OcrUnavailable,)

    def read(self, images):
        out = rules_reader.read(read_lines(images, lang="eng"))
        out["provider"] = self.name
        return out


class MockReader(DocumentReader):
    """Without OCR nothing can be read, so the whole document goes to a physician."""
    name = "mock"

    def read(self, images):
        return {"doc_type": "lab_result", "type_confidence": 0.5, "ocr_confidence": 0.0,
                "specialty": "Internal Medicine", "fields": [], "text": "", "provider": self.name}


class ReaderChain(DocumentReader):
    """Chain of Responsibility: the first reader that answers wins."""

    def __init__(self, readers: list[DocumentReader]):
        self.readers = readers
        self.name = readers[0].name

    def read(self, images):
        failed = None
        for reader in self.readers:
            try:
                result = reader.read(images)
            except reader.recoverable as exc:
                log.warning("%s reader failed (%s); trying the next reader", reader.name, exc)
                failed = failed or reader
                continue
            if failed is not None and not isinstance(reader, MockReader):   # "mock" already says nothing was read
                result["provider"] = f"{result['provider']} (fallback from {failed.name})"
            return result
        raise RuntimeError("no document reader answered")   # unreachable: MockReader always answers


# ------------------------------------------------------------------ factory
def reader_from_settings() -> DocumentReader:
    provider = model_api.provider()
    if provider == "mock":
        return MockReader()
    local_ocr = [TesseractReader(), MockReader()]
    if provider == "local" or (provider in model_api.CLOUD_PROVIDERS and settings.vlm_model_api_key):
        return ReaderChain([VisionModelReader(provider), *local_ocr])
    if provider in model_api.CLOUD_PROVIDERS:
        log.warning("%s selected but VLM_MODEL_API_KEY is empty; using Tesseract", provider)
    elif provider != "tesseract":
        log.warning("Unknown VLM_PROVIDER '%s'; using Tesseract", provider)
    return ReaderChain(local_ocr)


def read_document(images: list[Image.Image]) -> dict:
    return reader_from_settings().read(images)
