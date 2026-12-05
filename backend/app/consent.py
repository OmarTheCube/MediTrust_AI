"""Consent: a patient's permission for one physician to see their record (Chapter 3, Section 3.4.3).

A consent starts when the patient books an appointment (and ends with it), or when the patient gives it
explicitly (and ends when they revoke it). Every start and end is written to the ledger. Whether a consent
is active is asked through access.has_consent. The functions do not commit; the router does.
"""
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import ledger
from .errors import NotFound, Refused
from .models import PHYSICIAN, Appointment, Consent, User, server_now


def grant(db: Session, patient: User, physician_id: int) -> Consent:
    ph = db.get(User, physician_id)
    if ph is None or ph.role != PHYSICIAN:
        raise NotFound("Physician not found")
    if db.scalar(select(Consent.id).where(Consent.patient_id == patient.id, Consent.physician_id == ph.id,
                                          Consent.source == "explicit", Consent.status == "active")):
        raise Refused("This physician already has your consent")
    c = Consent(patient_id=patient.id, physician_id=ph.id, source="explicit", status="active")
    db.add(c)
    db.flush()
    ledger.append(db, "CONSENT_GRANTED", patient.id, patient.id, consent_id=c.id, physician_id=ph.id,
                  source="explicit")
    return c


def revoke(db: Session, patient: User, cid: int) -> Consent:
    c = db.get(Consent, cid)
    if c is None or c.patient_id != patient.id:
        raise NotFound("Consent not found")
    if c.status != "active":
        raise Refused("This consent is not active")
    c.status, c.end = "revoked", server_now()
    ledger.append(db, "CONSENT_REVOKED", patient.id, patient.id, consent_id=c.id, physician_id=c.physician_id)
    return c


def start_for_appointment(db: Session, appt: Appointment) -> Consent:
    c = Consent(patient_id=appt.patient_id, physician_id=appt.physician_id, source="appointment",
                appointment_id=appt.id, status="active")
    db.add(c)
    db.flush()
    ledger.append(db, "CONSENT_GRANTED", appt.patient_id, appt.patient_id, consent_id=c.id,
                  physician_id=appt.physician_id, source="appointment")
    return c


def end_for_appointment(db: Session, appt: Appointment, actor: int, why: str) -> None:
    for c in db.scalars(select(Consent).where(Consent.appointment_id == appt.id, Consent.status == "active")):
        c.status, c.end = "ended", server_now()
        ledger.append(db, "CONSENT_ENDED", actor, appt.patient_id, consent_id=c.id, physician_id=c.physician_id,
                      reason=why)


def patients_of(db: Session, physician: User) -> list[Consent]:
    """The newest active consent of each patient who currently gives this physician consent."""
    seen, out = set(), []
    for c in db.scalars(select(Consent).where(Consent.physician_id == physician.id, Consent.status == "active")
                        .order_by(Consent.id.desc())):
        if c.patient_id not in seen:
            seen.add(c.patient_id)
            out.append(c)
    return out
