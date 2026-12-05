"""Who may see what (Equation 3.4, Table 3.6). Questions only: nothing here changes the database.

- A patient sees their own record.
- A physician sees a patient's record while the patient's consent is active (consent.py).
- A specialty reviewer sees the one document waiting for review in their specialty, not the rest of the record.
- Patients can book and message only physicians who are active and hold an approved certification.
"""
from sqlalchemy import select
from sqlalchemy.orm import Session

from .models import ACTIVE, PHYSICIAN, Conflict, Consent, Document, User


def has_consent(db: Session, patient_id: int, physician_id: int) -> bool:
    """Equation 3.4: an active consent from the patient to this physician."""
    return db.scalar(select(Consent.id).where(Consent.patient_id == patient_id,
                                              Consent.physician_id == physician_id,
                                              Consent.status == "active")) is not None


def approved_physician(phys: User | None) -> bool:
    """A physician patients can book and message."""
    return (phys is not None and phys.role == PHYSICIAN and phys.status == ACTIVE and phys.physician is not None
            and phys.physician.cert_status == "approved")


def can_review(user: User, doc: Document) -> bool:
    """An approved physician of the document's specialty."""
    return (user.role == PHYSICIAN and user.physician is not None
            and user.physician.cert_status == "approved" and doc.specialty == user.physician.specialty)


def may_view_document(db: Session, user: User, doc: Document) -> bool:
    return user.id == doc.patient_id or (user.role == PHYSICIAN and (can_review(user, doc)
                                                                      or has_consent(db, doc.patient_id, user.id)))


def may_resolve(db: Session, user: User, c: Conflict) -> bool:
    """A reviewer of the conflict's specialty, or a physician the patient gave consent to."""
    return c.specialty == user.physician.specialty or has_consent(db, c.patient_id, user.id)
