"""Patient chatbot endpoint.

The server keeps the conversation: the app sends only the new message and a conversation id, and the history
given to the model is read back from the transcript (storage/chats/patient_<id>/assistant_<id>.jsonl). So the
legal record holds exactly what the patient wrote and what the patient was shown, and a client cannot put
words in the chatbot's mouth by sending a made-up history.
"""
import logging
import uuid

import httpx
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from .. import assistant, chatlog, ledger
from ..ai import llm
from ..config import settings
from ..db import get_db
from ..models import PATIENT, User
from ..ratelimit import Throttle
from ..security import require

router = APIRouter(tags=["assistant"])
log = logging.getLogger("meditrust.assistant")

RATE_LIMIT = 20             # messages
RATE_WINDOW = 10 * 60       # seconds
throttle = Throttle(RATE_LIMIT, RATE_WINDOW,
                    "You have sent many messages in a short time. Please wait a few minutes.")


class ChatIn(BaseModel):
    # Made by the app when a chat starts (32 hex characters); left out, the server starts a new conversation.
    conversation_id: str | None = Field(default=None, pattern=chatlog.CONVERSATION_ID.pattern)
    message: str = Field(min_length=1, max_length=2000)


def history_of(records: list[dict]) -> list[dict]:
    """Questions that got an answer, with that answer. A question that failed is not part of the history."""
    history, question = [], None
    for r in records:
        if r.get("type") != "message":
            continue
        if r["role"] == "user":
            question = r
        elif r["role"] == "assistant" and question is not None:
            history += [{"role": "user", "content": question["text"]}, {"role": "assistant", "content": r["text"]}]
            question = None
    return history


def adult_patient(user: User = Depends(require(PATIENT))) -> User:
    """The chatbot is for adult patients only. For safety, children and elders rely on the guardian who
    signed them up instead."""
    if user.is_child_or_elder:
        raise HTTPException(403, "The chatbot is not available for child and elder accounts. "
                                 "Please ask the guardian who signed you up for help.")
    return user


@router.get("/assistant/status")
def status(_: User = Depends(adult_patient)):
    return {"available": llm.available()}


@router.get("/assistant/conversations")
def list_conversations(user: User = Depends(adult_patient)):
    """The patient's saved chatbot conversations (kept until the patient deletes them)."""
    return chatlog.assistant_conversations(user.id)


@router.delete("/assistant/conversations/{conversation_id}")
def delete_conversation(conversation_id: str, user: User = Depends(adult_patient),
                        db: Session = Depends(get_db)):
    if not chatlog.delete_assistant(user.id, conversation_id):
        raise HTTPException(404, "Conversation not found")
    ledger.append(db, "CHATBOT_CONVERSATION_DELETED", user.id, user.id, conversation_id=conversation_id)
    db.commit()
    return {"deleted": 1}


@router.delete("/assistant/conversations")
def delete_all_conversations(user: User = Depends(adult_patient), db: Session = Depends(get_db)):
    ids = [c["id"] for c in chatlog.assistant_conversations(user.id)]
    deleted = sum(chatlog.delete_assistant(user.id, cid) for cid in ids)
    if deleted:
        ledger.append(db, "CHATBOT_CONVERSATION_DELETED", user.id, user.id, conversations=deleted)
        db.commit()
    return {"deleted": deleted}


@router.post("/assistant/chat")
def chat(body: ChatIn, user: User = Depends(adult_patient), db: Session = Depends(get_db)):
    if not llm.available():
        raise HTTPException(503, "The chatbot is not set up: it needs a language model (VLM_PROVIDER local, "
                                 "claude, gemini, chatgpt or grok).")
    throttle.check(user.id)
    conversation_id = body.conversation_id or uuid.uuid4().hex
    path = chatlog.assistant_path(user.id, conversation_id)
    history = history_of(chatlog.read(path))
    text = body.message.strip()
    if not text:
        raise HTTPException(422, "The message is empty")

    header = {"kind": "assistant", "conversation_id": conversation_id, "patient_id": user.id,
              "patient_name": user.full_name}
    chatlog.append(path, {"type": "message", "role": "user", "text": text}, header=header)
    try:
        result = assistant.respond(db, [*history, {"role": "user", "content": text}])
    except (httpx.HTTPError, KeyError, ValueError, llm.LlmUnavailable) as exc:
        log.warning("assistant model call failed: %s", exc.__class__.__name__)
        chatlog.append(path, {"type": "error", "detail": f"model call failed ({exc.__class__.__name__})"})
        raise HTTPException(502, "The chatbot could not answer right now. Please try again in a moment.") from exc

    model_output = result.pop("model_output")
    chatlog.append(path, {
        "type": "message", "role": "assistant", "text": result["reply"],
        "blocked": result["blocked"],
        # What the model wrote, when the safety check replaced it with the refusal.
        "withheld": model_output if result["blocked"] else None,
        "emergency": result["emergency"],
        "physician_ids": [p["id"] for p in result["physicians"]],
        "model": f"{settings.vlm_provider}:{settings.vlm_model}".rstrip(":"),
    })
    return {"conversation_id": conversation_id, **result}
