"""Physician review: values the reader was not sure of, documents, and conflicts (Chapter 3, Section 3.4.2).

A reviewer is an approved physician of the document's specialty (access.can_review). They see only the
document under review, not the rest of the patient's record, and every opening is written to the ledger.
They confirm, edit or reject each value, add values the reader missed, reject a whole document, or resolve a
conflict between two values (conflicts.py finds them). The functions do not commit; the router does.
"""
from sqlalchemy import or_, select
from sqlalchemy.orm import Session, selectinload

from . import conflicts as conflict_engine
from . import ledger, pipeline
from .access import can_review, may_resolve
from .ai import catalog as C
from .errors import Forbidden, Invalid, NotFound, Refused
from .models import S_CONF, S_PEND, S_REJ, ClinicalElement, Conflict, Consent, Document, LedgerEntry, User

ELEMENT_ACTIONS = ("confirm", "edit", "reject", "clear_audit")
RESOLUTIONS = ("keep_a", "keep_b", "keep_both")


# ------------------------------------------------------------------ documents
def queue(db: Session, physician: User) -> list[Document]:
    """Documents of the physician's specialty that need a decision (a pending value, an audit sample, or a
    correction the patient asked for)."""
    if physician.physician.cert_status != "approved":
        raise Forbidden("Your certifications must be approved before you can review documents")
    pending_doc_ids = select(ClinicalElement.document_id).where(
        or_(ClinicalElement.state == S_PEND, ClinicalElement.audit_sample.is_(True)))
    return list(db.scalars(select(Document).options(selectinload(Document.elements)).where(
        Document.specialty == physician.physician.specialty, Document.status != "rejected",
        Document.status != "processing",
        or_(Document.id.in_(pending_doc_ids), Document.correction_requested.is_(True),
            Document.status == "pending_review")).order_by(Document.id)))


def open_for_review(db: Session, physician: User, did: int) -> Document:
    doc = db.get(Document, did)
    if doc is None:
        raise NotFound("Document not found")
    if not can_review(physician, doc):
        raise Forbidden("This document belongs to another specialty")
    # The reviewer sees only this document, not the rest of the record (Section 3.4.2).
    ledger.append(db, "REVIEW_ACCESS", physician.id, doc.patient_id, document_id=doc.id)
    return doc


def _reviewable(db: Session, physician: User, did: int) -> Document:
    doc = db.get(Document, did)
    if doc is None or not can_review(physician, doc):
        raise Forbidden("You cannot review this document")
    return doc


def _refresh(db: Session, doc: Document) -> None:
    db.flush()
    db.refresh(doc)
    pipeline.refresh_document_status(doc)


def decide_element(db: Session, physician: User, eid: int, action: str, value: str | None = None,
                   unit: str | None = None, reason: str | None = None) -> ClinicalElement:
    el = db.get(ClinicalElement, eid)
    if el is None:
        raise NotFound("Field not found")
    doc = el.document
    if not can_review(physician, doc):
        raise Forbidden("This document belongs to another specialty")
    if doc.status == "rejected":
        raise Refused("This document was rejected")
    if action == "clear_audit":
        el.audit_sample = False
    elif el.state == S_REJ:
        # A rejected value (or the losing side of a resolved conflict) must not come back by editing.
        raise Refused("This value was rejected. Add a new value instead.")
    elif el.state != S_PEND and action != "edit":
        raise Refused("This field is not waiting for review")
    elif action == "reject":
        if not reason:
            raise Invalid("Give a reason for rejecting the value")
        el.state, el.review_note, el.reviewed_by = S_REJ, reason, physician.id
    else:
        if action == "edit":
            if not value:
                raise Invalid("Enter the corrected value")
            if el.state == S_CONF:
                raise Refused("Resolve the conflict instead of editing this value")
            el.value = value.strip()
            if unit is not None:
                el.unit = unit.strip()
            el.source_type = "Physician_Corrected_Value"
        else:
            el.source_type = "Physician_Verified_Doc"
        el.reviewed_by, el.actor_id, el.review_note = physician.id, physician.id, reason
        el.audit_sample = False
        pipeline.accept_element(db, el)
    ledger.append(db, "FIELD_REVIEWED", physician.id, el.patient_id, element_id=el.id, action=action,
                  document_id=doc.id)
    _refresh(db, doc)
    return el


def add_element(db: Session, physician: User, did: int, attribute: str, label: str | None, value: str,
                unit: str) -> ClinicalElement:
    """A value the reader missed, verified by the physician who adds it."""
    doc = _reviewable(db, physician, did)
    if doc.status == "rejected":
        raise Refused("This document was rejected")
    attr = attribute.strip().lower()
    el = ClinicalElement(patient_id=doc.patient_id, document_id=doc.id, attribute=attr,
                         label=label or C.ATTRIBUTE_LABELS.get(attr, attr), value=value.strip(),
                         unit=unit.strip(), is_critical=attr in C.CRITICAL, confidence=1.0,
                         source_type="Physician_Verified_Doc", actor_id=physician.id, reviewed_by=physician.id)
    db.add(el)
    db.flush()
    pipeline.accept_element(db, el)
    ledger.append(db, "FIELD_ADDED", physician.id, doc.patient_id, element_id=el.id, document_id=doc.id)
    _refresh(db, doc)
    return el


def reject_document(db: Session, physician: User, did: int, reason: str) -> Document:
    doc = _reviewable(db, physician, did)
    if doc.status == "rejected":
        raise Refused("This document is already rejected")
    # Every value read from a rejected document leaves the record, including ones verified earlier,
    # and any conflict they were part of is closed.
    withdrawn = [el for el in doc.elements if el.state != S_REJ]
    conflict_engine.close_for_elements(db, withdrawn, physician.id, "doc_rejected",
                                       f"Document #{doc.id} was rejected: {reason}")
    for el in withdrawn:
        el.state, el.review_note, el.reviewed_by = S_REJ, reason, physician.id
        el.audit_sample = False
    doc.status, doc.reject_reason, doc.correction_requested = "rejected", reason, False
    ledger.append(db, "DOCUMENT_REJECTED", physician.id, doc.patient_id, document_id=doc.id, reason=reason)
    return doc


def complete(db: Session, physician: User, did: int) -> Document:
    doc = _reviewable(db, physician, did)
    if any(e.state == S_PEND for e in doc.elements):
        raise Refused("Some fields are still waiting for a decision")
    if not [e for e in doc.elements if e.state != S_REJ]:
        raise Refused("No accepted values: add the values or reject the document")
    doc.correction_requested = False
    for e in doc.elements:
        e.audit_sample = False
    pipeline.refresh_document_status(doc)
    ledger.append(db, "REVIEW_COMPLETED", physician.id, doc.patient_id, document_id=doc.id)
    return doc


# ------------------------------------------------------------------ conflicts
def conflicts_for(db: Session, physician: User, status: str) -> list[Conflict]:
    """Conflicts of the physician's specialty, and of patients who gave them consent."""
    if status not in ("open", "resolved"):
        raise Invalid("status must be open or resolved")
    consented = set(db.scalars(select(Consent.patient_id).where(Consent.physician_id == physician.id,
                                                                Consent.status == "active")))
    rows = list(db.scalars(select(Conflict).where(
        Conflict.status == status,
        or_(Conflict.specialty == physician.physician.specialty, Conflict.patient_id.in_(consented)))
        .order_by(Conflict.id.desc())))
    # A specialty reviewer without the patient's consent sees the two values only because resolving the
    # conflict needs them. Record that access once per conflict, so it shows in the patient's history.
    unconsented = [c for c in rows if c.patient_id not in consented]
    if unconsented:
        seen = {e.details.get("conflict_id") for e in db.scalars(select(LedgerEntry).where(
            LedgerEntry.event_type == "CONFLICT_VIEWED", LedgerEntry.actor_id == physician.id))}
        for c in unconsented:
            if c.id not in seen:
                ledger.append(db, "CONFLICT_VIEWED", physician.id, c.patient_id, conflict_id=c.id, basis="specialty")
    return rows


def resolve_conflict(db: Session, physician: User, cid: int, resolution: str, note: str) -> Conflict:
    c = db.get(Conflict, cid)
    if c is None:
        raise NotFound("Conflict not found")
    if not may_resolve(db, physician, c):
        raise Forbidden("You cannot resolve this conflict")
    if c.status != "open":
        raise Refused("Already resolved")
    a, b = db.get(ClinicalElement, c.element_a_id), db.get(ClinicalElement, c.element_b_id)
    if resolution == "keep_both" and c.rule == "R1":
        raise Invalid("A single-valued attribute cannot keep both values")
    keep = {"keep_a": [a], "keep_b": [b], "keep_both": [a, b]}[resolution]
    drop = [e for e in (a, b) if e not in keep]
    c.status, c.resolution, c.resolution_note, c.resolved_by = "resolved", resolution, note, physician.id
    db.flush()
    # A dropped value can be part of other open conflicts too; those end with it.
    conflict_engine.close_for_elements(db, drop, physician.id, "superseded",
                                       f"Value superseded in conflict #{c.id}: {note}")
    for e in drop:
        e.state, e.review_note, e.reviewed_by = S_REJ, f"Superseded in conflict #{c.id}: {note}", physician.id
    for e in keep:
        # Back to S_VER unless it is still part of another open conflict.
        conflict_engine.restore(db, e, physician.id)
    db.flush()
    for e in (a, b):
        db.refresh(e.document)
        pipeline.refresh_document_status(e.document)
    ledger.append(db, "CONFLICT_RESOLVED", physician.id, c.patient_id, conflict_id=c.id, resolution=resolution)
    return c
