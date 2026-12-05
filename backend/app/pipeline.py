"""Background processing of uploads: identity OCR and document verification."""
import logging
import random

from sqlalchemy import select
from sqlalchemy.orm import Session

from . import conflicts, ledger
from .ai import catalog as C
from .ai import national_id
from .ai.reader import read_document
from .config import settings
from .db import SessionLocal
from .models import (ACTIVE, PENDING_ID, S_CONF, S_PEND, S_REJ, S_VER, ClinicalElement, Document,
                     IdentityCheck, User)
from .storage import absolute, mime_of, to_images

log = logging.getLogger("meditrust.pipeline")


# ------------------------------------------------------------------ recovery
def recover_stuck() -> int:
    """Process again every upload still marked "processing". Background tasks live in the server
    process, so a restart during OCR would otherwise leave those uploads waiting forever."""
    db = SessionLocal()
    try:
        checks = list(db.scalars(select(IdentityCheck.id).where(IdentityCheck.status == "processing")))
        docs = list(db.scalars(select(Document.id).where(Document.status == "processing")))
    finally:
        db.close()
    for cid in checks:
        process_identity(cid)
    for did in docs:
        process_document(did)
    if checks or docs:
        log.info("recovered %d identity checks and %d documents left in processing", len(checks), len(docs))
    return len(checks) + len(docs)


# ------------------------------------------------------------------ identity
def process_identity(check_id: int) -> None:
    db = SessionLocal()
    try:
        chk = db.get(IdentityCheck, check_id)
        if chk is None or chk.status != "processing":
            return
        user = db.get(User, chk.user_id)
        images = to_images(absolute(chk.file_path).read_bytes(), mime_of(chk.file_path), max_pages=1)
        number, conf, text = national_id.read_number(images)
        structure = national_id.parse(chk.national_id_entered)
        checks = {
            "ocr_found_number": number is not None,
            "matches_entered_number": number == chk.national_id_entered,
            "valid_structure": structure["valid"],
            "structure_errors": structure.get("errors", []),
            "not_used_by_other_account": db.scalar(select(User.id).where(
                User.national_id == chk.national_id_entered, User.id != user.id)) is None,
        }
        chk.ocr_number, chk.confidence, chk.ocr_text, chk.checks = number, conf, text[:4000], checks
        passed = all(v for k, v in checks.items() if k != "structure_errors")
        if passed and conf >= settings.confidence_threshold:
            chk.status = "auto_approved"
            approve_identity(db, chk, actor_id=None)
        else:
            chk.status = "pending_admin"
        ledger.append(db, "IDENTITY_PROCESSED", None, user.id, check_id=chk.id, status=chk.status,
                      confidence=conf)
        db.commit()
    except Exception:
        log.exception("identity processing failed")
        db.rollback()
        chk = db.get(IdentityCheck, check_id)
        if chk:
            chk.status = "pending_admin"
            chk.reason = "Automatic reading failed; needs manual review"
            db.commit()
    finally:
        db.close()


def approve_identity(db: Session, chk: IdentityCheck, actor_id: int | None) -> None:
    user = db.get(User, chk.user_id)
    parsed = national_id.parse(chk.national_id_entered)
    user.national_id = chk.national_id_entered
    user.birth_date = parsed.get("birth_date")
    user.gender = parsed.get("gender")
    if user.status == PENDING_ID:
        user.status = ACTIVE
    if actor_id is not None:
        chk.status = "approved"
        chk.reviewed_by = actor_id
    ledger.append(db, "IDENTITY_APPROVED", actor_id, user.id, check_id=chk.id)


# ------------------------------------------------------------------ documents
def refresh_document_status(doc: Document) -> None:
    """A document's status follows from its values: any pending (or none left) -> pending_review, any in
    conflict -> conflict, all verified -> verified."""
    if doc.status in ("rejected", "processing"):
        return
    states = [e.state for e in doc.elements if e.state != S_REJ]
    if not states or S_PEND in states:
        doc.status = "pending_review"
    elif any(s == S_CONF for s in states):
        doc.status = "conflict"
    else:
        doc.status = "verified"


def accept_element(db: Session, el: ClinicalElement) -> None:
    """Value accepted (automatically or by a physician): S_VER unless a conflict rule fires."""
    el.state = S_VER
    db.flush()
    conflicts.check(db, el)


def process_document(doc_id: int) -> None:
    db = SessionLocal()
    try:
        doc = db.get(Document, doc_id)
        if doc is None or doc.status != "processing":
            return
        images = to_images(absolute(doc.file_path).read_bytes(), doc.mime)
        result = read_document(images)
        doc.doc_type = result["doc_type"]
        doc.type_confidence = result["type_confidence"]
        doc.ocr_confidence = result.get("ocr_confidence") or 0.0
        doc.specialty = result.get("specialty")
        doc.provider = (result.get("provider") or "")[:64]
        doc.raw_text = (result.get("text") or "")[:20000]

        if doc.doc_type == "other":
            doc.status = "rejected"
            doc.reject_reason = ("Only laboratory and clinical results are accepted. This file was "
                                 "classified as another type of document.")
            ledger.append(db, "DOCUMENT_REJECTED", None, doc.patient_id, document_id=doc.id,
                          reason="not a laboratory or clinical result")
            db.commit()
            return

        # Tesseract confidences are measured per word; a vision model only states its own certainty,
        # which is not calibrated, so it has its own (by default unreachable) threshold.
        theta = (settings.confidence_threshold if doc.provider.startswith("tesseract")
                 else settings.vlm_confidence_threshold)
        doc.status = "pending_review"
        auto: list[ClinicalElement] = []
        for f in result["fields"]:
            critical = f["attribute"] in C.CRITICAL
            el = ClinicalElement(patient_id=doc.patient_id, document_id=doc.id, attribute=f["attribute"],
                                 label=f["label"], value=f["value"], unit=f.get("unit") or "",
                                 is_critical=critical, confidence=f["confidence"], actor_id=doc.uploaded_by,
                                 source_type="VLM_Ingested_Doc", state=S_PEND)
            db.add(el)
            if f["confidence"] >= theta and not critical:
                auto.append(el)
        db.flush()
        for el in auto:
            accept_element(db, el)
            # Random audit sample of automatically verified values (Section 3.2).
            if random.random() < settings.audit_sample_rate:
                el.audit_sample = True
        db.refresh(doc)
        refresh_document_status(doc)
        ledger.append(db, "DOCUMENT_PROCESSED", None, doc.patient_id, document_id=doc.id,
                      doc_type=doc.doc_type, fields=len(result["fields"]), auto_verified=len(auto),
                      provider=doc.provider)
        db.commit()
    except Exception as exc:
        log.exception("document processing failed")
        db.rollback()
        doc = db.get(Document, doc_id)
        if doc:
            doc.status = "pending_review"
            doc.reject_reason = None
            doc.provider = f"error: {exc.__class__.__name__}"
            db.commit()
    finally:
        db.close()
