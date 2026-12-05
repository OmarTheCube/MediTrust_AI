"""Documents, the evidence-based profile, consent, physician review, conflicts and file previews.

The rules live in documents.py, consent.py, review.py and access.py; these endpoints call them, commit and
answer.
"""
from fastapi import APIRouter, BackgroundTasks, Depends, File, HTTPException, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import consent, documents, pipeline, review
from ..access import may_view_document
from ..db import get_db
from ..models import (ADMIN, PATIENT, PHYSICIAN, S_PEND, S_VER, Certification, Consent, Document, IdentityCheck,
                      LedgerEntry, User)
from ..security import current_user, ensure_can_act, require
from ..serializers import conflict_out, consent_out, document_out, element_out, profile_out
from ..storage import mime_of, preview_png, read_upload

router = APIRouter(tags=["records"])


# ------------------------------------------------------------------ patient documents
@router.post("/documents")
async def upload_document(background: BackgroundTasks, file: UploadFile = File(...),
                          user: User = Depends(require(PATIENT)), db: Session = Depends(get_db)):
    ensure_can_act(user)
    up = await read_upload(file)
    doc = documents.add(db, user, up, file.filename)
    db.commit()
    background.add_task(pipeline.process_document, doc.id)
    return document_out(doc, with_elements=False)


@router.get("/documents")
def my_documents(user: User = Depends(require(PATIENT)), db: Session = Depends(get_db)):
    docs = db.scalars(select(Document).where(Document.patient_id == user.id).order_by(Document.id.desc()))
    return [document_out(d) for d in docs]


@router.get("/documents/{did}")
def get_document(did: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    doc = documents.open_document(db, user, did)
    db.commit()
    return document_out(doc)


class CorrectionIn(BaseModel):
    note: str = Field(min_length=3, max_length=1000)


@router.post("/documents/{did}/correction-request")
def request_correction(did: int, body: CorrectionIn, user: User = Depends(require(PATIENT)),
                       db: Session = Depends(get_db)):
    ensure_can_act(user)
    doc = documents.request_correction(db, user, did, body.note)
    db.commit()
    return document_out(doc)


# ------------------------------------------------------------------ profile
@router.get("/patients/me/profile")
def my_profile(user: User = Depends(require(PATIENT)), db: Session = Depends(get_db)):
    return profile_out(db, user)


@router.get("/patients/{pid}/profile")
def patient_profile(pid: int, user: User = Depends(require(PHYSICIAN)), db: Session = Depends(get_db)):
    patient = documents.open_profile(db, user, pid)
    db.commit()
    out = profile_out(db, patient)
    out["documents"] = [document_out(d, with_elements=False) for d in documents.shared_with_physician(db, pid)]
    return out


# ------------------------------------------------------------------ consent
class ConsentIn(BaseModel):
    physician_id: int


@router.get("/consents")
def my_consents(user: User = Depends(require(PATIENT)), db: Session = Depends(get_db)):
    return [consent_out(db, c) for c in db.scalars(select(Consent).where(Consent.patient_id == user.id)
                                                   .order_by(Consent.id.desc()))]


@router.post("/consents")
def grant_consent(body: ConsentIn, user: User = Depends(require(PATIENT)), db: Session = Depends(get_db)):
    ensure_can_act(user)
    c = consent.grant(db, user, body.physician_id)
    db.commit()
    return consent_out(db, c)


@router.delete("/consents/{cid}")
def revoke_consent(cid: int, user: User = Depends(require(PATIENT)), db: Session = Depends(get_db)):
    ensure_can_act(user)
    c = consent.revoke(db, user, cid)
    db.commit()
    return consent_out(db, c)


@router.get("/ledger/me")
def my_access_history(user: User = Depends(require(PATIENT)), db: Session = Depends(get_db)):
    rows = db.scalars(select(LedgerEntry).where(LedgerEntry.subject_id == user.id)
                      .order_by(LedgerEntry.id.desc()).limit(200))
    names: dict[int, str] = {}

    def name(uid):
        if uid is None:
            return "System"
        if uid not in names:
            u = db.get(User, uid)
            names[uid] = u.full_name if u else f"user {uid}"
        return names[uid]
    return [{"id": e.id, "event_type": e.event_type, "actor": name(e.actor_id), "details": e.details,
             "created_at": e.created_at.isoformat(), "entry_hash": e.entry_hash} for e in rows]


# ------------------------------------------------------------------ physician review queue
@router.get("/review/queue")
def review_queue(user: User = Depends(require(PHYSICIAN)), db: Session = Depends(get_db)):
    docs = review.queue(db, user)
    names = dict(db.execute(select(User.id, User.full_name).where(
        User.id.in_({d.patient_id for d in docs}))).all()) if docs else {}
    out = []
    for d in docs:
        item = document_out(d, with_elements=False)
        item["patient_name"] = names.get(d.patient_id)
        item["pending_count"] = sum(1 for e in d.elements if e.state == S_PEND)
        item["audit_count"] = sum(1 for e in d.elements if e.audit_sample and e.state == S_VER)
        out.append(item)
    return out


@router.get("/review/documents/{did}")
def review_document(did: int, user: User = Depends(require(PHYSICIAN)), db: Session = Depends(get_db)):
    doc = review.open_for_review(db, user, did)
    db.commit()
    out = document_out(doc)
    out["raw_text"] = doc.raw_text
    pt = db.get(User, doc.patient_id)
    out["patient_name"] = pt.full_name if pt else None
    return out


class ElementDecisionIn(BaseModel):
    action: str = Field(pattern="^(confirm|edit|reject|clear_audit)$")
    value: str | None = Field(default=None, max_length=255)
    unit: str | None = Field(default=None, max_length=32)
    reason: str | None = Field(default=None, max_length=1000)


@router.post("/review/elements/{eid}")
def decide_element(eid: int, body: ElementDecisionIn, user: User = Depends(require(PHYSICIAN)),
                   db: Session = Depends(get_db)):
    el = review.decide_element(db, user, eid, body.action, body.value, body.unit, body.reason)
    db.commit()
    return element_out(el)


class NewElementIn(BaseModel):
    attribute: str = Field(min_length=2, max_length=48)
    label: str | None = Field(default=None, max_length=128)
    value: str = Field(min_length=1, max_length=255)
    unit: str = Field(default="", max_length=32)


@router.post("/review/documents/{did}/elements")
def add_element(did: int, body: NewElementIn, user: User = Depends(require(PHYSICIAN)),
                db: Session = Depends(get_db)):
    """A physician adds a value that the reader missed; it is verified by that physician."""
    el = review.add_element(db, user, did, body.attribute, body.label, body.value, body.unit)
    db.commit()
    return element_out(el)


class ReasonIn(BaseModel):
    reason: str = Field(min_length=3, max_length=1000)


@router.post("/review/documents/{did}/reject")
def reject_document(did: int, body: ReasonIn, user: User = Depends(require(PHYSICIAN)),
                    db: Session = Depends(get_db)):
    doc = review.reject_document(db, user, did, body.reason)
    db.commit()
    return document_out(doc)


@router.post("/review/documents/{did}/complete")
def complete_review(did: int, user: User = Depends(require(PHYSICIAN)), db: Session = Depends(get_db)):
    doc = review.complete(db, user, did)
    db.commit()
    return document_out(doc)


# ------------------------------------------------------------------ conflicts
@router.get("/review/conflicts")
def list_conflicts(status: str = "open", user: User = Depends(require(PHYSICIAN)), db: Session = Depends(get_db)):
    rows = review.conflicts_for(db, user, status)
    db.commit()
    return [conflict_out(db, c) for c in rows]


class ResolveIn(BaseModel):
    resolution: str = Field(pattern="^(keep_a|keep_b|keep_both)$")
    note: str = Field(min_length=3, max_length=2000)


@router.post("/review/conflicts/{cid}/resolve")
def resolve_conflict(cid: int, body: ResolveIn, user: User = Depends(require(PHYSICIAN)),
                     db: Session = Depends(get_db)):
    c = review.resolve_conflict(db, user, cid, body.resolution, body.note)
    db.commit()
    return conflict_out(db, c)


# ------------------------------------------------------------------ file previews (never public)
def _png(rel: str, mime: str) -> Response:
    return Response(preview_png(rel, mime), media_type="image/png",
                    headers={"Cache-Control": "private, max-age=300"})


@router.get("/files/document/{did}")
def document_file(did: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    doc = db.get(Document, did)
    if doc is None:
        raise HTTPException(404)
    if not may_view_document(db, user, doc):
        raise HTTPException(403, "No access to this file")
    return _png(doc.file_path, doc.mime)


@router.get("/files/identity/{cid}")
def identity_file(cid: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    chk = db.get(IdentityCheck, cid)
    if chk is None or not (user.role == ADMIN or user.id == chk.user_id):
        raise HTTPException(404)
    return _png(chk.file_path, mime_of(chk.file_path))


@router.get("/files/certification/{cid}")
def certification_file(cid: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    c = db.get(Certification, cid)
    if c is None or not (user.role == ADMIN or user.id == c.physician_id):
        raise HTTPException(404)
    return _png(c.file_path, mime_of(c.file_path))
