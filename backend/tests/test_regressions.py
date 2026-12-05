"""Regression tests for the issues found in the December 2026 review. No OCR needed: users are created
directly in the database and the document reader is stubbed where a document has to be processed."""
import io
import os
import subprocess
import sys
import threading
import uuid
from datetime import date, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image
from sqlalchemy import select

from app import conflicts, ledger, pipeline
from app.config import settings
from app.db import SessionLocal
from app.main import app
from app.models import (ACTIVE, PENDING_CONTACT, S_CONF, S_PEND, S_REJ, S_VER, Appointment,
                        ClinicalElement, Conflict, Document, Hospital, LedgerEntry,
                        PhysicianProfile, RevokedToken, Room, Slot, User)
from app.security import create_token, hash_password
from app.seed import create_admin
from app.storage import Upload

client = TestClient(app)
PASSWORD = "Passw0rd!"
BACKEND = Path(__file__).resolve().parent.parent


def H(token):
    return {"Authorization": f"Bearer {token}"}


def _png(color=(200, 200, 200)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", (40, 40), color).save(buf, format="PNG")
    return buf.getvalue()


def make_user(role="patient", status=ACTIVE, specialty="Hematology", cert="approved", phone=None):
    n = uuid.uuid4().hex[:10]
    with SessionLocal() as db:
        u = User(email=f"{role}-{n}@meditrust-test.com", phone=phone or f"+20{int(n, 16) % 10**10:010d}",
                 password_hash=hash_password(PASSWORD), full_name=f"Reg {role} {n}", role=role, status=status)
        db.add(u)
        db.flush()
        if role == "physician":
            db.add(PhysicianProfile(user_id=u.id, specialty=specialty, cert_status=cert))
        db.commit()
        db.refresh(u)
        return u, create_token(u)


def admin_token():
    with SessionLocal() as db:
        a = create_admin(db, f"admin-{uuid.uuid4().hex[:8]}@meditrust-test.com", "Admin@12345")
        db.commit()
        return a, create_token(a)


def make_document(patient, specialty="Hematology", values=(("blood_group", "O+", S_VER),)):
    with SessionLocal() as db:
        doc = Document(patient_id=patient.id, uploaded_by=patient.id, filename="d.png",
                       file_path=Upload(_png(), "image/png", "x", "d.png").store("documents"), mime="image/png",
                       sha256=uuid.uuid4().hex, status="verified", specialty=specialty, provider="tesseract")
        db.add(doc)
        db.flush()
        els = []
        for attr, value, state in values:
            el = ClinicalElement(patient_id=patient.id, document_id=doc.id, attribute=attr, label=attr, value=value,
                                 actor_id=patient.id, state=state, is_critical=attr == "blood_group")
            db.add(el)
            els.append(el)
        db.commit()
        return doc.id, [e.id for e in els]


def make_room():
    with SessionLocal() as db:
        h = Hospital(name="Reg Hospital", city="Cairo")
        h.rooms = [Room(name="R")]
        db.add(h)
        db.commit()
        return h.rooms[0].id


# ------------------------------------------------------------------ routes and slots
def test_my_slots_route_is_not_shadowed():
    _, tok = make_user("physician")
    r = client.get("/physicians/me/slots", headers=H(tok))
    assert r.status_code == 200, r.text


def test_removing_a_slot_with_cancelled_appointment_hides_it():
    phys, dt = make_user("physician")
    _, pt = make_user("patient")
    room = make_room()
    day = (date.today() + timedelta(days=3)).isoformat()
    body = {"room_id": room, "date": day, "start_time": "09:00", "end_time": "09:30", "duration_minutes": 30}
    sid = client.post("/physicians/me/slots", headers=H(dt), json=body).json()["slots"][0]["id"]
    aid = client.post("/appointments", headers=H(pt), json={"slot_id": sid}).json()["id"]
    client.post(f"/appointments/{aid}/cancel", headers=H(pt), json={})
    r = client.delete(f"/physicians/me/slots/{sid}", headers=H(dt))
    assert r.status_code == 200, r.text
    assert sid not in [s["id"] for s in client.get("/physicians/me/slots", headers=H(dt)).json()]
    assert sid not in [s["id"] for s in client.get(f"/physicians/{phys.id}/slots", headers=H(pt)).json()]
    with SessionLocal() as db:
        assert db.get(Appointment, aid).slot_id == sid  # history kept
    # The same time can be offered again: the closed slot is reopened.
    r = client.post("/physicians/me/slots", headers=H(dt), json=body).json()
    assert r["created"] == 1 and r["slots"][0]["id"] == sid


def test_deleting_an_unused_slot_still_deletes_it():
    _, dt = make_user("physician")
    room = make_room()
    day = (date.today() + timedelta(days=4)).isoformat()
    sid = client.post("/physicians/me/slots", headers=H(dt), json={
        "room_id": room, "date": day, "start_time": "10:00", "end_time": "10:30", "duration_minutes": 30,
    }).json()["slots"][0]["id"]
    assert client.delete(f"/physicians/me/slots/{sid}", headers=H(dt)).status_code == 200
    with SessionLocal() as db:
        assert db.get(Slot, sid) is None


# ------------------------------------------------------------------ seed
def test_two_admins_can_be_created():
    a1, _ = admin_token()
    a2, _ = admin_token()
    assert a1.phone != a2.phone


def test_demo_patient_does_not_take_the_readme_specimen_id():
    from app import seed
    with SessionLocal() as db:
        seed.demo(db)
        demo = db.scalar(select(User).where(User.email == "patient@demo-meditrust.com"))
        assert demo.national_id != "29901011234567"


# ------------------------------------------------------------------ review integrity
def test_rejected_value_cannot_be_revived_by_edit():
    pat, _ = make_user("patient")
    _, dt = make_user("physician")
    _, (eid,) = make_document(pat, values=(("hemoglobin", "13", S_REJ),))
    r = client.post(f"/review/elements/{eid}", headers=H(dt), json={"action": "edit", "value": "14"})
    assert r.status_code == 409
    with SessionLocal() as db:
        assert db.get(ClinicalElement, eid).state == S_REJ


def test_rejecting_a_document_withdraws_its_values_and_closes_conflicts():
    pat, _ = make_user("patient")
    _, dt = make_user("physician")
    _, (old,) = make_document(pat, values=(("blood_group", "O+", S_VER),))
    did, (new, hb) = make_document(pat, values=(("blood_group", "A+", S_PEND), ("hemoglobin", "12", S_VER)))
    client.post(f"/review/elements/{new}", headers=H(dt), json={"action": "confirm"})
    with SessionLocal() as db:
        assert db.get(ClinicalElement, old).state == S_CONF
    r = client.post(f"/review/documents/{did}/reject", headers=H(dt), json={"reason": "Wrong patient's report"})
    assert r.status_code == 200, r.text
    with SessionLocal() as db:
        assert db.get(ClinicalElement, new).state == S_REJ
        assert db.get(ClinicalElement, hb).state == S_REJ          # was verified, now withdrawn
        assert db.get(ClinicalElement, old).state == S_VER         # back from the closed conflict
        assert db.scalar(select(Conflict).where(Conflict.element_b_id == new)).status == "resolved"


def test_recheck_closes_rh_factor_conflict_and_keeps_one_blood_group():
    pat, _ = make_user("patient")
    _, (a, b) = make_document(pat, values=(("blood_group", "O+", S_CONF), ("blood_group", "positive", S_CONF)))
    with SessionLocal() as db:
        db.add(Conflict(patient_id=pat.id, rule="R1", description="old rule", element_a_id=a, element_b_id=b))
        db.commit()
        closed = conflicts.recheck_open(db)
        db.commit()
        assert [c.element_b_id for c in closed if c.patient_id == pat.id] == [b]
        assert db.get(ClinicalElement, a).state == S_VER
        assert db.get(ClinicalElement, b).state == S_REJ and "Merged" in db.get(ClinicalElement, b).review_note


def test_conflict_list_without_consent_is_recorded_once():
    pat, _ = make_user("patient")
    phys, dt = make_user("physician", specialty="Nephrology")
    _, (a, b) = make_document(pat, specialty="Nephrology",
                              values=(("blood_group", "O+", S_CONF), ("blood_group", "B-", S_CONF)))
    with SessionLocal() as db:
        db.add(Conflict(patient_id=pat.id, rule="R1", description="x", element_a_id=a, element_b_id=b,
                        specialty="Nephrology"))
        db.commit()
    client.get("/review/conflicts", headers=H(dt))
    client.get("/review/conflicts", headers=H(dt))
    with SessionLocal() as db:
        views = db.scalars(select(LedgerEntry).where(LedgerEntry.event_type == "CONFLICT_VIEWED",
                                                     LedgerEntry.actor_id == phys.id)).all()
        assert len(views) == 1 and views[0].subject_id == pat.id


# ------------------------------------------------------------------ ledger
def test_concurrent_ledger_appends_keep_one_chain():
    errors = []

    def write():
        try:
            with SessionLocal() as db:
                ledger.append(db, "CONCURRENCY_TEST", None)
                db.commit()
        except Exception as exc:  # pragma: no cover - reported below
            errors.append(exc)
    threads = [threading.Thread(target=write) for _ in range(12)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert not errors
    with SessionLocal() as db:
        assert ledger.verify_chain(db)["valid"] is True


# ------------------------------------------------------------------ admin
def test_unblock_restores_the_previous_status():
    u, _ = make_user("patient", status=PENDING_CONTACT)
    _, at = admin_token()
    client.post(f"/admin/users/{u.id}/block", headers=H(at))
    r = client.post(f"/admin/users/{u.id}/unblock", headers=H(at))
    assert r.json()["status"] == PENDING_CONTACT


def test_admin_phone_edit_is_normalized_and_unique():
    taken, _ = make_user("patient", phone="+201555000111")
    u, _ = make_user("patient")
    _, at = admin_token()
    assert client.patch(f"/admin/users/{u.id}", headers=H(at), json={"phone": "+20 155 500 0111"}).status_code == 409
    r = client.patch(f"/admin/users/{u.id}", headers=H(at), json={"phone": "+20 155 500 0999"})
    assert r.status_code == 200 and r.json()["phone"] == "+201555000999"


# ------------------------------------------------------------------ uploads
def test_duplicate_upload_leaves_no_file_behind():
    pat, pt = make_user("patient")
    png = _png((10, 120, 30))
    folder = settings.storage_dir / "documents"
    pipeline_stub = pipeline.process_document
    pipeline.process_document = lambda _id: None  # keep it in "processing"; the reader is not under test
    try:
        assert client.post("/documents", headers=H(pt), files={"file": ("a.png", png, "image/png")}).status_code == 200
        before = len(list(folder.iterdir()))
        r = client.post("/documents", headers=H(pt), files={"file": ("a.png", png, "image/png")})
        assert r.status_code == 409
        assert len(list(folder.iterdir())) == before
    finally:
        pipeline.process_document = pipeline_stub


def test_national_id_in_arabic_digits_is_stored_in_western_digits(monkeypatch):
    u, tok = make_user("patient", status="pending_id")
    monkeypatch.setattr(pipeline, "process_identity", lambda _id: None)
    r = client.post("/identity/national-id", headers=H(tok), data={"national_id": "٢٩٩٠١٠١١٢٣٤٥٦٧"},
                    files={"file": ("id.png", _png(), "image/png")})
    assert r.status_code in (200, 409), r.text  # 409 only if the flow tests already linked this number
    if r.status_code == 200:
        assert r.json()["national_id_entered"] == "29901011234567"


def test_vlm_confidence_alone_does_not_verify(monkeypatch):
    pat, _ = make_user("patient")
    with SessionLocal() as db:
        doc = Document(patient_id=pat.id, uploaded_by=pat.id, filename="v.png", mime="image/png",
                       file_path=Upload(_png(), "image/png", "x", "v.png").store("documents"),
                       sha256=uuid.uuid4().hex, status="processing")
        db.add(doc)
        db.commit()
        did = doc.id
    monkeypatch.setattr(pipeline, "read_document", lambda images: {
        "doc_type": "lab_result", "type_confidence": 0.99, "ocr_confidence": 0.99, "specialty": "Hematology",
        "provider": "local:some-model", "text": "",
        "fields": [{"attribute": "hemoglobin", "label": "Hb", "value": "13", "unit": "g/dL", "confidence": 1.0}]})
    pipeline.recover_stuck()  # also covers recovery of uploads left in "processing"
    with SessionLocal() as db:
        doc = db.get(Document, did)
        assert doc.status == "pending_review" and [e.state for e in doc.elements] == [S_PEND]


# ------------------------------------------------------------------ authentication
def _register():
    n = uuid.uuid4().hex[:8]
    r = client.post("/auth/register", json={"full_name": "Reg Person", "email": f"reg-{n}@meditrust-test.com",
                                            "phone": f"+2012{int(n, 16) % 10**8:08d}", "password": PASSWORD,
                                            "role": "patient"})
    assert r.status_code == 200, r.text
    return r.json()


def test_verification_code_stops_after_too_many_wrong_tries():
    reg = _register()
    tok, code = reg["token"], reg["dev_code"]
    wrong = "000000" if code != "000000" else "111111"
    for _ in range(settings.max_code_attempts):
        assert client.post("/auth/verify-code", headers=H(tok), json={"code": wrong}).status_code == 400
    assert client.post("/auth/verify-code", headers=H(tok), json={"code": code}).status_code == 400


def test_resend_has_a_cooldown():
    tok = _register()["token"]
    assert client.post("/auth/resend-code", headers=H(tok)).status_code == 429


def test_codes_are_not_returned_outside_dev_mode(monkeypatch):
    monkeypatch.setattr(settings, "dev_mode", False)
    assert "dev_code" not in _register()


def test_login_locks_after_repeated_failures():
    u, _ = make_user("patient")
    for _ in range(settings.max_login_failures):
        assert client.post("/auth/login", json={"email": u.email, "password": "wrong-pass1"}).status_code == 401
    r = client.post("/auth/login", json={"email": u.email, "password": PASSWORD})
    assert r.status_code == 429


def test_password_change_ends_old_sessions_and_returns_a_new_token():
    u, old = make_user("patient")
    r = client.patch("/auth/me", headers=H(old), json={"current_password": PASSWORD, "new_password": "N3wPassword"})
    assert r.status_code == 200 and r.json()["token"]
    assert client.get("/auth/me", headers=H(old)).status_code == 401
    assert client.get("/auth/me", headers=H(r.json()["token"])).status_code == 200


def test_logout_is_stored_in_the_database():
    _, tok = make_user("patient")
    client.post("/auth/logout", headers=H(tok))
    assert client.get("/auth/me", headers=H(tok)).status_code == 401
    with SessionLocal() as db:
        assert db.scalar(select(RevokedToken).limit(1)) is not None


def test_block_ends_existing_sessions():
    u, tok = make_user("patient")
    _, at = admin_token()
    client.post(f"/admin/users/{u.id}/block", headers=H(at))
    assert client.get("/auth/me", headers=H(tok)).status_code == 403
    client.post(f"/admin/users/{u.id}/unblock", headers=H(at))
    assert client.get("/auth/me", headers=H(tok)).status_code == 401  # must log in again


def test_insecure_jwt_secret_is_refused_outside_dev_mode(monkeypatch):
    from app import config
    monkeypatch.setattr(config.settings, "dev_mode", False)
    monkeypatch.setattr(config.settings, "jwt_secret", "change-me-in-production-please-32+chars")
    with pytest.raises(RuntimeError):
        config._resolve_jwt_secret()


# ------------------------------------------------------------------ schema (PostgreSQL)
def test_creating_the_schema_again_keeps_the_data_and_the_ledger():
    """schema.create() runs at every start: it must leave existing tables, rows and the ledger head alone."""
    from app import schema
    from app.models import LedgerHead
    u, _ = make_user("patient")
    with SessionLocal() as db:
        ledger.append(db, "SCHEMA_TEST", None, u.id)
        db.commit()
        head = db.get(LedgerHead, 1).entry_hash
    schema.create()
    with SessionLocal() as db:
        assert db.get(User, u.id) is not None
        assert db.get(LedgerHead, 1).entry_hash == head
        assert ledger.verify_chain(db)["valid"]


def test_a_missing_ledger_head_restarts_from_the_newest_entry():
    from app import schema
    from app.models import LedgerHead
    with SessionLocal() as db:
        ledger.append(db, "HEAD_TEST", None, None)
        db.commit()
        newest = db.scalar(select(LedgerEntry.entry_hash).order_by(LedgerEntry.id.desc()).limit(1))
        db.delete(db.get(LedgerHead, 1))
        db.commit()
    schema.create()
    with SessionLocal() as db:
        assert db.get(LedgerHead, 1).entry_hash == newest
        assert ledger.verify_chain(db)["valid"]


def test_only_postgresql_is_accepted(tmp_path):
    env = {**os.environ, "DATABASE_URL": f"sqlite:///{tmp_path / 'x.db'}", "STORAGE_DIR": str(tmp_path / "s")}
    out = subprocess.run([sys.executable, "-c", "import app.db"], cwd=BACKEND, env=env, capture_output=True, text=True)
    assert out.returncode != 0 and "must be a PostgreSQL URL" in out.stderr
    assert not (tmp_path / "x.db").exists()
