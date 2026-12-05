"""Credentials: an adult's national ID card and a physician's certifications, and the administrator's
decisions on them.

An ID card upload is read in the background (pipeline.process_identity) and approved automatically when
the reading is clear; otherwise an administrator decides. Certifications are always decided by an
administrator: a physician can review documents and take appointments only with an approved one.

As in every domain module, the functions do not commit; the router does.
"""
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import ledger, pipeline
from .ai.national_id import normalize as normalize_nid
from .ai.national_id import parse as parse_nid
from .errors import BadRequest, Forbidden, Invalid, NotFound, Refused
from .models import ACTIVE, PATIENT, PENDING_CONTACT, PHYSICIAN, Certification, IdentityCheck, User
from .storage import Upload

OPEN_CHECK = ("pending_admin", "processing")


# ------------------------------------------------------------------ national ID (adults)
def national_id_to_check(db: Session, user: User, entered: str) -> str:
    """The normalised number, once the account may upload a card for it. Checked before the file is read."""
    if user.role not in (PATIENT, PHYSICIAN):
        raise Forbidden("Only patients and physicians verify a national ID")
    if user.is_child_or_elder:
        raise BadRequest("This account does not upload an ID card. A child's national ID number is "
                         "entered on the next screen; an elder's account needs none.")
    if user.status == PENDING_CONTACT:
        raise BadRequest("Confirm your verification code first")
    if user.status == ACTIVE and user.national_id:
        raise BadRequest("Your identity is already verified")
    nid = normalize_nid(entered)
    structure = parse_nid(nid)
    if not structure["valid"]:
        raise Invalid("National ID number is invalid: " + ", ".join(structure["errors"]))
    if db.scalar(select(User.id).where(User.national_id == nid, User.id != user.id)):
        raise Refused("This national ID is already linked to another account")
    if db.scalar(select(IdentityCheck).where(IdentityCheck.user_id == user.id,
                                             IdentityCheck.status.in_(OPEN_CHECK))):
        raise Refused("Your previous ID upload is still being reviewed")
    return nid


def submit_national_id(db: Session, user: User, nid: str, upload: Upload, filename: str | None) -> IdentityCheck:
    """Store the card; the router then starts pipeline.process_identity on it."""
    chk = IdentityCheck(user_id=user.id, national_id_entered=nid, file_path=upload.store("identity"),
                        filename=(filename or "national_id")[:255])
    db.add(chk)
    db.flush()
    ledger.append(db, "IDENTITY_UPLOADED", user.id, user.id, check_id=chk.id)
    return chk


def _open_check(db: Session, cid: int) -> IdentityCheck:
    chk = db.get(IdentityCheck, cid)
    if chk is None:
        raise NotFound("Not found")
    if chk.status not in OPEN_CHECK:
        raise Refused(f"Already {chk.status}")
    return chk


def approve_identity(db: Session, admin: User, cid: int) -> IdentityCheck:
    chk = _open_check(db, cid)
    if db.scalar(select(User.id).where(User.national_id == chk.national_id_entered, User.id != chk.user_id)):
        raise Refused("This national ID already belongs to another account")
    pipeline.approve_identity(db, chk, admin.id)
    return chk


def reject_identity(db: Session, admin: User, cid: int, reason: str) -> IdentityCheck:
    chk = _open_check(db, cid)
    chk.status, chk.reason, chk.reviewed_by = "rejected", reason, admin.id
    ledger.append(db, "IDENTITY_REJECTED", admin.id, chk.user_id, check_id=chk.id, reason=reason)
    return chk


# ------------------------------------------------------------------ certifications (physicians)
def add_certification(db: Session, physician: User, title: str, upload: Upload,
                      filename: str | None) -> Certification:
    c = Certification(physician_id=physician.id, title=title.strip()[:255] or "Certification",
                      file_path=upload.store("certifications"), filename=(filename or "certificate")[:255])
    db.add(c)
    if physician.physician.cert_status != "approved":
        physician.physician.cert_status = "pending"
    db.flush()
    ledger.append(db, "CERTIFICATION_UPLOADED", physician.id, physician.id, certification_id=c.id)
    return c


def _certification(db: Session, cid: int) -> tuple[Certification, User]:
    c = db.get(Certification, cid)
    if c is None:
        raise NotFound("Not found")
    return c, db.get(User, c.physician_id)


def approve_certification(db: Session, admin: User, cid: int) -> tuple[Certification, User]:
    c, phys = _certification(db, cid)
    c.status, c.reviewed_by, c.reason = "approved", admin.id, None
    phys.physician.cert_status = "approved"
    ledger.append(db, "CERTIFICATION_APPROVED", admin.id, phys.id, certification_id=c.id)
    return c, phys


def reject_certification(db: Session, admin: User, cid: int, reason: str) -> tuple[Certification, User]:
    c, phys = _certification(db, cid)
    c.status, c.reviewed_by, c.reason = "rejected", admin.id, reason
    # The physician stays approved while another certification is approved.
    still_approved = db.scalar(select(Certification.id).where(Certification.physician_id == phys.id,
                                                              Certification.status == "approved"))
    if not still_approved:
        pending = db.scalar(select(Certification.id).where(Certification.physician_id == phys.id,
                                                           Certification.status == "pending"))
        phys.physician.cert_status = "pending" if pending else "rejected"
    ledger.append(db, "CERTIFICATION_REJECTED", admin.id, phys.id, certification_id=c.id, reason=reason)
    return c, phys
