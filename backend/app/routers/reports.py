"""Reports between users, reviewed by administrators, and the warnings that follow a validated report.

- A patient can report a physician. A physician can report a patient they have a conversation or an
  appointment with. Nobody can report an administrator or themselves.
- A child's account cannot report on its own: the guardian files the report for them, as for messages and
  bookings (recorded with on_behalf_by). An elder can report alone, or through the guardian.
- One open report per person reported: a second one waits until an administrator has reviewed the first.
- Administrators see who reported whom and why. When the two people have a conversation, administrators can
  read all of it, documents included, to judge the report; each reading is written to the ledger. They then
  validate the report with a warning that the reported user must acknowledge, dismiss it, or delete it.
- The ledger records the report's text, the warning and the administrator's notes. It cannot be edited, so
  deleting a report removes it from the Reports tab but not from the ledger.

The rules live in reporting.py; these endpoints call them, commit and answer. Rate limiting stays here.
"""
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from .. import reporting
from ..db import get_db
from ..models import (ADMIN, PATIENT, PHYSICIAN, REPORT_CATEGORIES, REPORT_DISMISSED, REPORT_OPEN,
                      REPORT_VALIDATED, AccountWarning, Report, User)
from ..ratelimit import Throttle
from ..security import current_user, ensure_can_act, require
from ..serializers import iso, warning_out
from ..storage import preview_png

router = APIRouter(tags=["reports"])
Admin = Depends(require(ADMIN))
throttle = Throttle(5, 3600, "You have sent several reports in the last hour. Please wait before sending another.")
STATUSES = (REPORT_OPEN, REPORT_VALIDATED, REPORT_DISMISSED)


class ReportIn(BaseModel):
    reported_id: int
    category: str
    description: str = Field(min_length=10, max_length=2000)
    conversation_id: int | None = None

    @field_validator("category")
    @classmethod
    def _known(cls, v: str) -> str:
        if v not in REPORT_CATEGORIES:
            raise ValueError(f"must be one of: {', '.join(REPORT_CATEGORIES)}")
        return v

    @field_validator("description")
    @classmethod
    def _strip(cls, v: str) -> str:
        v = v.strip()
        if len(v) < 10:
            raise ValueError("describe what happened in at least 10 characters")
        return v


class ValidateIn(BaseModel):
    warning: str = Field(min_length=10, max_length=1000)
    note: str | None = Field(default=None, max_length=1000)


class NoteIn(BaseModel):
    note: str | None = Field(default=None, max_length=1000)


# ------------------------------------------------------------------ answers
def _mine_out(db: Session, r: Report) -> dict:
    t = db.get(User, r.reported_id)
    return {"id": r.id, "category": r.category, "description": r.description, "status": r.status,
            "created_at": iso(r.created_at), "reviewed_at": iso(r.reviewed_at),
            "by_guardian": r.on_behalf_by is not None,
            "reported": {"id": t.id, "full_name": t.full_name, "role": t.role}}


def _person(db: Session, uid: int) -> dict:
    u = db.get(User, uid)
    return {"id": u.id, "full_name": u.full_name, "email": u.email, "role": u.role,
            "account_type": u.account_type or "adult", "status": u.status,
            "warnings": db.scalar(select(func.count(AccountWarning.id)).where(AccountWarning.user_id == uid)),
            "reports_against": db.scalar(select(func.count(Report.id)).where(Report.reported_id == uid))}


def admin_report_out(db: Session, r: Report) -> dict:
    conv = reporting.pair_conversation(db, r)
    out = {"id": r.id, "category": r.category, "description": r.description, "status": r.status,
           "created_at": iso(r.created_at), "conversation_id": conv.id if conv else None,
           "filed_from_conversation": r.conversation_id is not None,
           "reporter": _person(db, r.reporter_id), "reported": _person(db, r.reported_id),
           "filed_by_guardian": None, "admin_note": r.admin_note, "reviewed_at": iso(r.reviewed_at),
           "reviewed_by": None, "warning": None}
    if r.on_behalf_by:
        g = db.get(User, r.on_behalf_by)
        out["filed_by_guardian"] = {"id": g.id, "full_name": g.full_name, "email": g.email}
    if r.reviewed_by:
        out["reviewed_by"] = {"id": r.reviewed_by, "full_name": db.get(User, r.reviewed_by).full_name}
    w = db.scalar(select(AccountWarning).where(AccountWarning.report_id == r.id))
    if w is not None:
        out["warning"] = warning_out(w)
    return out


# ------------------------------------------------------------------ filing (patients and physicians)
@router.post("/reports")
def file_report(body: ReportIn, user: User = Depends(require(PATIENT, PHYSICIAN)), db: Session = Depends(get_db)):
    ensure_can_act(user)
    target = reporting.check_report(db, user, body.reported_id, body.conversation_id)
    throttle.check(user.id)
    r = reporting.file_report(db, user, target, body.category, body.description, body.conversation_id)
    db.commit()
    return _mine_out(db, r)


@router.get("/reports/mine")
def my_reports(user: User = Depends(require(PATIENT, PHYSICIAN)), db: Session = Depends(get_db)):
    rs = db.scalars(select(Report).where(Report.reporter_id == user.id).order_by(Report.id.desc()))
    return [_mine_out(db, r) for r in rs]


# ------------------------------------------------------------------ warnings (the warned user)
@router.get("/warnings")
def my_warnings(user: User = Depends(current_user), db: Session = Depends(get_db)):
    ws = db.scalars(select(AccountWarning).where(AccountWarning.user_id == user.id)
                    .order_by(AccountWarning.id.desc()))
    return [warning_out(w) for w in ws]


@router.post("/warnings/{wid}/acknowledge")
def acknowledge(wid: int, user: User = Depends(current_user), db: Session = Depends(get_db)):
    w = reporting.acknowledge(db, user, wid)
    db.commit()
    return warning_out(w)


# ------------------------------------------------------------------ administrators
@router.get("/admin/reports")
def list_reports(status: str = REPORT_OPEN, user_id: int | None = None, _: User = Admin,
                 db: Session = Depends(get_db)):
    stmt = select(Report).order_by(Report.id.desc()).limit(500)
    if status != "all":
        if status not in STATUSES:
            raise HTTPException(422, f"status must be all or one of: {', '.join(STATUSES)}")
        stmt = stmt.where(Report.status == status)
    if user_id is not None:
        stmt = stmt.where(or_(Report.reporter_id == user_id, Report.reported_id == user_id))
    return [admin_report_out(db, r) for r in db.scalars(stmt)]


@router.post("/admin/reports/{rid}/validate")
def validate_report(rid: int, body: ValidateIn, admin: User = Admin, db: Session = Depends(get_db)):
    r = reporting.validate(db, admin, rid, body.warning, body.note)
    db.commit()
    return admin_report_out(db, r)


@router.post("/admin/reports/{rid}/dismiss")
def dismiss_report(rid: int, body: NoteIn, admin: User = Admin, db: Session = Depends(get_db)):
    r = reporting.dismiss(db, admin, rid, body.note)
    db.commit()
    return admin_report_out(db, r)


@router.delete("/admin/reports/{rid}")
def delete_report(rid: int, admin: User = Admin, db: Session = Depends(get_db)):
    reporting.delete(db, admin, rid)
    db.commit()
    return {"ok": True}


@router.get("/admin/reports/{rid}/conversation")
def report_conversation(rid: int, admin: User = Admin, db: Session = Depends(get_db)):
    """The whole conversation between the reporter and the reported person, oldest first, so the administrator
    can judge the report. Reading it is written to the ledger."""
    _, c, msgs = reporting.read_conversation(db, admin, rid)
    db.commit()
    patient, physician = db.get(User, c.patient_id), db.get(User, c.physician_id)
    guardians = {g: db.get(User, g).full_name for g in {m.on_behalf_by for m in msgs if m.on_behalf_by}}
    return {
        "conversation": {
            "id": c.id,
            "patient": {"id": patient.id, "full_name": patient.full_name,
                        "account_type": patient.account_type or "adult"},
            "physician": {"id": physician.id, "full_name": physician.full_name,
                          "specialty": physician.physician.specialty if physician.physician else None},
        },
        "messages": [{
            "id": m.id, "sender": "patient" if m.sender_id == c.patient_id else "physician",
            "sender_id": m.sender_id, "text": m.body,
            "by_guardian": guardians.get(m.on_behalf_by) if m.on_behalf_by else None,
            "file": {"name": m.filename, "mime": m.mime, "size": m.size} if m.file_path else None,
            "created_at": iso(m.created_at)} for m in msgs],
    }


@router.get("/admin/reports/{rid}/files/{mid}")
def report_conversation_file(rid: int, mid: int, admin: User = Admin, db: Session = Depends(get_db)):
    """PNG preview of a document sent in the reported conversation."""
    m = reporting.open_conversation_file(db, admin, rid, mid)
    db.commit()
    return Response(preview_png(m.file_path, m.mime or "image"), media_type="image/png",
                    headers={"Cache-Control": "private, max-age=300"})
