"""Children and elders: registration with a guardian's email, the guardian's code, the child's national ID,
what a child may not do alone, and the guardian acting for either from their own account."""
import random
import uuid
from datetime import date, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app import chatlog, mailer
from app.config import settings
from app.db import SessionLocal
from app.main import app
from app.models import (ACTIVE, BLOCKED, PENDING_CONTACT, PENDING_ID, Appointment, Hospital, LedgerEntry, Message,
                        PhysicianProfile, Room, Slot, User, VerificationCode)
from app.security import create_token, hash_password

client = TestClient(app)


def H(tok):
    return {"Authorization": f"Bearer {tok}"}


def _email(tag):
    return f"{tag}-{uuid.uuid4().hex[:8]}@meditrust-test.com"


def national_id(born: date) -> str:
    """A structurally valid Egyptian national ID for a birth date (random sequence, Cairo)."""
    century = "2" if born.year < 2000 else "3"
    return f"{century}{born:%y%m%d}01{random.randint(1000, 9999)}{random.randint(1, 9)}"


CHILD_BIRTH = date(date.today().year - 9, 3, 14)
ADULT_BIRTH = date(1990, 1, 2)


def register(kind="child", **over):
    body = {"account_type": kind, "full_name": f"Young {kind}", "email": _email(kind),
            "password": "Passw0rd!", "guardian_email": _email("parent"), **over}
    r = client.post("/auth/register", json=body)
    return r, body


def activated(kind):
    """A registered and fully activated child or elder: (user id, token, guardian email)."""
    r, body = register(kind)
    tok, code = r.json()["token"], r.json()["dev_code"]
    client.post("/auth/verify-code", headers=H(tok), json={"code": code})
    if kind == "child":
        client.post("/identity/child-national-id", headers=H(tok), json={"national_id": national_id(CHILD_BIRTH)})
    return r.json()["user"]["id"], tok, body["guardian_email"]


def adult_patient(email=None, verified=True):
    """An active adult patient. A real one has confirmed the code sent to their email ([verified])."""
    with SessionLocal() as db:
        u = User(email=email or _email("adult"), phone=f"+2012{uuid.uuid4().int % 10**8:08d}", full_name="Guardian One",
                 password_hash=hash_password("Passw0rd!"), role="patient", status=ACTIVE,
                 email_verified_at=datetime.now() if verified else None)
        db.add(u)
        db.commit()
        db.refresh(u)
        return u, create_token(u)


def physician_with_slot():
    with SessionLocal() as db:
        doc = User(email=_email("doc"), phone=f"+2011{uuid.uuid4().int % 10**8:08d}", full_name="Dr. Family",
                   password_hash=hash_password("Passw0rd!"), role="physician", status=ACTIVE)
        db.add(doc)
        db.flush()
        db.add(PhysicianProfile(user_id=doc.id, specialty="Pediatrics", cert_status="approved"))
        h = Hospital(name="Family Hospital", city="Cairo")
        h.rooms = [Room(name="F1")]
        db.add(h)
        db.flush()
        start = datetime.now().replace(microsecond=0, second=0) + timedelta(days=3)
        slot = Slot(physician_id=doc.id, room_id=h.rooms[0].id, start=start, end=start + timedelta(minutes=30))
        db.add(slot)
        db.commit()
        return doc.id, create_token(doc), slot.id


def session_for(guardian_tok, dependent_id):
    return client.post(f"/guardian/dependents/{dependent_id}/session", headers=H(guardian_tok))


@pytest.fixture(params=["child", "elder"])
def kind(request):
    return request.param


# ------------------------------------------------------------------ registration
def test_registers_with_guardian_email_and_no_phone(kind):
    r, body = register(kind)
    assert r.status_code == 200, r.text
    out = r.json()
    user = out["user"]
    assert user["account_type"] == kind and user["guardian_email"] == body["guardian_email"]
    assert user["phone"] is None and user["status"] == PENDING_CONTACT
    assert body["guardian_email"] in out["message"]
    assert ("guardian" if kind == "child" else "caregiver") in out["message"]


def test_elder_is_active_after_the_guardian_code():
    r, _ = register("elder")
    v = client.post("/auth/verify-code", headers=H(r.json()["token"]), json={"code": r.json()["dev_code"]})
    assert v.json()["user"]["status"] == ACTIVE
    nid = client.post("/identity/child-national-id", headers=H(r.json()["token"]),
                      json={"national_id": national_id(CHILD_BIRTH)})
    assert nid.status_code == 400                                 # elders are not asked for one


def test_child_is_asked_for_their_national_id_after_the_code():
    r, _ = register("child")
    tok = r.json()["token"]
    v = client.post("/auth/verify-code", headers=H(tok), json={"code": r.json()["dev_code"]})
    assert v.json()["user"]["status"] == PENDING_ID
    assert client.get("/appointments", headers=H(tok)).status_code == 403    # not active yet

    nid = national_id(CHILD_BIRTH)
    done = client.post("/identity/child-national-id", headers=H(tok), json={"national_id": nid})
    assert done.status_code == 200, done.text
    user = done.json()["user"]
    assert user["status"] == ACTIVE and user["national_id"] == nid and user["birth_date"] == CHILD_BIRTH.isoformat()
    assert client.post("/identity/child-national-id", headers=H(tok), json={"national_id": nid}).status_code == 400


def test_child_national_id_must_be_valid_unused_and_under_18():
    r, _ = register("child")
    tok = r.json()["token"]
    client.post("/auth/verify-code", headers=H(tok), json={"code": r.json()["dev_code"]})

    def send(nid):
        return client.post("/identity/child-national-id", headers=H(tok), json={"national_id": nid})

    assert send("12345678901234").status_code == 422
    adult = send(national_id(ADULT_BIRTH))
    assert adult.status_code == 422 and "18 or older" in adult.json()["detail"]
    other_id, _, _ = activated("child")
    with SessionLocal() as db:
        taken = db.get(User, other_id).national_id
    assert send(taken).status_code == 409


def test_wrong_guardian_code_is_refused(kind):
    r, _ = register(kind)
    tok = r.json()["token"]
    for _ in range(4):
        assert client.post("/auth/verify-code", headers=H(tok), json={"code": "000000"}).status_code == 400
    assert client.get("/auth/me", headers=H(tok)).json()["status"] == PENDING_CONTACT


def test_resend_goes_to_the_guardian(kind):
    r, body = register(kind)
    with SessionLocal() as db:   # skip the resend cooldown
        for vc in db.scalars(select(VerificationCode).where(VerificationCode.user_id == r.json()["user"]["id"])):
            vc.created_at = vc.created_at.replace(year=2000)
        db.commit()
    again = client.post("/auth/resend-code", headers=H(r.json()["token"]))
    assert again.status_code == 200 and body["guardian_email"] in again.json()["message"]


def test_needs_a_guardian_email_different_from_their_own(kind):
    if kind == "child":                                   # an elder may sign up alone (see below)
        assert register(kind, guardian_email=None)[0].status_code == 422
    same = _email("same")
    assert register(kind, email=same, guardian_email=same)[0].status_code == 422


def test_cannot_register_as_a_physician(kind):
    assert register(kind, role="physician", specialty="Cardiology")[0].status_code == 422


def test_adult_registration_is_unchanged():
    body = {"full_name": "Grown Up", "email": _email("adult"), "phone": f"+2010{uuid.uuid4().int % 10**8:08d}",
            "password": "Passw0rd!", "role": "patient"}
    r = client.post("/auth/register", json=body)
    assert r.status_code == 200 and r.json()["user"]["account_type"] == "adult"
    v = client.post("/auth/verify-code", headers=H(r.json()["token"]), json={"code": r.json()["dev_code"]})
    assert v.json()["user"]["status"] == PENDING_ID          # still goes on to the national ID card
    body = {**body, "email": _email("adult"), "phone": None}
    assert client.post("/auth/register", json=body).status_code == 422


# ------------------------------------------------------------------ what a child may not do alone
def test_child_alone_can_look_but_not_act():
    child_id, tok, _ = activated("child")
    doc_id, _, slot_id = physician_with_slot()
    for path in ("/appointments", "/documents", "/messages/conversations", "/patients/me/profile", "/consents"):
        assert client.get(path, headers=H(tok)).status_code == 200, path
    refused = [
        client.post("/appointments", headers=H(tok), json={"slot_id": slot_id}),
        client.post("/messages/conversations", headers=H(tok), json={"physician_id": doc_id}),
        client.post("/documents", headers=H(tok), files={"file": ("a.png", b"\x89PNG\r\n\x1a\n0000", "image/png")}),
        client.post("/consents", headers=H(tok), json={"physician_id": doc_id}),
    ]
    for r in refused:
        assert r.status_code == 403 and "guardian" in r.json()["detail"]


def test_elder_can_act_alone():
    _, tok, _ = activated("elder")
    doc_id, _, slot_id = physician_with_slot()
    assert client.post("/appointments", headers=H(tok), json={"slot_id": slot_id}).status_code == 200
    cid = client.post("/messages/conversations", headers=H(tok), json={"physician_id": doc_id}).json()["id"]
    sent = client.post(f"/messages/conversations/{cid}/messages", headers=H(tok), json={"text": "hi"})
    assert sent.status_code == 200


# ------------------------------------------------------------------ the guardian acting for them
def test_guardian_lists_dependents_and_acts_for_a_child(kind):
    dep_id, _, guardian_email = activated(kind)
    guardian, g_tok = adult_patient(guardian_email.upper())       # email match ignores case
    me = client.get("/auth/me", headers=H(g_tok)).json()
    assert me["dependents"] == 1
    listed = client.get("/guardian/dependents", headers=H(g_tok)).json()
    assert [(d["id"], d["account_type"]) for d in listed] == [(dep_id, kind)]

    s = session_for(g_tok, dep_id)
    assert s.status_code == 200
    d_tok = s.json()["token"]
    assert s.json()["user"]["acting_guardian"] == {"id": guardian.id, "full_name": guardian.full_name}

    doc_id, doc_tok, slot_id = physician_with_slot()
    booked = client.post("/appointments", headers=H(d_tok), json={"slot_id": slot_id})
    assert booked.status_code == 200 and booked.json()["patient"]["id"] == dep_id
    cid = client.post("/messages/conversations", headers=H(d_tok), json={"physician_id": doc_id}).json()["id"]
    sent = client.post(f"/messages/conversations/{cid}/messages", headers=H(d_tok), json={"text": "For my child"})
    assert sent.status_code == 200 and sent.json()["by_guardian"] is True and sent.json()["mine"] is True
    seen = client.get(f"/messages/conversations/{cid}", headers=H(doc_tok)).json()["messages"]
    assert seen[0]["by_guardian"] is True

    with SessionLocal() as db:
        appt = db.scalar(select(Appointment).where(Appointment.id == booked.json()["id"]))
        assert appt.booked_by == guardian.id and appt.patient_id == dep_id
        assert db.scalar(select(Message.on_behalf_by).where(Message.conversation_id == cid)) == guardian.id
        entry = db.scalar(select(LedgerEntry).where(LedgerEntry.event_type == "APPOINTMENT_REQUESTED",
                                                    LedgerEntry.subject_id == dep_id))
        assert entry.actor_id == guardian.id and entry.details["on_behalf_of"] == dep_id
    record = chatlog.read(chatlog.physician_path(dep_id, doc_id))[-1]
    assert record["sender_id"] == dep_id and record["written_by_guardian_id"] == guardian.id


def test_guardian_can_enter_the_childs_national_id():
    r, body = register("child")
    client.post("/auth/verify-code", headers=H(r.json()["token"]), json={"code": r.json()["dev_code"]})
    _, g_tok = adult_patient(body["guardian_email"])
    listed = client.get("/guardian/dependents", headers=H(g_tok)).json()
    assert listed[0]["needs_national_id"] is True
    d_tok = session_for(g_tok, listed[0]["id"]).json()["token"]
    done = client.post("/identity/child-national-id", headers=H(d_tok), json={"national_id": national_id(CHILD_BIRTH)})
    assert done.json()["user"]["status"] == ACTIVE


def test_no_session_before_the_code_is_entered():
    r, body = register("child")
    _, g_tok = adult_patient(body["guardian_email"])
    assert session_for(g_tok, r.json()["user"]["id"]).status_code == 409


def test_only_the_named_guardian_can_act():
    dep_id, _, _ = activated("child")
    _, stranger_tok = adult_patient()
    assert session_for(stranger_tok, dep_id).status_code == 404
    assert client.get("/guardian/dependents", headers=H(stranger_tok)).json() == []


def test_dependents_and_delegated_sessions_cannot_be_guardians():
    dep_id, dep_tok, guardian_email = activated("elder")
    assert client.get("/guardian/dependents", headers=H(dep_tok)).status_code == 403
    _, g_tok = adult_patient(guardian_email)
    d_tok = session_for(g_tok, dep_id).json()["token"]
    assert client.get("/guardian/dependents", headers=H(d_tok)).status_code == 403


def test_guardian_session_ends_when_the_guardian_is_blocked_or_signs_out_everywhere():
    dep_id, _, guardian_email = activated("child")
    guardian, g_tok = adult_patient(guardian_email)
    d_tok = session_for(g_tok, dep_id).json()["token"]
    assert client.get("/auth/me", headers=H(d_tok)).status_code == 200
    with SessionLocal() as db:
        db.get(User, guardian.id).token_version += 1            # password changed
        db.commit()
    assert client.get("/auth/me", headers=H(d_tok)).status_code == 401

    dep_id, _, guardian_email = activated("elder")
    guardian, g_tok = adult_patient(guardian_email)
    d_tok = session_for(g_tok, dep_id).json()["token"]
    with SessionLocal() as db:
        db.get(User, guardian.id).status = BLOCKED
        db.commit()
    assert client.get("/auth/me", headers=H(d_tok)).status_code == 401


def test_physician_sees_the_account_type(kind):
    dep_id, tok, guardian_email = activated(kind)
    if kind == "child":
        _, g_tok = adult_patient(guardian_email)
        tok = session_for(g_tok, dep_id).json()["token"]
    doc_id, doc_tok, _ = physician_with_slot()
    cid = client.post("/messages/conversations", headers=H(tok), json={"physician_id": doc_id}).json()["id"]
    client.post(f"/messages/conversations/{cid}/messages", headers=H(tok), json={"text": "hello"})
    listed = client.get("/messages/conversations", headers=H(doc_tok)).json()
    assert listed[0]["patient"]["account_type"] == kind


# ------------------------------------------------------------------ an elder without a caregiver
def test_elder_can_sign_up_without_a_caregiver(monkeypatch):
    sent = []
    monkeypatch.setattr(mailer, "send", lambda to, subject, body: sent.append(to) or True)
    r, body = register("elder", guardian_email=None)
    assert r.status_code == 200, r.text
    assert r.json()["user"]["guardian_email"] is None
    assert sent[-1] == body["email"]                              # the code goes to the elder's own email
    assert "caregiver" not in r.json()["message"]
    v = client.post("/auth/verify-code", headers=H(r.json()["token"]), json={"code": r.json()["dev_code"]})
    user = v.json()["user"]
    assert user["status"] == ACTIVE and user["email_verified"] is True   # no national ID, as with a caregiver
    mine = client.get("/guardian/mine", headers=H(r.json()["token"])).json()
    assert mine["guardian_email"] is None and mine["can_change"] is True


def test_elder_names_a_caregiver_later_who_confirms_with_a_code(monkeypatch):
    r, _ = register("elder", guardian_email=None)
    tok = r.json()["token"]
    client.post("/auth/verify-code", headers=H(tok), json={"code": r.json()["dev_code"]})
    sent = []
    monkeypatch.setattr(mailer, "send", lambda to, subject, body: sent.append((to, body)) or True)
    carer = _email("carer")
    asked = client.post("/guardian/mine", headers=H(tok), json={"email": carer})
    assert asked.status_code == 200, asked.text
    code = asked.json()["dev_code"]
    assert sent[-1][0] == carer and code in sent[-1][1]
    assert client.get("/auth/me", headers=H(tok)).json()["guardian_email"] is None   # not before the code
    assert client.post("/guardian/mine/confirm", headers=H(tok), json={"code": "000000"}).status_code == 400
    done = client.post("/guardian/mine/confirm", headers=H(tok), json={"code": code})
    assert done.status_code == 200 and done.json()["user"]["guardian_email"] == carer

    guardian, g_tok = adult_patient(carer)
    listed = client.get("/guardian/dependents", headers=H(g_tok)).json()
    assert [d["id"] for d in listed] == [r.json()["user"]["id"]]
    assert session_for(g_tok, listed[0]["id"]).status_code == 200
    mine = client.get("/guardian/mine", headers=H(tok)).json()
    assert mine["linked"] is True and mine["guardian_name"] == guardian.full_name


def test_removing_or_replacing_the_caregiver_ends_their_access():
    dep_id, tok, carer = activated("elder")
    _, g_tok = adult_patient(carer)
    d_tok = session_for(g_tok, dep_id).json()["token"]
    # Only the elder, not the caregiver acting for them, chooses the caregiver.
    assert client.delete("/guardian/mine", headers=H(d_tok)).status_code == 403
    assert client.post("/guardian/mine", headers=H(d_tok), json={"email": _email("x")}).status_code == 403
    assert client.delete("/guardian/mine", headers=H(tok)).json()["user"]["guardian_email"] is None
    assert client.get("/auth/me", headers=H(d_tok)).status_code == 401
    assert client.get("/guardian/dependents", headers=H(g_tok)).json() == []


def test_a_child_sees_but_cannot_change_their_guardian():
    _, tok, guardian_email = activated("child")
    mine = client.get("/guardian/mine", headers=H(tok)).json()
    assert mine["guardian_email"] == guardian_email and mine["can_change"] is False
    assert client.post("/guardian/mine", headers=H(tok), json={"email": _email("x")}).status_code == 403
    assert client.delete("/guardian/mine", headers=H(tok)).status_code == 403
    _, adult_tok = adult_patient()
    assert client.get("/guardian/mine", headers=H(adult_tok)).status_code == 403


# ------------------------------------------------------------------ account details
def test_child_alone_cannot_change_account_details():
    child_id, tok, guardian_email = activated("child")
    r = client.patch("/auth/me", headers=H(tok), json={"current_password": "Passw0rd!", "full_name": "New Name"})
    assert r.status_code == 403 and "guardian" in r.json()["detail"]
    assert client.post("/auth/me/email/confirm", headers=H(tok), json={"code": "123456"}).status_code == 403

    # The guardian, acting for the child, confirms with their own password.
    with SessionLocal() as db:
        db.get(User, child_id).password_hash = hash_password("ChildPass1")
        db.commit()
    _, g_tok = adult_patient(guardian_email)
    d_tok = session_for(g_tok, child_id).json()["token"]
    wrong = client.patch("/auth/me", headers=H(d_tok), json={"current_password": "ChildPass1", "full_name": "X Y Z"})
    assert wrong.status_code == 401
    ok = client.patch("/auth/me", headers=H(d_tok),
                      json={"current_password": "Passw0rd!", "full_name": "Renamed Child", "new_password": "NewPass12"})
    assert ok.status_code == 200 and ok.json()["full_name"] == "Renamed Child"
    me = client.get("/auth/me", headers=H(ok.json()["token"])).json()   # still the guardian acting
    assert me["acting_guardian"]["id"] is not None
    with SessionLocal() as db:
        entry = db.scalar(select(LedgerEntry).where(LedgerEntry.event_type == "ACCOUNT_UPDATED",
                                                    LedgerEntry.subject_id == child_id))
        assert entry.details["on_behalf_of"] == child_id


def test_elder_can_change_their_own_details():
    _, tok, _ = activated("elder")
    r = client.patch("/auth/me", headers=H(tok), json={"current_password": "Passw0rd!", "full_name": "Older Name"})
    assert r.status_code == 200 and r.json()["full_name"] == "Older Name"


# ------------------------------------------------------------------ email
def test_with_email_set_up_codes_go_by_email_and_are_not_shown(monkeypatch):
    sent = []
    monkeypatch.setattr(settings, "smtp_host", "localhost")
    monkeypatch.setattr(mailer, "send", lambda to, subject, body: sent.append((to, subject, body)) or True)
    r, body = register("child")
    assert r.status_code == 200 and "dev_code" not in r.json()
    to, subject, text = sent[-1]
    assert to == body["guardian_email"] and body["full_name"] in subject
    with SessionLocal() as db:
        code = db.scalar(select(VerificationCode.code).where(VerificationCode.user_id == r.json()["user"]["id"]))
    assert code in text and "national ID" in text

    adult = client.post("/auth/register", json={
        "full_name": "Mail Adult", "email": _email("adult"), "phone": f"+2015{uuid.uuid4().int % 10**8:08d}",
        "password": "Passw0rd!", "role": "patient"})
    assert "dev_code" not in adult.json() and sent[-1][0] == adult.json()["user"]["email"]


def test_mailer_speaks_smtp(monkeypatch):
    calls = []

    class FakeSMTP:
        def __init__(self, host, port, timeout):
            calls.append(("connect", host, port))

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def starttls(self, context):
            calls.append(("starttls",))

        def login(self, user, password):
            calls.append(("login", user))

        def send_message(self, msg):
            calls.append(("send", msg["To"], msg["Subject"], msg.get_content().strip()))

    monkeypatch.setattr(mailer.smtplib, "SMTP", FakeSMTP)
    for key, value in {"smtp_host": "smtp.example.com", "smtp_port": 587, "smtp_security": "starttls",
                       "smtp_user": "me@example.com", "smtp_password": "app-password", "smtp_from": ""}.items():
        monkeypatch.setattr(settings, key, value)
    mailer.send_now("you@example.com", "Hello", "Body")
    assert calls == [("connect", "smtp.example.com", 587), ("starttls",), ("login", "me@example.com"),
                     ("send", "you@example.com", "Hello", "Body")]
