"""Physician search and pages, and a physician's own profile, certifications and slots.

The rules live in search.py, credentials.py, scheduling.py and consent.py; these endpoints call them,
commit and answer.
"""
from datetime import date, datetime, timedelta

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Response, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from .. import consent, credentials, scheduling
from .. import search as physician_search
from ..ai.catalog import SPECIALTIES
from ..db import get_db
from ..models import ACTIVE, PHYSICIAN, Appointment, Certification, Hospital, Rating, Room, Slot, User, server_now
from ..search import SLOT_WITH_PLACE as _SLOT_LOAD
from ..security import current_user, require
from ..serializers import cert_out, consent_out, hospital_out, iso, physician_card, slot_out
from ..storage import read_upload

router = APIRouter(tags=["physicians"])


@router.get("/meta")
def meta(db: Session = Depends(get_db)):
    cities = sorted({c for (c,) in db.execute(select(Hospital.city).distinct())})
    return {"specialties": SPECIALTIES, "cities": cities}


@router.get("/hospitals")
def list_hospitals(db: Session = Depends(get_db), _: User = Depends(current_user)):
    hs = db.scalars(select(Hospital).options(selectinload(Hospital.rooms)).order_by(Hospital.city, Hospital.name))
    return [hospital_out(h) for h in hs]


@router.get("/physicians")
def search(response: Response, q: str | None = None, specialty: str | None = None, city: str | None = None,
           on_date: date | None = Query(default=None, alias="date"), sort: str = "rating",
           db: Session = Depends(get_db), _: User = Depends(current_user)):
    results, source = physician_search.search(db, q=q, specialty=specialty, city=city, on_date=on_date, sort=sort)
    response.headers["X-Cache"] = source   # HIT, MISS, OFF or BYPASS (Redis unavailable)
    return results


# ------------------------------------------------------------------ physician self-service
# Declared before /physicians/{pid}/... so that "me" is never read as a physician id.
class ProfileIn(BaseModel):
    bio: str | None = Field(default=None, max_length=2000)
    years_experience: int | None = Field(default=None, ge=0, le=70)
    consultation_fee: int | None = Field(default=None, ge=0, le=100000)


@router.put("/physicians/me/profile")
def update_profile(body: ProfileIn, user: User = Depends(require(PHYSICIAN, active=False)),
                   db: Session = Depends(get_db)):
    p = user.physician
    for k, v in body.model_dump(exclude_none=True).items():
        setattr(p, k, v)
    db.commit()
    return physician_card(db, user)


@router.post("/physicians/me/certifications")
async def upload_certification(title: str = Form(...), file: UploadFile = File(...),
                               user: User = Depends(require(PHYSICIAN, active=False)),
                               db: Session = Depends(get_db)):
    up = await read_upload(file)
    c = credentials.add_certification(db, user, title, up, file.filename)
    db.commit()
    return cert_out(c)


@router.get("/physicians/me/certifications")
def my_certifications(user: User = Depends(require(PHYSICIAN, active=False)), db: Session = Depends(get_db)):
    return [cert_out(c) for c in db.scalars(select(Certification).where(Certification.physician_id == user.id)
                                            .order_by(Certification.id.desc()))]


class SlotsIn(BaseModel):
    room_id: int
    date: date
    start_time: str = Field(pattern=r"^\d{2}:\d{2}$")
    end_time: str = Field(pattern=r"^\d{2}:\d{2}$")
    duration_minutes: int = Field(ge=10, le=240)


@router.post("/physicians/me/slots")
def create_slots(body: SlotsIn, user: User = Depends(require(PHYSICIAN)), db: Session = Depends(get_db)):
    created, skipped = scheduling.open_slots(db, user, body.room_id, body.date, body.start_time, body.end_time,
                                             body.duration_minutes)
    db.commit()
    return {"created": len(created), "skipped_overlapping": skipped, "slots": [slot_out(s) for s in created]}


@router.get("/physicians/me/slots")
def my_slots(from_date: date | None = Query(default=None, alias="from"), days: int = Query(default=30, le=120),
             user: User = Depends(require(PHYSICIAN)), db: Session = Depends(get_db)):
    start = datetime.combine(from_date or date.today(), datetime.min.time())
    slots = db.scalars(select(Slot).options(_SLOT_LOAD).where(
        Slot.physician_id == user.id, Slot.state != "closed", Slot.start >= start,
        Slot.start < start + timedelta(days=days)).order_by(Slot.start))
    return [slot_out(s) for s in slots]


@router.delete("/physicians/me/slots/{sid}")
def delete_slot(sid: int, user: User = Depends(require(PHYSICIAN)), db: Session = Depends(get_db)):
    scheduling.remove_slot(db, user, sid)
    db.commit()
    return {"ok": True}


@router.get("/physicians/me/patients")
def my_patients(user: User = Depends(require(PHYSICIAN)), db: Session = Depends(get_db)):
    """Patients who currently give this physician consent (appointment or explicit)."""
    return [consent_out(db, c) for c in consent.patients_of(db, user)]


@router.get("/physicians/me/stats")
def my_stats(user: User = Depends(require(PHYSICIAN)), db: Session = Depends(get_db)):
    counts = dict(db.execute(select(Appointment.status, func.count()).where(Appointment.physician_id == user.id)
                             .group_by(Appointment.status)).all())
    return {"appointments": counts}


# ------------------------------------------------------------------ public physician pages
@router.get("/physicians/{pid}")
def physician_profile(pid: int, db: Session = Depends(get_db), _: User = Depends(current_user)):
    u = db.get(User, pid)
    if u is None or u.role != PHYSICIAN or u.physician is None:
        raise HTTPException(404, "Physician not found")
    card = physician_card(db, u)
    card["approved"] = u.status == ACTIVE and u.physician.cert_status == "approved"
    reviews = db.scalars(select(Rating).where(Rating.physician_id == pid).order_by(Rating.id.desc()).limit(20))
    card["reviews"] = [{"stars": r.stars, "comment": r.comment, "created_at": iso(r.created_at)} for r in reviews]
    hs = db.scalars(select(Hospital).join(Room).join(Slot).where(Slot.physician_id == pid,
                                                                 Slot.state != "closed").distinct())
    card["hospitals"] = [{"id": h.id, "name": h.name, "city": h.city, "address": h.address} for h in hs]
    return card


@router.get("/physicians/{pid}/slots")
def physician_slots(pid: int, from_date: date | None = Query(default=None, alias="from"),
                    days: int = Query(default=14, ge=1, le=60), db: Session = Depends(get_db),
                    _: User = Depends(current_user)):
    start = datetime.combine(from_date or date.today(), datetime.min.time())
    start = max(start, server_now())
    slots = db.scalars(select(Slot).options(_SLOT_LOAD).where(
        Slot.physician_id == pid, Slot.state == "free", Slot.start >= start,
        Slot.start < start + timedelta(days=days)).order_by(Slot.start))
    return [slot_out(s) for s in slots]
