"""Patient chatbot: scope guards, emergency notice, physician cards, access and limits. The model is stubbed."""
import uuid

import pytest
from fastapi.testclient import TestClient

from app import assistant, chatlog
from app.ai import llm
from app.db import SessionLocal
from app.main import app
from app.models import ACTIVE, Hospital, PhysicianProfile, Room, Slot, User
from app.routers import assistant as assistant_router
from app.security import create_token, hash_password

client = TestClient(app)


def _user(role, specialty=None, name=None):
    n = uuid.uuid4().hex[:8]
    with SessionLocal() as db:
        u = User(email=f"chat-{n}@meditrust-test.com", phone=f"+2017{int(n, 16) % 10**8:08d}",
                 password_hash=hash_password("Passw0rd!"), full_name=name or f"Chat {role} {n}", role=role,
                 status=ACTIVE)
        db.add(u)
        db.flush()
        if role == "physician":
            db.add(PhysicianProfile(user_id=u.id, specialty=specialty, cert_status="approved"))
        db.commit()
        db.refresh(u)
        return u, create_token(u)


def H(tok):
    return {"Authorization": f"Bearer {tok}"}


@pytest.fixture
def model(monkeypatch):
    """Stub the language model; tests set .reply and read .calls."""
    class Fake:
        reply = "OK"
        calls: list = []

        def __call__(self, system, messages, max_tokens=700):
            self.calls.append((system, messages))
            return self.reply
    fake = Fake()
    fake.calls = []
    monkeypatch.setattr(llm, "available", lambda: True)
    monkeypatch.setattr(llm, "chat", fake)
    assistant_router.throttle.clear()
    return fake


def ask(tok, text, conversation_id=None):
    body = {"message": text}
    if conversation_id:
        body["conversation_id"] = conversation_id
    return client.post("/assistant/chat", headers=H(tok), json=body)


# ------------------------------------------------------------------ guards (no model)
@pytest.mark.parametrize("reply", [
    "You could take ibuprofen 400 mg for that.",
    "Try paracetamol twice a day.",
    "Take two tablets after meals.",
    "An antibiotic would usually clear this up.",
    "Some herbal tea or a home remedy may help.",
    "This sounds like a migraine.",
    "You may have an iron deficiency.",
    "Your symptoms suggest diabetes.",
    "Your hemoglobin is a bit low.",
    "Your results look normal.",
])
def test_unsafe_replies_are_caught(reply):
    assert assistant.unsafe_reason(reply) is not None


@pytest.mark.parametrize("reply", [
    assistant.REFUSAL,
    "Cardiology usually sees heart-related concerns. The physician will assess it.",
    "If you have diabetes questions, an Endocrinology physician can help; the physician will assess it.",
    "Open Find a doctor, choose a time and press Book.",
    "Dr. Mona Hassan (Hematology, Cairo) has a free time on 2026-12-05 09:00.",
    "Upload a photo or PDF of your laboratory result in the Documents tab.",
])
def test_safe_replies_pass(reply):
    assert assistant.unsafe_reason(reply) is None


@pytest.mark.parametrize("text", ["I have chest pain right now", "I can't breathe", "I want to kill myself",
                                  "عندي ألم في الصدر"])
def test_emergency_wording_is_recognised(text):
    assert assistant.is_emergency(text)


def test_ordinary_question_is_not_an_emergency():
    assert not assistant.is_emergency("Which cardiologist has the best rating?")


# ------------------------------------------------------------------ endpoint
def test_unsafe_model_reply_is_replaced_with_the_refusal(model):
    _, tok = _user("patient")
    model.reply = "You probably have the flu. Take paracetamol 500 mg."
    r = ask(tok, "What do I have?").json()
    assert r["reply"] == assistant.REFUSAL and r["blocked"] == "medicine" and r["physicians"] == []


def test_emergency_notice_is_added_whatever_the_model_says(model):
    _, tok = _user("patient")
    model.reply = "Please seek care."
    r = ask(tok, "I have chest pain and I can't breathe").json()
    assert r["emergency"] is True and r["reply"].startswith(assistant.EMERGENCY_NOTICE)


def test_named_physician_comes_back_as_a_card(model):
    phys, _ = _user("physician", specialty="Nephrology", name=f"Dr. Kidney {uuid.uuid4().hex[:5]}")
    with SessionLocal() as db:
        h = Hospital(name="Chat Hospital", city="Aswan")
        h.rooms = [Room(name="C1")]
        db.add(h)
        db.flush()
        from datetime import datetime, timedelta
        start = datetime.now().replace(microsecond=0) + timedelta(days=2)
        db.add(Slot(physician_id=phys.id, room_id=h.rooms[0].id, start=start, end=start + timedelta(minutes=30)))
        db.commit()
    _, tok = _user("patient")
    model.reply = f"{phys.full_name} sees kidney-related concerns in Aswan."
    r = ask(tok, "Who can I see in Aswan for kidney concerns?").json()
    assert [p["id"] for p in r["physicians"]] == [phys.id] and r["physicians_basis"] == "mentioned"
    system = model.calls[0][0]
    assert phys.full_name in system and "Aswan" in system   # the directory reached the model


def test_specialty_mention_brings_physicians_of_that_specialty(model):
    phys, _ = _user("physician", specialty="Dermatology")
    _, tok = _user("patient")
    model.reply = "يتعامل تخصص الأمراض الجلدية (Dermatology) مع مشاكل الجلد."
    r = ask(tok, "مين الدكتور المناسب للجلد؟").json()
    assert phys.id in [p["id"] for p in r["physicians"]] and r["physicians_basis"] == "specialty:Dermatology"


def test_patient_record_is_never_sent_to_the_model(model):
    patient, tok = _user("patient")
    ask(tok, "How do I upload a document?")
    system, messages = model.calls[0]
    assert patient.full_name not in system and patient.email not in system
    assert messages == [{"role": "user", "content": "How do I upload a document?"}]


def test_only_patients_can_use_the_chatbot(model):
    _, doc_tok = _user("physician", specialty="Cardiology")
    assert ask(doc_tok, "hello").status_code == 403


def test_unconfigured_model_gives_a_clear_503(monkeypatch):
    monkeypatch.setattr(llm, "available", lambda: False)
    _, tok = _user("patient")
    r = ask(tok, "hello")
    assert r.status_code == 503 and "language model" in r.json()["detail"]
    assert client.get("/assistant/status", headers=H(tok)).json() == {"available": False}


def test_model_failure_gives_a_502(monkeypatch):
    import httpx
    monkeypatch.setattr(llm, "available", lambda: True)

    def boom(*_a, **_k):
        raise httpx.ConnectError("down")
    monkeypatch.setattr(llm, "chat", boom)
    _, tok = _user("patient")
    assert ask(tok, "hello").status_code == 502


def _transcript(patient_id, conversation_id):
    return chatlog.assistant_path(patient_id, conversation_id)


def test_history_comes_from_the_server_transcript(model):
    _, tok = _user("patient")
    model.reply = "Open Find a doctor."
    first = ask(tok, "How do I book?").json()
    cid = first["conversation_id"]
    assert len(cid) == 32
    model.reply = "Then press Book."
    assert ask(tok, "And then?", cid).json()["conversation_id"] == cid
    assert model.calls[1][1] == [{"role": "user", "content": "How do I book?"},
                                 {"role": "assistant", "content": "Open Find a doctor."},
                                 {"role": "user", "content": "And then?"}]


def test_a_conversation_id_cannot_reach_outside_the_patients_folder(model):
    _, tok = _user("patient")
    r = client.post("/assistant/chat", headers=H(tok), json={"message": "hi", "conversation_id": "../../x"})
    assert r.status_code == 422


def test_conversations_of_two_patients_are_kept_apart(model):
    _, tok_a = _user("patient")
    _, tok_b = _user("patient")
    model.reply = "A's answer"
    cid = ask(tok_a, "secret question of A").json()["conversation_id"]
    model.reply = "B's answer"
    ask(tok_b, "question of B", cid)   # B reuses A's id: a new conversation in B's own folder
    assert model.calls[1][1] == [{"role": "user", "content": "question of B"}]


def test_transcript_is_saved_with_the_patient_id(model):
    patient, tok = _user("patient")
    model.reply = "You probably have the flu. Take paracetamol 500 mg."
    cid = ask(tok, "What do I have?").json()["conversation_id"]
    path = _transcript(patient.id, cid)
    assert path.parent.name == f"patient_{patient.id}" and path.parent.parent.name == "chats"
    header, question, answer = chatlog.read(path)
    assert header["type"] == "conversation" and header["patient_id"] == patient.id
    assert question["role"] == "user" and question["text"] == "What do I have?"
    assert answer["text"] == assistant.REFUSAL and answer["blocked"] == "medicine"
    assert "paracetamol" in answer["withheld"]       # what the model wrote is kept, not shown
    assert chatlog.verify(path) is None


def test_an_edited_transcript_is_detected(model):
    patient, tok = _user("patient")
    cid = ask(tok, "hello").json()["conversation_id"]
    path = _transcript(patient.id, cid)
    path.write_text(path.read_text(encoding="utf-8").replace("hello", "goodbye"), encoding="utf-8")
    assert "changed" in chatlog.verify(path)
    count, problems = chatlog.verify_all()
    assert count >= 1 and any(path.name in p for p in problems)


def test_a_failed_answer_is_recorded_and_left_out_of_the_history(model, monkeypatch):
    import httpx
    patient, tok = _user("patient")

    def boom(*_a, **_k):
        raise httpx.ConnectError("down")
    monkeypatch.setattr(llm, "chat", boom)
    cid = uuid.uuid4().hex
    assert ask(tok, "hello", cid).status_code == 502
    monkeypatch.setattr(llm, "chat", model)
    assert ask(tok, "hello", cid).status_code == 200
    assert model.calls[0][1] == [{"role": "user", "content": "hello"}]
    kinds = [(r["type"], r.get("role")) for r in chatlog.read(_transcript(patient.id, cid))]
    assert kinds == [("conversation", None), ("message", "user"), ("error", None), ("message", "user"),
                     ("message", "assistant")]


def test_only_recent_history_is_sent(model):
    patient, tok = _user("patient")
    cid = uuid.uuid4().hex
    path = _transcript(patient.id, cid)
    for i in range(15):
        chatlog.append(path, {"type": "message", "role": "user", "text": f"q{i}"})
        chatlog.append(path, {"type": "message", "role": "assistant", "text": f"a{i}"})
    ask(tok, "last", cid)
    assert len(model.calls[0][1]) == assistant.MAX_HISTORY and model.calls[0][1][-1]["content"] == "last"


def test_rate_limit(model):
    _, tok = _user("patient")
    for _ in range(assistant_router.RATE_LIMIT):
        assert ask(tok, "hi").status_code == 200
    assert ask(tok, "hi").status_code == 429


def test_markdown_is_flattened(model):
    _, tok = _user("patient")
    model.reply = "## Steps\n- Open **Find a doctor**\n* Press Book"
    assert ask(tok, "how").json()["reply"] == "Steps\n• Open Find a doctor\n• Press Book"


def test_lm_studio_native_url_is_mapped_to_the_compatible_api():
    from app.ai.model_api import local_url
    assert local_url("http://127.0.0.1:1234/api/v1/chat") == "http://127.0.0.1:1234/v1/chat/completions"
    assert local_url("http://127.0.0.1:1234/v1/chat/completions") == "http://127.0.0.1:1234/v1/chat/completions"


def test_patient_lists_and_deletes_chatbot_conversations(model):
    patient, tok = _user("patient")
    first = ask(tok, "How do I book?").json()["conversation_id"]
    second = ask(tok, "How do I upload?").json()["conversation_id"]
    listed = client.get("/assistant/conversations", headers=H(tok)).json()
    assert {c["id"] for c in listed} == {first, second}
    assert {c["title"] for c in listed} == {"How do I book?", "How do I upload?"}
    assert all(c["messages"] == 2 for c in listed)

    assert client.delete(f"/assistant/conversations/{first}", headers=H(tok)).json() == {"deleted": 1}
    assert not _transcript(patient.id, first).exists()
    assert client.delete(f"/assistant/conversations/{first}", headers=H(tok)).status_code == 404
    assert client.delete("/assistant/conversations/..%2F..%2Fx", headers=H(tok)).status_code == 404
    assert client.delete("/assistant/conversations", headers=H(tok)).json() == {"deleted": 1}
    assert client.get("/assistant/conversations", headers=H(tok)).json() == []


def test_a_patient_cannot_delete_another_patients_chatbot_conversation(model):
    owner, tok_owner = _user("patient")
    _, tok_other = _user("patient")
    cid = ask(tok_owner, "hello").json()["conversation_id"]
    assert client.delete(f"/assistant/conversations/{cid}", headers=H(tok_other)).status_code == 404
    assert _transcript(owner.id, cid).exists()


@pytest.mark.parametrize("kind", ["child", "elder"])
def test_children_and_elders_cannot_use_the_chatbot(model, kind):
    user, tok = _user("patient")
    with SessionLocal() as db:
        db.get(User, user.id).account_type = kind
        db.get(User, user.id).guardian_email = f"guardian-{uuid.uuid4().hex[:6]}@meditrust-test.com"
        db.commit()
    r = ask(tok, "hello")
    assert r.status_code == 403 and "guardian" in r.json()["detail"]
    assert model.calls == []                                    # never reached the model
    assert not chatlog.patient_dir(user.id).exists()            # nothing was recorded
    for method, path in [("get", "/assistant/status"), ("get", "/assistant/conversations"),
                         ("delete", "/assistant/conversations")]:
        assert getattr(client, method)(path, headers=H(tok)).status_code == 403
