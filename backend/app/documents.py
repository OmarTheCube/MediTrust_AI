"""A patient's documents and record, and physicians opening them.

An upload is stored, then read in the background (pipeline.process_document). The patient can ask for a
correction, which sends the document back to review. A physician opens a document or a profile only with the
access rules of access.py, and every opening (and every refused profile) is written to the ledger.
The functions do not commit; the router does, except where noted.
"""
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import ledger
from .access import has_consent, may_view_document
from .errors import Forbidden, NotFound, Refused
from .models import PATIENT, PHYSICIAN, Document, User
from .security import actor_id
from .storage import Upload


def add(db: Session, patient: User, upload: Upload, filename: str | None) -> Document:
    """Store an upload; the router then starts pipeline.process_document on it."""
    if db.scalar(select(Document.id).where(Document.patient_id == patient.id, Document.sha256 == upload.sha256,
                                           Document.status != "rejected")):
        raise Refused("You already uploaded this exact file")
    doc = Document(patient_id=patient.id, uploaded_by=actor_id(patient), filename=(filename or "document")[:255],
                   file_path=upload.store("documents"), mime=upload.mime, sha256=upload.sha256, status="processing")
    db.add(doc)
    db.flush()
    ledger.append(db, "DOCUMENT_UPLOADED", patient.id, patient.id, document_id=doc.id)
    return doc


def request_correction(db: Session, patient: User, did: int, note: str) -> Document:
    doc = db.get(Document, did)
    if doc is None or doc.patient_id != patient.id:
        raise NotFound("Document not found")
    if doc.status in ("processing", "rejected"):
        raise Refused("This document cannot be corrected")
    doc.correction_requested, doc.correction_note = True, note.strip()
    doc.status = "pending_review"
    ledger.append(db, "CORRECTION_REQUESTED", patient.id, patient.id, document_id=doc.id)
    return doc


def open_document(db: Session, user: User, did: int) -> Document:
    """The patient's own document, or one a physician may see (that opening is written to the ledger)."""
    doc = db.get(Document, did)
    if doc is None:
        raise NotFound("Document not found")
    if user.id == doc.patient_id:
        return doc
    if user.role == PHYSICIAN and may_view_document(db, user, doc):
        ledger.append(db, "DOCUMENT_ACCESSED", user.id, doc.patient_id, document_id=doc.id)
        return doc
    raise Forbidden("You do not have consent to view this document")


def open_profile(db: Session, physician: User, pid: int) -> User:
    """A patient whose record this physician may read. A refusal is committed to the ledger before it is
    raised, so the patient's history shows the attempt."""
    patient = db.get(User, pid)
    if patient is None or patient.role != PATIENT:
        raise NotFound("Patient not found")
    if not has_consent(db, pid, physician.id):
        ledger.append(db, "ACCESS_DENIED", physician.id, pid, resource="profile")
        db.commit()
        raise Forbidden("No active consent from this patient")
    ledger.append(db, "PROFILE_VIEWED", physician.id, pid)
    return patient


def shared_with_physician(db: Session, patient_id: int) -> list[Document]:
    """The documents a consented physician sees with the profile (rejected ones are left out)."""
    return list(db.scalars(select(Document).where(Document.patient_id == patient_id, Document.status != "rejected")
                           .order_by(Document.id.desc())))
