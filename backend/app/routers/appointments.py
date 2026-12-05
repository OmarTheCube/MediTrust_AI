"""Appointment endpoints. The rules (slot holding, consent, allowed status changes) live in scheduling.py."""
from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import scheduling
from ..db import get_db
from ..models import PATIENT, PHYSICIAN, Appointment, Slot, User
from ..security import ensure_can_act, require
from ..serializers import appointment_out

router = APIRouter(tags=["appointments"])


class BookIn(BaseModel):
    slot_id: int
    reason: str = Field(default="", max_length=1000)


class NoteIn(BaseModel):
    note: str = Field(default="", max_length=1000)


class RescheduleIn(BaseModel):
    slot_id: int


class RatingIn(BaseModel):
    stars: int = Field(ge=1, le=5)
    comment: str = Field(default="", max_length=1000)


@router.post("/appointments")
def book(body: BookIn, user: User = Depends(require(PATIENT)), db: Session = Depends(get_db)):
    ensure_can_act(user)
    appt = scheduling.book(db, user, body.slot_id, body.reason)
    db.commit()  # slot hold, appointment and consent commit together
    return appointment_out(db, appt)


@router.get("/appointments")
def list_appointments(status: str | None = None, user: User = Depends(require(PATIENT, PHYSICIAN)),
                      db: Session = Depends(get_db)):
    col = Appointment.patient_id if user.role == PATIENT else Appointment.physician_id
    stmt = select(Appointment).join(Slot).where(col == user.id)
    if status:
        stmt = stmt.where(Appointment.status.in_(status.split(",")))
    stmt = stmt.order_by(Slot.start.desc())
    return [appointment_out(db, a) for a in db.scalars(stmt)]


@router.get("/appointments/{aid}")
def get_appointment(aid: int, user: User = Depends(require(PATIENT, PHYSICIAN)), db: Session = Depends(get_db)):
    return appointment_out(db, scheduling.appointment_for(db, user, aid))


@router.post("/appointments/{aid}/cancel")
def cancel(aid: int, body: NoteIn, user: User = Depends(require(PATIENT, PHYSICIAN)),
           db: Session = Depends(get_db)):
    ensure_can_act(user)
    a = scheduling.cancel(db, user, aid, body.note)
    db.commit()
    return appointment_out(db, a)


@router.post("/appointments/{aid}/reschedule")
def reschedule(aid: int, body: RescheduleIn, user: User = Depends(require(PATIENT)),
               db: Session = Depends(get_db)):
    ensure_can_act(user)
    a = scheduling.reschedule(db, user, aid, body.slot_id)
    db.commit()
    db.refresh(a)
    return appointment_out(db, a)


@router.post("/appointments/{aid}/accept")
def accept(aid: int, user: User = Depends(require(PHYSICIAN)), db: Session = Depends(get_db)):
    a = scheduling.accept(db, user, aid)
    db.commit()
    return appointment_out(db, a)


@router.post("/appointments/{aid}/reject")
def reject(aid: int, body: NoteIn, user: User = Depends(require(PHYSICIAN)), db: Session = Depends(get_db)):
    a = scheduling.reject(db, user, aid, body.note)
    db.commit()
    return appointment_out(db, a)


@router.post("/appointments/{aid}/complete")
def complete(aid: int, user: User = Depends(require(PHYSICIAN)), db: Session = Depends(get_db)):
    a = scheduling.complete(db, user, aid)
    db.commit()
    return appointment_out(db, a)


@router.post("/appointments/{aid}/rating")
def rate(aid: int, body: RatingIn, user: User = Depends(require(PATIENT)), db: Session = Depends(get_db)):
    ensure_can_act(user)
    a = scheduling.rate(db, user, aid, body.stars, body.comment)
    db.commit()
    return appointment_out(db, a)
