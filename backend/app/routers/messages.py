"""Messages between patients and physicians.

- A patient can write to any approved physician, with or without an appointment, and can send documents.
- A physician can only answer: they cannot open a conversation, they can write only after the patient has,
  and they cannot send files.
- Messages are stored in the database for the app, and every message is also appended to the transcript in
  storage/chats/patient_<id>/physician_<id>.jsonl for the legal record (see chatlog.py). These conversations
  are permanent: neither the patient nor the physician can delete them, and there is no endpoint that does.
- A document sent here is shared with that physician only. It does not enter the health record and does
  not give access to the rest of the patient's data (that still needs consent).
- When one of the two reports the other, administrators can read the whole conversation, documents included,
  to judge the report (routers/reports.py). Each reading is written to the ledger.

The rules live in messaging.py; these endpoints call them, commit and answer. Rate limiting stays here.
"""
from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .. import messaging
from ..access import approved_physician
from ..db import get_db
from ..models import PATIENT, PHYSICIAN, Conversation, Message, User
from ..ratelimit import Throttle
from ..security import ensure_can_act, require
from ..serializers import iso
from ..storage import Upload, preview_png, read_upload

router = APIRouter(prefix="/messages", tags=["messages"])

MAX_TEXT = 4000
PAGE = 500
throttle = Throttle(30, 60, "You are sending messages too quickly. Please wait a moment.")


class OpenIn(BaseModel):
    physician_id: int


class TextIn(BaseModel):
    text: str = Field(min_length=1, max_length=MAX_TEXT)


# ------------------------------------------------------------------ answers
def message_out(m: Message, c: Conversation, viewer: User) -> dict:
    return {
        "id": m.id, "conversation_id": c.id, "mine": m.sender_id == viewer.id,
        "sender": "patient" if m.sender_id == c.patient_id else "physician",
        "text": m.body,
        "by_guardian": m.on_behalf_by is not None,
        "file": {"name": m.filename, "mime": m.mime, "size": m.size} if m.file_path else None,
        "created_at": iso(m.created_at),
    }


def conversation_out(db: Session, c: Conversation, viewer: User, last: Message | None = None,
                     unread: int = 0, people: dict[int, User] | None = None) -> dict:
    people = people or {}
    patient = people.get(c.patient_id) or db.get(User, c.patient_id)
    physician = people.get(c.physician_id) or db.get(User, c.physician_id)
    return {
        "id": c.id,
        "patient": {"id": patient.id, "full_name": patient.full_name, "account_type": patient.account_type or "adult"},
        "physician": {"id": physician.id, "full_name": physician.full_name,
                      "specialty": physician.physician.specialty if physician.physician else None,
                      "available": approved_physician(physician)},
        "last_message": message_out(last, c, viewer) if last else None,
        "last_message_at": iso(c.last_message_at),
        "unread": unread,
        "can_send": messaging.can_send(db, c, viewer, patient, physician),
        "can_attach": viewer.role == PATIENT and not viewer.needs_guardian_to_act,
    }


def _send(db: Session, c: Conversation, user: User, text: str, upload: Upload | None = None) -> dict:
    ensure_can_act(user)
    messaging.check_can_post(db, c, user)
    throttle.check(user.id)
    m = messaging.post(db, c, user, text, upload)
    db.commit()
    db.refresh(m)
    return message_out(m, c, user)


# ------------------------------------------------------------------ endpoints
@router.get("/conversations")
def list_conversations(user: User = Depends(require(PATIENT, PHYSICIAN)), db: Session = Depends(get_db)):
    mine = Conversation.patient_id if user.role == PATIENT else Conversation.physician_id
    convs = list(db.scalars(select(Conversation).where(mine == user.id, Conversation.last_message_at.is_not(None))
                            .order_by(Conversation.last_message_at.desc())))
    if not convs:
        return []
    ids = [c.id for c in convs]
    last_ids = select(func.max(Message.id)).where(Message.conversation_id.in_(ids)).group_by(Message.conversation_id)
    last = {m.conversation_id: m for m in db.scalars(select(Message).where(Message.id.in_(last_ids)))}
    read_id = Conversation.patient_read_id if user.role == PATIENT else Conversation.physician_read_id
    unread = dict(db.execute(
        select(Message.conversation_id, func.count()).join(Conversation, Conversation.id == Message.conversation_id)
        .where(Message.conversation_id.in_(ids), Message.sender_id != user.id, Message.id > read_id)
        .group_by(Message.conversation_id)).all())
    others = {c.patient_id for c in convs} | {c.physician_id for c in convs}
    people = {u.id: u for u in db.scalars(select(User).where(User.id.in_(others)))}
    return [conversation_out(db, c, user, last.get(c.id), unread.get(c.id, 0), people) for c in convs]


@router.post("/conversations")
def open_conversation(body: OpenIn, user: User = Depends(require(PATIENT)), db: Session = Depends(get_db)):
    """The patient's conversation with one physician, created if needed."""
    ensure_can_act(user)
    c = messaging.open_conversation(db, user, body.physician_id)
    db.commit()
    return conversation_out(db, c, user)


@router.get("/conversations/{cid}")
def read_conversation(cid: int, after: int = 0, user: User = Depends(require(PATIENT, PHYSICIAN)),
                      db: Session = Depends(get_db)):
    """Messages newer than [after] (all of them when 0), oldest first. Marks them as read."""
    c = messaging.conversation_to_read(db, user, cid)
    msgs = list(db.scalars(select(Message).where(Message.conversation_id == c.id, Message.id > after)
                           .order_by(Message.id.desc()).limit(PAGE)))[::-1]
    if msgs:
        messaging.mark_read(c, user, msgs[-1].id)
        db.commit()
    return {"conversation": conversation_out(db, c, user), "messages": [message_out(m, c, user) for m in msgs]}


@router.post("/conversations/{cid}/messages")
def send_text(cid: int, body: TextIn, user: User = Depends(require(PATIENT, PHYSICIAN)),
              db: Session = Depends(get_db)):
    c = messaging.conversation_for(db, user, cid)
    text = body.text.strip()
    if not text:
        raise HTTPException(422, "The message is empty")
    return _send(db, c, user, text)


@router.post("/conversations/{cid}/files")
async def send_file(cid: int, file: UploadFile = File(...), text: str = Form("", max_length=MAX_TEXT),
                    user: User = Depends(require(PATIENT, PHYSICIAN)), db: Session = Depends(get_db)):
    c = messaging.conversation_for(db, user, cid)
    messaging.check_can_attach(user)
    upload = await read_upload(file)
    return _send(db, c, user, text.strip(), upload)


@router.get("/files/{mid}")
def message_file(mid: int, user: User = Depends(require(PATIENT, PHYSICIAN)), db: Session = Depends(get_db)):
    """PNG preview of a document sent in a conversation, for its two participants only."""
    m = messaging.open_file(db, user, mid)
    db.commit()
    return Response(preview_png(m.file_path, m.mime or "image"), media_type="image/png",
                    headers={"Cache-Control": "private, max-age=300"})
