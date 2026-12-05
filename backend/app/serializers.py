"""Plain-dict serializers used by the routers (kept explicit so the Flutter client is easy to match)."""
from sqlalchemy import and_, func, or_, select
from sqlalchemy.orm import Session

from .models import (ADULT, GUARDED, PATIENT, PENDING_ID, S_PEND, S_REJ, S_VER, AccountWarning, Appointment,
                     Certification, ClinicalElement, Conflict, Consent, Document, Hospital, IdentityCheck,
                     PhysicianProfile, Rating, Slot, User, server_now)


def iso(dt):
    return dt.isoformat() if dt else None


def warning_out(w: AccountWarning) -> dict:
    return {"id": w.id, "message": w.message, "created_at": iso(w.created_at),
            "acknowledged_at": iso(w.acknowledged_at)}


def user_out(u: User, db: Session | None = None) -> dict:
    out = {"id": u.id, "email": u.email, "phone": u.phone, "full_name": u.full_name, "role": u.role,
           "status": u.status, "national_id": u.national_id, "birth_date": u.birth_date, "gender": u.gender,
           "created_at": iso(u.created_at), "account_type": u.account_type or "adult",
           "guardian_email": u.guardian_email, "email_verified": u.email_verified_at is not None,
           "locked": bool(u.locked_until and u.locked_until > server_now())}
    if u.physician is not None:
        p = u.physician
        out["physician"] = {"specialty": p.specialty, "bio": p.bio, "years_experience": p.years_experience,
                            "consultation_fee": p.consultation_fee, "cert_status": p.cert_status}
    if db is not None:
        chk = db.scalar(select(IdentityCheck).where(IdentityCheck.user_id == u.id)
                        .order_by(IdentityCheck.id.desc()).limit(1))
        out["identity_check"] = identity_out(chk) if chk else None
        # Warnings from an administrator the user has not acknowledged yet: the app shows them first.
        out["warnings"] = [warning_out(w) for w in db.scalars(
            select(AccountWarning).where(AccountWarning.user_id == u.id, AccountWarning.acknowledged_at.is_(None))
            .order_by(AccountWarning.id))]
        if u.acting_guardian_id:
            g = db.get(User, u.acting_guardian_id)
            out["acting_guardian"] = {"id": g.id, "full_name": g.full_name}
        elif u.role == PATIENT and (u.account_type or ADULT) == ADULT:
            # People linked to this account, plus (once its email is verified) people who named that email as
            # their guardian and are not linked yet (see accounts.link_dependents).
            mine = User.guardian_id == u.id
            if u.email_verified_at is not None:
                mine = or_(mine, and_(User.guardian_id.is_(None),
                                      func.lower(User.guardian_email) == u.email.lower()))
            out["dependents"] = db.scalar(select(func.count(User.id)).where(User.account_type.in_(GUARDED), mine))
    return out


def identity_out(c: IdentityCheck, with_user: User | None = None) -> dict:
    out = {"id": c.id, "user_id": c.user_id, "national_id_entered": c.national_id_entered,
           "ocr_number": c.ocr_number, "confidence": c.confidence, "checks": c.checks or {},
           "status": c.status, "reason": c.reason, "filename": c.filename, "created_at": iso(c.created_at)}
    if with_user is not None:
        out["user"] = {"id": with_user.id, "full_name": with_user.full_name, "email": with_user.email,
                       "role": with_user.role}
    return out


def cert_out(c: Certification, with_user: User | None = None) -> dict:
    out = {"id": c.id, "physician_id": c.physician_id, "title": c.title, "filename": c.filename,
           "status": c.status, "reason": c.reason, "created_at": iso(c.created_at)}
    if with_user is not None:
        out["physician"] = {"id": with_user.id, "full_name": with_user.full_name, "email": with_user.email,
                            "specialty": with_user.physician.specialty if with_user.physician else None}
    return out


def hospital_out(h: Hospital) -> dict:
    return {"id": h.id, "name": h.name, "city": h.city, "address": h.address,
            "rooms": [{"id": r.id, "name": r.name} for r in h.rooms]}


def slot_out(s: Slot) -> dict:
    h = s.room.hospital
    return {"id": s.id, "physician_id": s.physician_id, "start": iso(s.start), "end": iso(s.end),
            "state": s.state, "room": {"id": s.room.id, "name": s.room.name},
            "hospital": {"id": h.id, "name": h.name, "city": h.city, "address": h.address}}


def rating_summary(db: Session, physician_id: int) -> dict:
    avg, n = db.execute(select(func.avg(Rating.stars), func.count(Rating.id))
                        .where(Rating.physician_id == physician_id)).one()
    return {"average": round(float(avg), 2) if avg else None, "count": int(n)}


def physician_card(db: Session, u: User, rating: dict | None = None) -> dict:
    p: PhysicianProfile = u.physician
    return {"id": u.id, "full_name": u.full_name, "specialty": p.specialty, "bio": p.bio,
            "years_experience": p.years_experience, "consultation_fee": p.consultation_fee,
            "rating": rating if rating is not None else rating_summary(db, u.id)}


def element_out(e: ClinicalElement) -> dict:
    return {"id": e.id, "document_id": e.document_id, "attribute": e.attribute, "label": e.label,
            "value": e.value, "unit": e.unit, "is_critical": e.is_critical, "state": e.state,
            "confidence": e.confidence, "audit_sample": e.audit_sample,
            "provenance": {"source_type": e.source_type, "actor_id": e.actor_id, "document_ref": e.document_id,
                           "timestamp": iso(e.updated_at or e.created_at), "confidence_score": e.confidence,
                           "reviewed_by": e.reviewed_by},
            "review_note": e.review_note}


def document_out(d: Document, with_elements: bool = True) -> dict:
    out = {"id": d.id, "patient_id": d.patient_id, "filename": d.filename, "mime": d.mime, "status": d.status,
           "doc_type": d.doc_type, "type_confidence": d.type_confidence, "ocr_confidence": d.ocr_confidence,
           "specialty": d.specialty, "provider": d.provider, "reject_reason": d.reject_reason,
           "correction_requested": d.correction_requested, "correction_note": d.correction_note,
           "created_at": iso(d.created_at)}
    if with_elements:
        out["elements"] = [element_out(e) for e in sorted(d.elements, key=lambda x: x.id)]
    return out


def conflict_out(db: Session, c: Conflict) -> dict:
    a, b = db.get(ClinicalElement, c.element_a_id), db.get(ClinicalElement, c.element_b_id)
    p = db.get(User, c.patient_id)
    return {"id": c.id, "patient_id": c.patient_id, "patient_name": p.full_name if p else None, "rule": c.rule,
            "description": c.description, "specialty": c.specialty, "status": c.status,
            "resolution": c.resolution, "resolution_note": c.resolution_note,
            "element_a": element_out(a) if a else None, "element_b": element_out(b) if b else None,
            "created_at": iso(c.created_at)}


def appointment_out(db: Session, a: Appointment) -> dict:
    patient, physician = db.get(User, a.patient_id), db.get(User, a.physician_id)
    rating = db.scalar(select(Rating).where(Rating.appointment_id == a.id))
    return {"id": a.id, "status": a.status, "reason": a.reason, "note": a.note,
            "booked_by_guardian": a.booked_by != a.patient_id,
            "created_at": iso(a.created_at), "slot": slot_out(a.slot),
            "patient": {"id": patient.id, "full_name": patient.full_name, "gender": patient.gender,
                        "birth_date": patient.birth_date, "account_type": patient.account_type or "adult"},
            "physician": {"id": physician.id, "full_name": physician.full_name,
                          "specialty": physician.physician.specialty if physician.physician else None},
            "rating": {"stars": rating.stars, "comment": rating.comment} if rating else None}


def consent_out(db: Session, c: Consent) -> dict:
    ph, pt = db.get(User, c.physician_id), db.get(User, c.patient_id)
    return {"id": c.id, "source": c.source, "appointment_id": c.appointment_id, "scope": c.scope,
            "status": c.status, "start": iso(c.start), "end": iso(c.end),
            "physician": {"id": ph.id, "full_name": ph.full_name,
                          "specialty": ph.physician.specialty if ph.physician else None},
            "patient": {"id": pt.id, "full_name": pt.full_name}}


def profile_out(db: Session, patient: User) -> dict:
    """The evidence-based profile: verified and pending values, and open conflicts (rejected values left out)."""
    els = list(db.scalars(select(ClinicalElement).where(ClinicalElement.patient_id == patient.id,
                                                        ClinicalElement.state != S_REJ)
                          .order_by(ClinicalElement.attribute, ClinicalElement.id.desc())))
    conflicts = db.scalars(select(Conflict).where(Conflict.patient_id == patient.id, Conflict.status == "open"))
    return {"patient": {"id": patient.id, "full_name": patient.full_name, "gender": patient.gender,
                        "birth_date": patient.birth_date, "account_type": patient.account_type or "adult"},
            "verified": [element_out(e) for e in els if e.state == S_VER],
            "pending": [element_out(e) for e in els if e.state == S_PEND],
            "conflicts": [conflict_out(db, c) for c in conflicts]}


def dependent_out(d: User) -> dict:
    """A child or elder in their guardian's Family tab."""
    return {"id": d.id, "full_name": d.full_name, "email": d.email, "account_type": d.account_type,
            "status": d.status, "birth_date": d.birth_date, "needs_national_id": d.status == PENDING_ID}
