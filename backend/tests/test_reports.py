"""Reports between users: who may report whom, the admin review (validate with a warning, dismiss, delete),
and the warning the reported user must acknowledge."""
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.db import SessionLocal
from app.main import app
from app.models import ACTIVE, CHILD, AccountWarning, LedgerEntry, PhysicianProfile, User
from app.routers import messages as messages_router
from app.routers import reports as reports_router
from app.security import create_token, hash_password

client = TestClient(app)


def _user(role, **extra):
    n = uuid.uuid4().hex[:8]
    with SessionLocal() as db:
        u = User(email=f"rep-{n}@meditrust-test.com", phone=None if extra.get("account_type") else
                 f"+2019{int(n, 16) % 10**8:08d}", password_hash=hash_password("Passw0rd!"),
                 full_name=f"Rep {role} {n}", role=role, status=ACTIVE, **extra)
        db.add(u)
        db.flush()
        if role == "physician":
            db.add(PhysicianProfile(user_id=u.id, specialty="Cardiology", cert_status="approved"))
        db.commit()
        db.refresh(u)
        return u, create_token(u)


def H(tok):
    return {"Authorization": f"Bearer {tok}"}


@pytest.fixture(autouse=True)
def _no_throttle():
    reports_router.throttle.clear()
    messages_router.throttle.clear()


@pytest.fixture
def people():
    patient, p_tok = _user("patient")
    doctor, d_tok = _user("physician")
    admin, a_tok = _user("admin")
    return patient, p_tok, doctor, d_tok, a_tok


def report(tok, reported_id, text="He was rude and insulting in our messages.", category="harassment", **kw):
    return client.post("/reports", headers=H(tok),
                       json={"reported_id": reported_id, "category": category, "description": text, **kw})


def admin_reports(a_tok, status="open", **params):
    r = client.get("/admin/reports", headers=H(a_tok), params={"status": status, **params})
    assert r.status_code == 200, r.text
    return r.json()


def test_patient_reports_a_physician_admin_validates_and_the_physician_must_acknowledge(people):
    patient, p_tok, doctor, d_tok, a_tok = people
    r = report(p_tok, doctor.id)
    assert r.status_code == 200, r.text
    rid = r.json()["id"]
    assert r.json()["status"] == "open"

    stats = client.get("/admin/stats", headers=H(a_tok)).json()
    assert stats["open_reports"] >= 1

    item = next(x for x in admin_reports(a_tok, user_id=doctor.id) if x["id"] == rid)
    assert item["reporter"]["id"] == patient.id and item["reporter"]["email"] == patient.email
    assert item["reported"]["id"] == doctor.id and item["reported"]["role"] == "physician"
    assert item["description"] == "He was rude and insulting in our messages."
    assert item["category"] == "harassment" and item["filed_by_guardian"] is None

    v = client.post(f"/admin/reports/{rid}/validate", headers=H(a_tok),
                    json={"warning": "Please keep your messages to patients respectful.", "note": "checked"})
    assert v.status_code == 200, v.text
    assert v.json()["status"] == "validated" and v.json()["warning"]["acknowledged_at"] is None
    assert v.json()["reported"]["warnings"] == 1
    assert client.post(f"/admin/reports/{rid}/validate", headers=H(a_tok),
                       json={"warning": "Again and again and again."}).status_code == 409

    me = client.get("/auth/me", headers=H(d_tok)).json()
    assert [w["message"] for w in me["warnings"]] == ["Please keep your messages to patients respectful."]
    wid = me["warnings"][0]["id"]
    # Nobody else can acknowledge it.
    assert client.post(f"/warnings/{wid}/acknowledge", headers=H(p_tok)).status_code == 404
    assert client.post(f"/warnings/{wid}/acknowledge", headers=H(d_tok)).json()["acknowledged_at"]
    assert client.get("/auth/me", headers=H(d_tok)).json()["warnings"] == []
    assert len(client.get("/warnings", headers=H(d_tok)).json()) == 1   # still listed, acknowledged

    mine = client.get("/reports/mine", headers=H(p_tok)).json()
    assert mine[0]["id"] == rid and mine[0]["status"] == "validated"
    assert "admin_note" not in mine[0]          # the admin's note is internal

    with SessionLocal() as db:
        events = list(db.scalars(select(LedgerEntry).where(LedgerEntry.subject_id == doctor.id)))
        types = [e.event_type for e in events]
        assert {"REPORT_FILED", "REPORT_VALIDATED", "USER_WARNED", "WARNING_ACKNOWLEDGED"} <= set(types)
        by_type = {e.event_type: e.details for e in events}
        assert by_type["REPORT_FILED"]["description"] == "He was rude and insulting in our messages."
        assert by_type["USER_WARNED"]["message"] == "Please keep your messages to patients respectful."
        assert by_type["REPORT_VALIDATED"]["note"] == "checked"


def test_physician_can_report_only_patients_they_have_contact_with(people):
    patient, p_tok, doctor, d_tok, _ = people
    assert report(d_tok, patient.id).status_code == 404
    cid = client.post("/messages/conversations", headers=H(p_tok), json={"physician_id": doctor.id}).json()["id"]
    client.post(f"/messages/conversations/{cid}/messages", headers=H(p_tok), json={"text": "hello"})
    r = report(d_tok, patient.id, "The patient sent threatening messages.", "harassment", conversation_id=cid)
    assert r.status_code == 200, r.text

    other, _ = _user("physician")
    # A conversation that is not between these two cannot be attached.
    assert report(p_tok, other.id, conversation_id=cid).status_code == 404


def test_who_cannot_be_reported_and_bad_input(people):
    patient, p_tok, doctor, d_tok, a_tok = people
    other_patient, _ = _user("patient")
    admin = client.get("/auth/me", headers=H(a_tok)).json()
    assert report(p_tok, patient.id).status_code == 404            # yourself
    assert report(p_tok, other_patient.id).status_code == 404      # patients cannot report patients
    assert report(p_tok, admin["id"]).status_code == 404           # administrators
    assert report(p_tok, 999999).status_code == 404
    assert report(a_tok, doctor.id).status_code == 403             # administrators do not file reports
    assert report(p_tok, doctor.id, category="nonsense").status_code == 422
    assert report(p_tok, doctor.id, text="   bad    ").status_code == 422
    assert client.get("/admin/reports", headers=H(p_tok)).status_code == 403


def test_one_open_report_per_person_until_it_is_reviewed(people):
    _, p_tok, doctor, _, a_tok = people
    rid = report(p_tok, doctor.id).json()["id"]
    assert report(p_tok, doctor.id).status_code == 409
    d = client.post(f"/admin/reports/{rid}/dismiss", headers=H(a_tok), json={"note": "not enough detail"})
    assert d.json()["status"] == "dismissed" and d.json()["admin_note"] == "not enough detail"
    assert client.post(f"/admin/reports/{rid}/dismiss", headers=H(a_tok), json={}).status_code == 409
    assert report(p_tok, doctor.id, "It happened again, with more detail this time.").status_code == 200
    assert rid in [x["id"] for x in admin_reports(a_tok, "dismissed")]


def test_deleting_a_report_keeps_the_warning(people):
    _, p_tok, doctor, d_tok, a_tok = people
    rid = report(p_tok, doctor.id).json()["id"]
    client.post(f"/admin/reports/{rid}/validate", headers=H(a_tok), json={"warning": "Be respectful, please."})
    assert client.delete(f"/admin/reports/{rid}", headers=H(a_tok)).json() == {"ok": True}
    assert rid not in [x["id"] for x in admin_reports(a_tok, "all")]
    assert client.delete(f"/admin/reports/{rid}", headers=H(a_tok)).status_code == 404
    assert client.delete(f"/admin/reports/{rid}", headers=H(p_tok)).status_code == 403
    me = client.get("/auth/me", headers=H(d_tok)).json()
    assert [w["message"] for w in me["warnings"]] == ["Be respectful, please."]
    with SessionLocal() as db:
        w = db.scalar(select(AccountWarning).where(AccountWarning.user_id == doctor.id))
        assert w.report_id is None
        assert db.scalar(select(LedgerEntry).where(LedgerEntry.event_type == "REPORT_DELETED",
                                                   LedgerEntry.subject_id == doctor.id))


def test_a_guardian_reports_for_a_child_who_cannot_report_alone(people):
    guardian, _, doctor, _, a_tok = people
    child, child_tok = _user("patient", account_type=CHILD, guardian_email=guardian.email, guardian_id=guardian.id)
    with SessionLocal() as db:
        acting_tok = create_token(db.get(User, child.id), acting_guardian=db.get(User, guardian.id))
    r = report(acting_tok, doctor.id, "The doctor shouted at my son during the visit.", "unprofessional")
    assert r.status_code == 200, r.text
    assert r.json()["by_guardian"] is True
    item = next(x for x in admin_reports(a_tok) if x["id"] == r.json()["id"])
    assert item["reporter"]["id"] == child.id and item["reporter"]["account_type"] == "child"
    assert item["filed_by_guardian"]["id"] == guardian.id

    other_doctor, _ = _user("physician")
    r = report(child_tok, other_doctor.id, "He said something that scared me.")
    assert r.status_code == 403 and "guardian" in r.json()["detail"]


def test_admin_reads_the_whole_conversation_behind_a_report(people):
    patient, p_tok, doctor, d_tok, a_tok = people
    cid = client.post("/messages/conversations", headers=H(p_tok), json={"physician_id": doctor.id}).json()["id"]
    client.post(f"/messages/conversations/{cid}/messages", headers=H(p_tok), json={"text": "My results attached"})
    sent = client.post(f"/messages/conversations/{cid}/files", headers=H(p_tok), data={"text": "CBC"},
                       files={"file": ("cbc.png", _png(), "image/png")}).json()
    client.post(f"/messages/conversations/{cid}/messages", headers=H(d_tok), json={"text": "Stop wasting my time"})

    # Filed from the profile, not the conversation: the admin still gets the conversation between them.
    rid = report(p_tok, doctor.id, "The doctor answered rudely to my question.").json()["id"]
    item = next(x for x in admin_reports(a_tok) if x["id"] == rid)
    assert item["conversation_id"] == cid and item["filed_from_conversation"] is False

    assert client.get(f"/admin/reports/{rid}/conversation", headers=H(p_tok)).status_code == 403
    conv = client.get(f"/admin/reports/{rid}/conversation", headers=H(a_tok)).json()
    assert conv["conversation"]["patient"]["id"] == patient.id
    assert [(m["sender"], m["text"]) for m in conv["messages"]] == [
        ("patient", "My results attached"), ("patient", "CBC"), ("physician", "Stop wasting my time")]
    assert conv["messages"][1]["file"]["name"] == "cbc.png"

    f = client.get(f"/admin/reports/{rid}/files/{sent['id']}", headers=H(a_tok))
    assert f.status_code == 200 and f.headers["content-type"] == "image/png"

    # A report between people with no conversation has none to read.
    other, _ = _user("physician")
    rid2 = report(p_tok, other.id).json()["id"]
    assert next(x for x in admin_reports(a_tok) if x["id"] == rid2)["conversation_id"] is None
    assert client.get(f"/admin/reports/{rid2}/conversation", headers=H(a_tok)).status_code == 404
    assert client.get(f"/admin/reports/{rid2}/files/{sent['id']}", headers=H(a_tok)).status_code == 404

    with SessionLocal() as db:
        types = set(db.scalars(select(LedgerEntry.event_type).where(LedgerEntry.subject_id == patient.id)))
        assert {"REPORT_CONVERSATION_READ", "REPORT_FILE_VIEWED"} <= types


def _png() -> bytes:
    import io

    from PIL import Image
    out = io.BytesIO()
    Image.new("RGB", (40, 30), "white").save(out, format="PNG")
    return out.getvalue()


def test_reports_are_rate_limited(people):
    _, p_tok, _, _, _ = people
    codes = [report(p_tok, _user("physician")[0].id).status_code for _ in range(6)]
    assert codes == [200] * 5 + [429]
