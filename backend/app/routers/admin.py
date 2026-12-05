"""Administrator endpoints. Administrators never see clinical data (Table 3.6), with one exception: to judge a
report between a patient and a physician they can read those two people's conversation (routers/reports.py),
and every reading is written to the ledger.

The rules live in accounts.py (users), credentials.py (ID checks, certifications) and facilities.py
(hospitals); these endpoints call them, commit and answer.
"""
from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from .. import accounts, credentials, facilities, ledger
from ..db import get_db
from ..models import (ADMIN, REPORT_OPEN, Appointment, Certification, Document, Hospital, IdentityCheck, LedgerEntry,
                      Report, User)
from ..security import require
from ..serializers import cert_out, hospital_out, identity_out, user_out

router = APIRouter(prefix="/admin", tags=["admin"])
Admin = Depends(require(ADMIN))


class ReasonIn(BaseModel):
    reason: str = Field(min_length=3, max_length=1000)


@router.get("/stats")
def stats(_: User = Admin, db: Session = Depends(get_db)):
    def count(stmt):
        return db.scalar(select(func.count()).select_from(stmt.subquery()))
    users_by_role = dict(db.execute(select(User.role, func.count()).group_by(User.role)).all())
    appts = dict(db.execute(select(Appointment.status, func.count()).group_by(Appointment.status)).all())
    docs = dict(db.execute(select(Document.status, func.count()).group_by(Document.status)).all())
    return {
        "users_by_role": users_by_role,
        "pending_identity_checks": count(select(IdentityCheck.id).where(IdentityCheck.status == "pending_admin")),
        "pending_certifications": count(select(Certification.id).where(Certification.status == "pending")),
        "open_reports": count(select(Report.id).where(Report.status == REPORT_OPEN)),
        "appointments_by_status": appts,
        "documents_by_status": docs,
        "hospitals": count(select(Hospital.id)),
        "ledger_entries": count(select(LedgerEntry.id)),
    }


# ------------------------------------------------------------------ identity checks
@router.get("/identity-checks")
def identity_checks(status: str = "pending_admin", _: User = Admin, db: Session = Depends(get_db)):
    stmt = select(IdentityCheck).order_by(IdentityCheck.id.desc())
    if status != "all":
        stmt = stmt.where(IdentityCheck.status == status)
    return [identity_out(c, db.get(User, c.user_id)) for c in db.scalars(stmt)]


@router.post("/identity-checks/{cid}/approve")
def approve_identity(cid: int, admin: User = Admin, db: Session = Depends(get_db)):
    chk = credentials.approve_identity(db, admin, cid)
    db.commit()
    return identity_out(chk, db.get(User, chk.user_id))


@router.post("/identity-checks/{cid}/reject")
def reject_identity(cid: int, body: ReasonIn, admin: User = Admin, db: Session = Depends(get_db)):
    chk = credentials.reject_identity(db, admin, cid, body.reason)
    db.commit()
    return identity_out(chk, db.get(User, chk.user_id))


# ------------------------------------------------------------------ certifications
@router.get("/certifications")
def certifications(status: str = "pending", _: User = Admin, db: Session = Depends(get_db)):
    stmt = select(Certification).order_by(Certification.id.desc())
    if status != "all":
        stmt = stmt.where(Certification.status == status)
    return [cert_out(c, db.get(User, c.physician_id)) for c in db.scalars(stmt)]


@router.post("/certifications/{cid}/approve")
def approve_cert(cid: int, admin: User = Admin, db: Session = Depends(get_db)):
    c, phys = credentials.approve_certification(db, admin, cid)
    db.commit()
    return cert_out(c, phys)


@router.post("/certifications/{cid}/reject")
def reject_cert(cid: int, body: ReasonIn, admin: User = Admin, db: Session = Depends(get_db)):
    c, phys = credentials.reject_certification(db, admin, cid, body.reason)
    db.commit()
    return cert_out(c, phys)


# ------------------------------------------------------------------ users
@router.get("/users")
def users(role: str | None = None, status: str | None = None, q: str | None = None, _: User = Admin,
          db: Session = Depends(get_db)):
    stmt = select(User).order_by(User.id.desc())
    if role:
        stmt = stmt.where(User.role == role)
    if status:
        stmt = stmt.where(User.status == status)
    if q:
        like = f"%{q.strip()}%"
        stmt = stmt.where(or_(User.full_name.ilike(like), User.email.ilike(like), User.phone.ilike(like)))
    return [user_out(u) for u in db.scalars(stmt.limit(500))]


class UserUpdateIn(BaseModel):
    full_name: str | None = Field(default=None, min_length=3, max_length=120)
    phone: str | None = Field(default=None, min_length=8, max_length=20)


@router.patch("/users/{uid}")
def update_user(uid: int, body: UserUpdateIn, admin: User = Admin, db: Session = Depends(get_db)):
    u = accounts.admin_update(db, admin, uid, body.full_name, body.phone)
    db.commit()
    return user_out(u)


@router.post("/users/{uid}/block")
def block_user(uid: int, admin: User = Admin, db: Session = Depends(get_db)):
    u = accounts.block(db, admin, uid)
    db.commit()
    return user_out(u)


@router.post("/users/{uid}/unblock")
def unblock_user(uid: int, admin: User = Admin, db: Session = Depends(get_db)):
    u = accounts.unblock(db, admin, uid)
    db.commit()
    return user_out(u)


# ------------------------------------------------------------------ hospitals
class HospitalIn(BaseModel):
    name: str = Field(min_length=2, max_length=255)
    city: str = Field(min_length=2, max_length=64)
    address: str = Field(default="", max_length=255)
    rooms: list[str] = Field(default_factory=list)


class RoomIn(BaseModel):
    name: str = Field(min_length=1, max_length=64)


@router.post("/hospitals")
def create_hospital(body: HospitalIn, admin: User = Admin, db: Session = Depends(get_db)):
    h = facilities.create_hospital(db, admin, body.name, body.city, body.address, body.rooms)
    db.commit()
    return hospital_out(h)


@router.put("/hospitals/{hid}")
def update_hospital(hid: int, body: HospitalIn, admin: User = Admin, db: Session = Depends(get_db)):
    h = facilities.update_hospital(db, admin, hid, body.name, body.city, body.address)
    db.commit()
    return hospital_out(h)


@router.delete("/hospitals/{hid}")
def delete_hospital(hid: int, admin: User = Admin, db: Session = Depends(get_db)):
    facilities.delete_hospital(db, admin, hid)
    db.commit()
    return {"ok": True}


@router.post("/hospitals/{hid}/rooms")
def add_room(hid: int, body: RoomIn, admin: User = Admin, db: Session = Depends(get_db)):
    h = facilities.add_room(db, admin, hid, body.name)
    db.commit()
    return hospital_out(h)


@router.delete("/rooms/{rid}")
def delete_room(rid: int, admin: User = Admin, db: Session = Depends(get_db)):
    h = facilities.delete_room(db, admin, rid)
    db.commit()
    db.refresh(h)
    return hospital_out(h)


# ------------------------------------------------------------------ ledger
@router.get("/ledger")
def ledger_list(limit: int = 200, event_type: str | None = None, _: User = Admin, db: Session = Depends(get_db)):
    stmt = select(LedgerEntry).order_by(LedgerEntry.id.desc()).limit(max(1, min(limit, 1000)))
    if event_type:
        stmt = stmt.where(LedgerEntry.event_type == event_type)
    return [{"id": e.id, "event_type": e.event_type, "actor_id": e.actor_id, "subject_id": e.subject_id,
             "details": e.details, "prev_hash": e.prev_hash, "entry_hash": e.entry_hash,
             "created_at": e.created_at.isoformat()} for e in db.scalars(stmt)]


@router.get("/ledger/verify")
def ledger_verify(_: User = Admin, db: Session = Depends(get_db)):
    return ledger.verify_chain(db)
