"""Slots and appointments (Chapter 3, Section 3.4.3; Figure 4.9).

- A physician opens slots in a hospital room; a slot cannot overlap another of theirs.
- A patient books a free slot. Holding it is one conditional UPDATE, so two bookings can never both win
  (Equation 3.5, SC-8). Booking also starts the consent that lets the physician see the record.
- Status changes follow lifecycle.APPOINTMENT. Ending an appointment ends its consent and frees its slot.

The functions do not commit; the router does, so the hold, the appointment and the consent commit together.
"""
from datetime import date, datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import consent, ledger
from .access import approved_physician
from .errors import Invalid, NotFound, Refused
from .lifecycle import APPOINTMENT
from .models import Appointment, Rating, Room, Slot, User, server_now
from .security import actor_id


# ------------------------------------------------------------------ slots
def hold_slot(db: Session, slot_id: int) -> bool:
    """Atomically move a free future slot to held. Only one concurrent caller can win (SC-8)."""
    res = db.execute(update(Slot).where(Slot.id == slot_id, Slot.state == "free", Slot.start > server_now())
                     .values(state="held"))
    return res.rowcount == 1


def release_slot(db: Session, slot_id: int) -> None:
    db.execute(update(Slot).where(Slot.id == slot_id).values(state="free"))


def _at(day: date, hhmm: str) -> datetime:
    return datetime.combine(day, datetime.strptime(hhmm, "%H:%M").time())


def open_slots(db: Session, physician: User, room_id: int, day: date, start_time: str, end_time: str,
               minutes: int) -> tuple[list[Slot], int]:
    """Slots of [minutes] from start to end time. Returns the slots opened and how many overlapped."""
    room = db.get(Room, room_id)
    if room is None:
        raise NotFound("Room not found")
    try:
        start, end = _at(day, start_time), _at(day, end_time)
    except ValueError:
        raise Invalid("Times must be valid 24-hour times, e.g. 09:30") from None
    if end <= start:
        raise Invalid("End time must be after start time")
    if start < server_now():
        raise Invalid("Slots must be in the future")
    step = timedelta(minutes=minutes)
    created, skipped = [], 0
    t = start
    while t + step <= end:
        # Another room at the same time would double-book the physician. Closed slots do not count.
        if db.scalar(select(Slot.id).where(Slot.physician_id == physician.id, Slot.state != "closed",
                                           Slot.start < t + step, Slot.end > t)):
            skipped += 1
        else:
            closed = db.scalar(select(Slot).where(Slot.physician_id == physician.id, Slot.start == t,
                                                  Slot.state == "closed"))
            if closed is not None:
                # Reopen a slot that was removed earlier (its start time is unique per physician).
                closed.room_id, closed.end, closed.state = room.id, t + step, "free"
                created.append(closed)
            else:
                s = Slot(physician_id=physician.id, room_id=room.id, start=t, end=t + step)
                try:
                    with db.begin_nested():
                        db.add(s)
                    created.append(s)
                except IntegrityError:
                    skipped += 1
        t += step
    return created, skipped


def remove_slot(db: Session, physician: User, sid: int) -> None:
    s = db.get(Slot, sid)
    if s is None or s.physician_id != physician.id or s.state == "closed":
        raise NotFound("Slot not found")
    if s.state != "free":
        raise Refused("This slot is booked; cancel the appointment instead")
    if db.scalar(select(Appointment.id).where(Appointment.slot_id == s.id).limit(1)):
        # Cancelled or rejected appointments still point at this slot: keep the row, hide the slot.
        s.state = "closed"
    else:
        db.delete(s)


# ------------------------------------------------------------------ appointments
def appointment_for(db: Session, user: User, aid: int) -> Appointment:
    """One of the user's own appointments (as patient or as physician)."""
    a = db.get(Appointment, aid)
    if a is None or user.id not in (a.patient_id, a.physician_id):
        raise NotFound("Appointment not found")
    return a


def book(db: Session, patient: User, slot_id: int, reason: str) -> Appointment:
    slot = db.get(Slot, slot_id)
    if slot is None:
        raise NotFound("Slot not found")
    if not approved_physician(db.get(User, slot.physician_id)):
        raise Refused("This physician is not accepting appointments")
    if not hold_slot(db, slot.id):
        db.rollback()
        raise Refused("Sorry, this slot was just taken. Please choose another time.")
    appt = Appointment(patient_id=patient.id, physician_id=slot.physician_id, slot_id=slot.id,
                       booked_by=actor_id(patient), reason=reason.strip(), status="requested")
    db.add(appt)
    db.flush()
    ledger.append(db, "APPOINTMENT_REQUESTED", patient.id, patient.id, appointment_id=appt.id, slot_id=slot.id,
                  physician_id=slot.physician_id)
    consent.start_for_appointment(db, appt)
    return appt


def _close(db: Session, a: Appointment, user: User, action: str, why: str, note: str | None = None) -> None:
    """Move to a status that ends the appointment: the slot is freed (unless it took place) and consent ends."""
    APPOINTMENT.move(a, action)
    if note is not None:
        a.note = note or None
    if action != "complete":
        release_slot(db, a.slot_id)
    consent.end_for_appointment(db, a, user.id, why)


def cancel(db: Session, user: User, aid: int, note: str) -> Appointment:
    a = appointment_for(db, user, aid)
    _close(db, a, user, "cancel", "appointment cancelled", note)
    ledger.append(db, "APPOINTMENT_CANCELLED", user.id, a.patient_id, appointment_id=a.id, by=user.role)
    return a


def reschedule(db: Session, patient: User, aid: int, slot_id: int) -> Appointment:
    a = appointment_for(db, patient, aid)
    APPOINTMENT.check(a, "reschedule")
    new = db.get(Slot, slot_id)
    if new is None or new.physician_id != a.physician_id:
        raise Invalid("Choose another slot of the same physician")
    if not hold_slot(db, new.id):
        db.rollback()
        raise Refused("That slot is no longer free")
    release_slot(db, a.slot_id)
    old = a.slot_id
    a.slot_id = new.id
    APPOINTMENT.move(a, "reschedule")
    ledger.append(db, "APPOINTMENT_RESCHEDULED", patient.id, patient.id, appointment_id=a.id, old_slot=old,
                  new_slot=new.id)
    return a


def accept(db: Session, physician: User, aid: int) -> Appointment:
    a = appointment_for(db, physician, aid)
    APPOINTMENT.move(a, "accept")
    ledger.append(db, "APPOINTMENT_ACCEPTED", physician.id, a.patient_id, appointment_id=a.id)
    return a


def reject(db: Session, physician: User, aid: int, note: str) -> Appointment:
    a = appointment_for(db, physician, aid)
    _close(db, a, physician, "reject", "appointment rejected", note)
    ledger.append(db, "APPOINTMENT_REJECTED", physician.id, a.patient_id, appointment_id=a.id)
    return a


def complete(db: Session, physician: User, aid: int) -> Appointment:
    a = appointment_for(db, physician, aid)
    _close(db, a, physician, "complete", "appointment completed")
    ledger.append(db, "APPOINTMENT_COMPLETED", physician.id, a.patient_id, appointment_id=a.id)
    return a


def rate(db: Session, patient: User, aid: int, stars: int, comment: str) -> Appointment:
    a = appointment_for(db, patient, aid)
    if a.status != "completed":
        raise Refused("You can rate a physician only after a completed appointment")
    if db.scalar(select(Rating.id).where(Rating.appointment_id == a.id)):
        raise Refused("You already rated this appointment")
    db.add(Rating(appointment_id=a.id, patient_id=patient.id, physician_id=a.physician_id, stars=stars,
                  comment=comment.strip()))
    ledger.append(db, "PHYSICIAN_RATED", patient.id, a.physician_id, appointment_id=a.id, stars=stars)
    return a
