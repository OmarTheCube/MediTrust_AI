"""Reports between users and the warnings that follow (see routers/reports.py for the full rules).

- Patients report physicians; physicians report patients they have messaged or seen. Nobody reports an
  administrator or themselves. One open report per pair at a time.
- An administrator validates a report (with a warning the reported user must acknowledge), dismisses it, or
  deletes it. Status changes follow lifecycle.REPORT.
- To judge a report, the administrator can read the two people's conversation; every reading is written to
  the ledger, and so is the report's text, which therefore outlives a deleted report.

The functions do not commit; the router does.
"""
from sqlalchemy import exists, or_, select
from sqlalchemy.orm import Session

from . import ledger
from .errors import NotFound, Refused
from .lifecycle import REPORT
from .models import (ADMIN, PATIENT, PHYSICIAN, REPORT_OPEN, AccountWarning, Appointment, Conversation, Message,
                     Report, User, server_now)
from .security import actor_id


# ------------------------------------------------------------------ filing
def has_contact(db: Session, physician_id: int, patient_id: int) -> bool:
    return bool(db.scalar(select(exists().where(Conversation.physician_id == physician_id,
                                                Conversation.patient_id == patient_id)))
                or db.scalar(select(exists().where(Appointment.physician_id == physician_id,
                                                   Appointment.patient_id == patient_id))))


def may_report(db: Session, reporter: User, target: User | None) -> bool:
    if target is None or target.id == reporter.id or target.role == ADMIN:
        return False
    if reporter.role == PATIENT:
        return target.role == PHYSICIAN
    if reporter.role == PHYSICIAN:
        return target.role == PATIENT and has_contact(db, reporter.id, target.id)
    return False


def check_report(db: Session, reporter: User, reported_id: int, conversation_id: int | None) -> User:
    """The person to report, once every rule allows the report. Returns before anything is written, so the
    router can apply its rate limit between the checks and the write."""
    target = db.get(User, reported_id)
    if not may_report(db, reporter, target):
        raise NotFound("You can report a physician, or a patient you have messaged or seen.")
    if conversation_id is not None:
        c = db.get(Conversation, conversation_id)
        if c is None or {c.patient_id, c.physician_id} != {reporter.id, target.id}:
            raise NotFound("Conversation not found")
    if db.scalar(select(exists().where(Report.reporter_id == reporter.id, Report.reported_id == target.id,
                                       Report.status == REPORT_OPEN))):
        raise Refused("You already reported this person. An administrator will review it.")
    return target


def file_report(db: Session, reporter: User, target: User, category: str, description: str,
                conversation_id: int | None) -> Report:
    r = Report(reporter_id=reporter.id, reported_id=target.id, on_behalf_by=reporter.acting_guardian_id,
               category=category, description=description, conversation_id=conversation_id)
    db.add(r)
    db.flush()
    ledger.append(db, "REPORT_FILED", reporter.id, target.id, report_id=r.id, category=r.category,
                  description=r.description, conversation_id=r.conversation_id)
    return r


# ------------------------------------------------------------------ warnings
def acknowledge(db: Session, user: User, wid: int) -> AccountWarning:
    w = db.get(AccountWarning, wid)
    if w is None or w.user_id != user.id:
        raise NotFound("Warning not found")
    if w.acknowledged_at is None:
        w.acknowledged_at, w.acknowledged_by = server_now(), actor_id(user)
        ledger.append(db, "WARNING_ACKNOWLEDGED", user.id, user.id, warning_id=w.id)
    return w


# ------------------------------------------------------------------ administrators
def get_report(db: Session, rid: int) -> Report:
    r = db.get(Report, rid)
    if r is None:
        raise NotFound("Report not found")
    return r


def pair_conversation(db: Session, r: Report) -> Conversation | None:
    """The conversation between the reporter and the reported person, whichever of them is the patient."""
    if r.conversation_id is not None:
        return db.get(Conversation, r.conversation_id)
    return db.scalar(select(Conversation).where(
        or_((Conversation.patient_id == r.reporter_id) & (Conversation.physician_id == r.reported_id),
            (Conversation.patient_id == r.reported_id) & (Conversation.physician_id == r.reporter_id)),
        Conversation.last_message_at.is_not(None)))


def validate(db: Session, admin: User, rid: int, warning: str, note: str | None) -> Report:
    r = get_report(db, rid)
    REPORT.move(r, "validate")
    r.admin_note, r.reviewed_by, r.reviewed_at = note, admin.id, server_now()
    w = AccountWarning(user_id=r.reported_id, report_id=r.id, message=warning.strip(), issued_by=admin.id)
    db.add(w)
    db.flush()
    ledger.append(db, "REPORT_VALIDATED", admin.id, r.reported_id, report_id=r.id, note=r.admin_note)
    ledger.append(db, "USER_WARNED", admin.id, r.reported_id, report_id=r.id, warning_id=w.id, message=w.message)
    return r


def dismiss(db: Session, admin: User, rid: int, note: str | None) -> Report:
    r = get_report(db, rid)
    REPORT.move(r, "dismiss")
    r.admin_note, r.reviewed_by, r.reviewed_at = note, admin.id, server_now()
    ledger.append(db, "REPORT_DISMISSED", admin.id, r.reported_id, report_id=r.id, note=r.admin_note)
    return r


def delete(db: Session, admin: User, rid: int) -> None:
    r = get_report(db, rid)
    for w in db.scalars(select(AccountWarning).where(AccountWarning.report_id == r.id)):
        w.report_id = None   # a warning already given stays on the user's account
    ledger.append(db, "REPORT_DELETED", admin.id, r.reported_id, report_id=r.id, status=r.status,
                  reporter_id=r.reporter_id, category=r.category, description=r.description)
    db.delete(r)


def _report_conversation(db: Session, rid: int) -> tuple[Report, Conversation]:
    r = get_report(db, rid)
    c = pair_conversation(db, r)
    if c is None:
        raise NotFound("These two people have no conversation")
    return r, c


def read_conversation(db: Session, admin: User, rid: int) -> tuple[Report, Conversation, list[Message]]:
    """The whole conversation of a report, oldest first. The reading is written to the ledger."""
    r, c = _report_conversation(db, rid)
    msgs = list(db.scalars(select(Message).where(Message.conversation_id == c.id).order_by(Message.id)))
    ledger.append(db, "REPORT_CONVERSATION_READ", admin.id, c.patient_id, report_id=r.id, conversation_id=c.id,
                  physician_id=c.physician_id)
    return r, c, msgs


def open_conversation_file(db: Session, admin: User, rid: int, mid: int) -> Message:
    r, c = _report_conversation(db, rid)
    m = db.get(Message, mid)
    if m is None or m.conversation_id != c.id or not m.file_path:
        raise NotFound("Document not found")
    ledger.append(db, "REPORT_FILE_VIEWED", admin.id, c.patient_id, report_id=r.id, conversation_id=c.id,
                  message_id=m.id)
    return m
