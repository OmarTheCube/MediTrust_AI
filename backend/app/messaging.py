"""Conversations between a patient and a physician (see routers/messages.py for the full rules).

- Only a patient opens a conversation, with an approved physician.
- A physician writes only after the patient has, and only to an active patient. Physicians send no files.
- Every message is stored and also appended to the permanent transcript (chatlog.py) before the commit, so
  the legal record holds every message that was attempted.

The functions do not commit; the router does.
"""
from sqlalchemy import exists, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from . import chatlog, ledger
from .access import approved_physician
from .errors import Forbidden, NotFound, Refused
from .models import ACTIVE, PATIENT, PHYSICIAN, Conversation, Message, User, server_now
from .storage import Upload

UNAVAILABLE = "This physician is not available on MediTrust at the moment"


def conversation_for(db: Session, user: User, cid: int) -> Conversation:
    """One of the user's own conversations."""
    c = db.get(Conversation, cid)
    if c is None or user.id not in (c.patient_id, c.physician_id):
        raise NotFound("Conversation not found")
    return c


def conversation_to_read(db: Session, user: User, cid: int) -> Conversation:
    """As conversation_for, but a physician does not see a conversation the patient has not written in."""
    c = conversation_for(db, user, cid)
    if user.role == PHYSICIAN and c.last_message_at is None:
        raise NotFound("Conversation not found")
    return c


def patient_started(db: Session, c: Conversation) -> bool:
    return bool(db.scalar(select(exists().where(Message.conversation_id == c.id,
                                                Message.sender_id == c.patient_id))))


def can_send(db: Session, c: Conversation, user: User, patient: User, physician: User) -> bool:
    if user.role == PATIENT:
        return approved_physician(physician) and not user.needs_guardian_to_act
    return patient.status == ACTIVE and patient_started(db, c)


def open_conversation(db: Session, patient: User, physician_id: int) -> Conversation:
    """The patient's conversation with one physician, created if needed. It shows up for the physician only
    once the patient has written something."""
    phys = db.get(User, physician_id)
    if phys is None or phys.role != PHYSICIAN:
        raise NotFound("Physician not found")
    pair = select(Conversation).where(Conversation.patient_id == patient.id, Conversation.physician_id == phys.id)
    c = db.scalar(pair)
    if c is None:
        if not approved_physician(phys):
            raise Refused(UNAVAILABLE)
        c = Conversation(patient_id=patient.id, physician_id=phys.id)
        try:
            with db.begin_nested():
                db.add(c)
        except IntegrityError:  # opened at the same moment from another device
            c = db.scalar(pair)
    return c


def mark_read(c: Conversation, user: User, newest_id: int) -> None:
    if user.id == c.patient_id:
        c.patient_read_id = max(c.patient_read_id or 0, newest_id)
    else:
        c.physician_read_id = max(c.physician_read_id or 0, newest_id)


def check_can_attach(user: User) -> None:
    if user.role != PATIENT:
        raise Forbidden("Physicians cannot send files to patients")


def check_can_post(db: Session, c: Conversation, user: User) -> None:
    if user.role == PHYSICIAN:
        if not patient_started(db, c):
            raise Forbidden("You can write to a patient only after they have written to you")
        if db.get(User, c.patient_id).status != ACTIVE:
            raise Refused("This patient's account is not active")
    elif not approved_physician(db.get(User, c.physician_id)):
        raise Refused(UNAVAILABLE)


def post(db: Session, c: Conversation, user: User, text: str, upload: Upload | None = None) -> Message:
    """Store a message (checked with check_can_post first) and append it to the transcript."""
    patient, physician = db.get(User, c.patient_id), db.get(User, c.physician_id)
    m = Message(conversation_id=c.id, sender_id=user.id, on_behalf_by=user.acting_guardian_id, body=text,
                created_at=server_now())
    if upload is not None:
        m.file_path = upload.store(chatlog.files_folder(c.patient_id))
        m.filename, m.mime, m.sha256, m.size = ((upload.filename or "document")[:255], upload.mime, upload.sha256,
                                                len(upload.data))
    db.add(m)
    db.flush()
    first = c.last_message_at is None
    c.last_message_at = m.created_at
    mark_read(c, user, m.id)
    if first:
        ledger.append(db, "CONVERSATION_STARTED", user.id, c.patient_id, conversation_id=c.id,
                      physician_id=c.physician_id)
    if upload is not None:
        ledger.append(db, "CHAT_FILE_SHARED", user.id, c.patient_id, conversation_id=c.id, message_id=m.id,
                      physician_id=c.physician_id, sha256=m.sha256)

    record = {"type": "message", "message_id": m.id, "sender": "patient" if user.id == c.patient_id else "physician",
              "sender_id": user.id, "text": text}
    if user.acting_guardian_id:
        record["written_by_guardian_id"] = user.acting_guardian_id
    if upload is not None:
        record["file"] = {"name": m.filename, "mime": m.mime, "size": m.size, "sha256": m.sha256,
                          "path": m.file_path}
    header = {"kind": "physician", "conversation_id": c.id, "patient_id": patient.id,
              "patient_name": patient.full_name, "physician_id": physician.id,
              "physician_name": physician.full_name,
              "specialty": physician.physician.specialty if physician.physician else None}
    # Written before the commit: if the commit then fails, the record shows a message that was attempted.
    chatlog.append(chatlog.physician_path(c.patient_id, c.physician_id), record, header=header)
    return m


def open_file(db: Session, user: User, mid: int) -> Message:
    """A document sent in one of the user's conversations. A physician opening it is written to the ledger."""
    m = db.get(Message, mid)
    if m is None or not m.file_path:
        raise NotFound("Not Found")
    c = conversation_for(db, user, m.conversation_id)
    if user.id == c.physician_id:
        ledger.append(db, "CHAT_FILE_VIEWED", user.id, c.patient_id, conversation_id=c.id, message_id=m.id)
    return m
