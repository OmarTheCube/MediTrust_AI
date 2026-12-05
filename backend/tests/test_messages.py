"""Patient-physician messages: who may write first, files, access, unread counts and the transcript."""
import io
import uuid

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import select

from app import chatlog
from app.db import SessionLocal
from app.main import app
from app.models import ACTIVE, BLOCKED, LedgerEntry, PhysicianProfile, User
from app.routers import messages as messages_router
from app.security import create_token, hash_password

client = TestClient(app)


def _user(role, specialty="Cardiology", approved=True):
    n = uuid.uuid4().hex[:8]
    with SessionLocal() as db:
        u = User(email=f"msg-{n}@meditrust-test.com", phone=f"+2018{int(n, 16) % 10**8:08d}",
                 password_hash=hash_password("Passw0rd!"), full_name=f"Msg {role} {n}", role=role, status=ACTIVE)
        db.add(u)
        db.flush()
        if role == "physician":
            db.add(PhysicianProfile(user_id=u.id, specialty=specialty,
                                    cert_status="approved" if approved else "pending"))
        db.commit()
        db.refresh(u)
        return u, create_token(u)


def H(tok):
    return {"Authorization": f"Bearer {tok}"}


def png() -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (40, 30), "white").save(out, format="PNG")
    return out.getvalue()


@pytest.fixture(autouse=True)
def _no_throttle():
    messages_router.throttle.clear()


def open_conv(tok, physician_id):
    return client.post("/messages/conversations", headers=H(tok), json={"physician_id": physician_id})


def say(tok, cid, text):
    return client.post(f"/messages/conversations/{cid}/messages", headers=H(tok), json={"text": text})


def send_file(tok, cid, text=""):
    return client.post(f"/messages/conversations/{cid}/files", headers=H(tok), data={"text": text},
                       files={"file": ("cbc.png", png(), "image/png")})


@pytest.fixture
def pair():
    patient, p_tok = _user("patient")
    doctor, d_tok = _user("physician")
    return patient, p_tok, doctor, d_tok


def test_patient_can_write_without_an_appointment_and_physician_can_answer(pair):
    patient, p_tok, doctor, d_tok = pair
    c = open_conv(p_tok, doctor.id).json()
    assert c["can_send"] and c["can_attach"]
    assert say(p_tok, c["id"], "Hello doctor").status_code == 200

    listed = client.get("/messages/conversations", headers=H(d_tok)).json()
    mine = [x for x in listed if x["id"] == c["id"]][0]
    assert mine["patient"]["id"] == patient.id and mine["unread"] == 1 and mine["can_send"]
    assert mine["can_attach"] is False

    r = say(d_tok, c["id"], "Hello, how can I help?")
    assert r.status_code == 200 and r.json()["sender"] == "physician"
    thread = client.get(f"/messages/conversations/{c['id']}", headers=H(p_tok)).json()
    assert [m["text"] for m in thread["messages"]] == ["Hello doctor", "Hello, how can I help?"]
    assert [m["mine"] for m in thread["messages"]] == [True, False]


def test_physician_cannot_write_first(pair):
    _, p_tok, doctor, d_tok = pair
    c = open_conv(p_tok, doctor.id).json()        # opened, but the patient has not written yet
    assert client.get("/messages/conversations", headers=H(d_tok)).json() == []
    assert client.get(f"/messages/conversations/{c['id']}", headers=H(d_tok)).status_code == 404
    assert say(d_tok, c["id"], "Hi, I saw your profile").status_code == 403


def test_physician_cannot_open_a_conversation(pair):
    patient, _, _, d_tok = pair
    other, _ = _user("physician")
    assert open_conv(d_tok, other.id).status_code == 403


def test_physician_cannot_send_files(pair):
    _, p_tok, doctor, d_tok = pair
    cid = open_conv(p_tok, doctor.id).json()["id"]
    say(p_tok, cid, "Hello")
    assert send_file(d_tok, cid).status_code == 403


def test_patient_can_send_a_document_that_only_this_physician_can_view(pair):
    patient, p_tok, doctor, d_tok = pair
    cid = open_conv(p_tok, doctor.id).json()["id"]
    r = send_file(p_tok, cid, "My blood test")
    assert r.status_code == 200
    m = r.json()
    assert m["file"]["name"] == "cbc.png" and m["text"] == "My blood test"

    view = client.get(f"/messages/files/{m['id']}", headers=H(d_tok))
    assert view.status_code == 200 and view.headers["content-type"] == "image/png"
    _, stranger_tok = _user("physician")
    assert client.get(f"/messages/files/{m['id']}", headers=H(stranger_tok)).status_code == 404
    _, other_patient_tok = _user("patient")
    assert client.get(f"/messages/files/{m['id']}", headers=H(other_patient_tok)).status_code == 404

    with SessionLocal() as db:
        events = set(db.scalars(select(LedgerEntry.event_type).where(LedgerEntry.subject_id == patient.id)))
    assert {"CONVERSATION_STARTED", "CHAT_FILE_SHARED", "CHAT_FILE_VIEWED"} <= events
    stored = list(chatlog.patient_dir(patient.id).joinpath("files").iterdir())
    assert len(stored) == 1 and stored[0].suffix == ".png"


def test_a_non_document_is_refused(pair):
    _, p_tok, doctor, _ = pair
    cid = open_conv(p_tok, doctor.id).json()["id"]
    r = client.post(f"/messages/conversations/{cid}/files", headers=H(p_tok),
                    files={"file": ("run.exe", b"MZ\x90\x00", "application/octet-stream")})
    assert r.status_code == 415


def test_outsiders_cannot_read_or_write(pair):
    _, p_tok, doctor, _ = pair
    cid = open_conv(p_tok, doctor.id).json()["id"]
    say(p_tok, cid, "private")
    _, other_tok = _user("patient")
    _, other_doc_tok = _user("physician")
    for tok in (other_tok, other_doc_tok):
        assert client.get(f"/messages/conversations/{cid}", headers=H(tok)).status_code == 404
        assert say(tok, cid, "hi").status_code == 404


def test_unapproved_physician_cannot_be_messaged():
    _, p_tok = _user("patient")
    pending, _ = _user("physician", approved=False)
    assert open_conv(p_tok, pending.id).status_code == 409


def test_a_blocked_physician_cannot_receive_new_messages(pair):
    _, p_tok, doctor, _ = pair
    cid = open_conv(p_tok, doctor.id).json()["id"]
    say(p_tok, cid, "Hello")
    with SessionLocal() as db:
        db.get(User, doctor.id).status = BLOCKED
        db.commit()
    assert say(p_tok, cid, "Are you there?").status_code == 409
    assert client.get(f"/messages/conversations/{cid}", headers=H(p_tok)).json()["conversation"]["can_send"] is False


def test_opening_twice_gives_the_same_conversation(pair):
    _, p_tok, doctor, _ = pair
    assert open_conv(p_tok, doctor.id).json()["id"] == open_conv(p_tok, doctor.id).json()["id"]


def test_unread_counts_and_polling(pair):
    _, p_tok, doctor, d_tok = pair
    cid = open_conv(p_tok, doctor.id).json()["id"]
    first = say(p_tok, cid, "one").json()["id"]
    say(p_tok, cid, "two")
    assert client.get("/messages/conversations", headers=H(d_tok)).json()[0]["unread"] == 2
    newer = client.get(f"/messages/conversations/{cid}", params={"after": first}, headers=H(d_tok)).json()
    assert [m["text"] for m in newer["messages"]] == ["two"]
    assert client.get("/messages/conversations", headers=H(d_tok)).json()[0]["unread"] == 0
    say(d_tok, cid, "three")
    listed = client.get("/messages/conversations", headers=H(p_tok)).json()
    assert listed[0]["unread"] == 1 and listed[0]["last_message"]["text"] == "three"


def test_every_message_is_in_the_transcript(pair):
    patient, p_tok, doctor, d_tok = pair
    cid = open_conv(p_tok, doctor.id).json()["id"]
    say(p_tok, cid, "Hello")
    send_file(p_tok, cid, "scan")
    say(d_tok, cid, "Received")
    path = chatlog.physician_path(patient.id, doctor.id)
    header, *records = chatlog.read(path)
    assert header["patient_id"] == patient.id and header["physician_id"] == doctor.id
    assert [(r["sender"], r["text"]) for r in records] == [("patient", "Hello"), ("patient", "scan"),
                                                           ("physician", "Received")]
    assert records[1]["file"]["name"] == "cbc.png" and len(records[1]["file"]["sha256"]) == 64
    assert chatlog.verify(path) is None


def test_message_limits(pair):
    _, p_tok, doctor, _ = pair
    cid = open_conv(p_tok, doctor.id).json()["id"]
    assert say(p_tok, cid, "   ").status_code == 422
    assert say(p_tok, cid, "x" * (messages_router.MAX_TEXT + 1)).status_code == 422
    for _ in range(messages_router.throttle.limit):
        assert say(p_tok, cid, "hi").status_code == 200
    assert say(p_tok, cid, "hi").status_code == 429

def test_conversations_are_permanent_for_both_sides(pair):
    patient, p_tok, doctor, d_tok = pair
    cid = open_conv(p_tok, doctor.id).json()["id"]
    say(p_tok, cid, "Hello")
    mid = send_file(p_tok, cid, "scan").json()["id"]
    say(d_tok, cid, "Received")
    for tok in (p_tok, d_tok):
        assert client.delete(f"/messages/conversations/{cid}", headers=H(tok)).status_code == 405
        assert client.delete(f"/messages/files/{mid}", headers=H(tok)).status_code == 405
    # No endpoint under /messages deletes anything. Read from the published API description, which does not
    # depend on how a FastAPI version stores its routes internally.
    paths = app.openapi()["paths"]
    assert not [p for p, methods in paths.items() if p.startswith("/messages") and "delete" in methods]
    thread = client.get(f"/messages/conversations/{cid}", headers=H(p_tok)).json()
    assert [m["text"] for m in thread["messages"]] == ["Hello", "scan", "Received"]
    assert chatlog.physician_path(patient.id, doctor.id).exists()
    assert len(list(chatlog.patient_dir(patient.id).joinpath("files").iterdir())) == 1
