"""Email changes need a code sent to the new address, and guardian linking trusts only a verified email.

The attack these close: a child names a parent's address that has no MediTrust account yet. Someone else sets
their own account's email to that address and is linked as the child's guardian, able to act for the child.
"""
import uuid
from datetime import datetime

from fastapi.testclient import TestClient
from sqlalchemy import select

from app import accounts, mailer
from app.db import SessionLocal
from app.main import app
from app.models import ACTIVE, LedgerEntry, User
from app.security import create_token, hash_password

client = TestClient(app)
PASSWORD = "Passw0rd!"


def H(tok):
    return {"Authorization": f"Bearer {tok}"}


def _email(tag):
    return f"{tag}-{uuid.uuid4().hex[:8]}@meditrust-test.com"


def adult(verified=True):
    with SessionLocal() as db:
        u = User(email=_email("adult"), phone=f"+2013{uuid.uuid4().int % 10**8:08d}", full_name="Adult Person",
                 password_hash=hash_password(PASSWORD), role="patient", status=ACTIVE,
                 email_verified_at=datetime.now() if verified else None)
        db.add(u)
        db.commit()
        db.refresh(u)
        return u, create_token(u)


def child_naming(guardian_email):
    r = client.post("/auth/register", json={"account_type": "child", "full_name": "Little One", "email": _email("kid"),
                                            "password": PASSWORD, "guardian_email": guardian_email})
    assert r.status_code == 200, r.text
    return r.json()["user"]["id"]


def change_email(tok, new_email, **extra):
    return client.patch("/auth/me", headers=H(tok), json={"current_password": PASSWORD, "email": new_email, **extra})


def confirm(tok, code):
    return client.post("/auth/me/email/confirm", headers=H(tok), json={"code": code})


def me(tok):
    return client.get("/auth/me", headers=H(tok)).json()


# ------------------------------------------------------------------ the email change itself
def test_new_email_waits_for_the_code_sent_to_it():
    u, tok = adult()
    new = _email("new")
    r = change_email(tok, new, full_name="Renamed Person")
    assert r.status_code == 200
    out = r.json()
    assert out["email"] == u.email and out["full_name"] == "Renamed Person"   # name changes at once, email not
    assert out["email_change"]["new_email"] == new and new in out["email_change"]["message"]
    assert me(tok)["email"] == u.email

    done = confirm(tok, out["email_change"]["dev_code"])
    assert done.status_code == 200 and done.json()["email"] == new and done.json()["email_verified"] is True
    assert me(tok)["email"] == new
    with SessionLocal() as db:
        entry = db.scalar(select(LedgerEntry).where(LedgerEntry.event_type == "EMAIL_CHANGED",
                                                    LedgerEntry.subject_id == u.id))
        assert entry.details == {"old_email": u.email, "new_email": new}


def test_a_wrong_code_does_not_change_the_email_and_too_many_end_the_code():
    u, tok = adult()
    code = change_email(tok, _email("new")).json()["email_change"]["dev_code"]
    wrong = "000000" if code != "000000" else "111111"
    r = confirm(tok, wrong)
    assert r.status_code == 400 and r.json()["detail"] == "The code is wrong"
    for _ in range(10):
        if confirm(tok, wrong).json()["detail"].startswith("Too many"):
            break
    assert confirm(tok, code).status_code == 400          # the right code no longer works either
    assert me(tok)["email"] == u.email


def test_confirming_with_nothing_pending_is_refused():
    _, tok = adult()
    r = confirm(tok, "123456")
    assert r.status_code == 400 and "No email change" in r.json()["detail"]


def test_an_address_in_use_is_refused_before_any_code_is_sent():
    other, _ = adult()
    _, tok = adult()
    r = change_email(tok, other.email.upper())
    assert r.status_code == 409 and r.json()["detail"] == "Email already in use"
    assert confirm(tok, "123456").status_code == 400


def test_the_wrong_password_changes_nothing():
    u, tok = adult()
    r = client.patch("/auth/me", headers=H(tok), json={"current_password": "Wrong-pass1", "email": _email("x")})
    assert r.status_code == 401
    assert confirm(tok, "123456").status_code == 400


def test_a_second_change_must_wait_like_any_code():
    _, tok = adult()
    assert change_email(tok, _email("one")).status_code == 200
    r = change_email(tok, _email("two"))
    assert r.status_code == 429


def test_the_activation_code_and_the_email_code_are_not_interchangeable():
    r = client.post("/auth/register", json={"full_name": "New Adult", "email": _email("reg"), "password": PASSWORD,
                                            "phone": f"+2014{uuid.uuid4().int % 10**8:08d}"})
    tok, activation = r.json()["token"], r.json()["dev_code"]
    assert me(tok)["email_verified"] is False
    email_code = change_email(tok, _email("typo-fixed")).json()["email_change"]["dev_code"]
    if email_code != activation:
        assert client.post("/auth/verify-code", headers=H(tok), json={"code": email_code}).status_code == 400
        assert confirm(tok, activation).status_code == 400
    assert client.post("/auth/verify-code", headers=H(tok), json={"code": activation}).status_code == 200
    assert me(tok)["email_verified"] is True           # the activation code went to the account's email


def test_with_email_set_up_the_code_goes_to_the_new_address_and_the_old_one_is_told(monkeypatch):
    sent = []
    monkeypatch.setattr(mailer, "configured", lambda: True)
    monkeypatch.setattr(mailer, "send", lambda to, subject, body: sent.append((to, subject, body)) or True)
    u, tok = adult()
    new = _email("new")
    r = change_email(tok, new)
    assert "dev_code" not in r.json()["email_change"]
    to, _, body = sent[-1]
    assert to == new
    code = body.split("Confirmation code: ")[1][:6]
    assert confirm(tok, code).status_code == 200
    assert sent[-1][0] == u.email and new in sent[-1][2]


# ------------------------------------------------------------------ guardian linking
def test_typing_a_parents_address_no_longer_links_their_child():
    parent = _email("parent")                 # no MediTrust account
    child_id = child_naming(parent)
    _, attacker = adult()
    r = change_email(attacker, parent)
    assert r.status_code == 200 and me(attacker)["email"] != parent
    assert client.get("/guardian/dependents", headers=H(attacker)).json() == []
    assert client.post(f"/guardian/dependents/{child_id}/session", headers=H(attacker)).status_code == 404
    assert me(attacker)["dependents"] == 0


def test_an_unverified_email_is_never_linked():
    u, tok = adult(verified=False)   # e.g. an account whose email changed before codes were required
    child_naming(u.email)
    assert client.get("/guardian/dependents", headers=H(tok)).json() == []
    assert me(tok)["dependents"] == 0


def test_the_real_parent_is_linked_once_their_new_address_is_confirmed():
    parent = _email("parent")
    child_id = child_naming(parent)
    _, tok = adult()
    code = change_email(tok, parent).json()["email_change"]["dev_code"]
    assert confirm(tok, code).status_code == 200
    assert me(tok)["dependents"] == 1
    assert [d["id"] for d in client.get("/guardian/dependents", headers=H(tok)).json()] == [child_id]


def test_linked_dependents_follow_their_guardian_to_the_new_address():
    g, tok = adult()
    child_id = child_naming(g.email)
    assert [d["id"] for d in client.get("/guardian/dependents", headers=H(tok)).json()] == [child_id]
    new = _email("moved")
    confirm(tok, change_email(tok, new).json()["email_change"]["dev_code"])
    with SessionLocal() as db:
        assert db.get(User, child_id).guardian_email == new
    assert [d["id"] for d in client.get("/guardian/dependents", headers=H(tok)).json()] == [child_id]


def test_link_dependents_needs_a_verified_email():
    with SessionLocal() as db:
        u = User(email=_email("g"), full_name="G", password_hash="x", role="patient", status=ACTIVE)
        db.add(u)
        db.flush()
        d = User(email=_email("d"), full_name="D", password_hash="x", role="patient", status=ACTIVE,
                 account_type="elder", guardian_email=u.email)
        db.add(d)
        db.flush()
        accounts.link_dependents(db, u)
        assert d.guardian_id is None
        u.email_verified_at = datetime.now()
        accounts.link_dependents(db, u)
        assert d.guardian_id == u.id
        db.rollback()
