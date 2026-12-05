"""End-to-end tests of the prototype API using real Tesseract OCR on the generated sample documents.

Run from the backend folder:  pytest -q   (conftest.py points the app at the test database)
"""
import sys
import tempfile
import threading
from datetime import date, timedelta
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
_tmp = tempfile.mkdtemp(prefix="meditrust_test_")

from fastapi.testclient import TestClient  # noqa: E402

from app.config import settings  # noqa: E402
from app.db import SessionLocal  # noqa: E402
from app.main import app  # noqa: E402
from app.seed import create_admin  # noqa: E402
from tools.make_samples import main as make_samples  # noqa: E402
from app.ai.ocr import OcrUnavailable, _tess  # noqa: E402

try:
    _tess()
except OcrUnavailable as _exc:  # these tests read the sample documents with real OCR
    pytest.skip(f"Tesseract is not available: {_exc}", allow_module_level=True)

SAMPLES = make_samples(Path(_tmp) / "samples")
client = TestClient(app)
S = {}


def auth(tok):
    return {"Authorization": f"Bearer {tok}"}


def upload(path, url, tok, **form):
    with open(SAMPLES / path, "rb") as fh:
        return client.post(url, headers=auth(tok), data=form, files={"file": (path, fh, "image/png")})


def register(role, email, phone, nid_file, nid, specialty=None):
    body = {"full_name": f"Test {role.title()} {email[:4]}", "email": email, "phone": phone,
            "password": "Passw0rd!", "role": role}
    if specialty:
        body["specialty"] = specialty
    r = client.post("/auth/register", json=body)
    assert r.status_code == 200, r.text
    tok, code = r.json()["token"], r.json()["dev_code"]
    assert r.json()["user"]["status"] == "pending_contact"
    wrong = "000000" if code != "000000" else "111111"
    assert client.post("/auth/verify-code", headers=auth(tok), json={"code": wrong}).status_code == 400
    r = client.post("/auth/verify-code", headers=auth(tok), json={"code": code})
    assert r.json()["user"]["status"] == "pending_id"
    r = upload(nid_file, "/identity/national-id", tok, national_id=nid)
    assert r.status_code == 200, r.text
    return tok


def test_01_admin_and_hospital():
    db = SessionLocal()
    create_admin(db, "admin@test.local", "Admin@12345")
    db.commit()
    db.close()
    r = client.post("/auth/login", json={"email": "admin@test.local", "password": "Admin@12345"})
    S["admin"] = r.json()["token"]
    r = client.post("/admin/hospitals", headers=auth(S["admin"]),
                    json={"name": "Test Hospital", "city": "Cairo", "address": "1 St", "rooms": ["R1", "R2"]})
    assert r.status_code == 200
    S["room"] = r.json()["rooms"][0]["id"]
    # admin cannot be created through sign-up
    r = client.post("/auth/register", json={"full_name": "Bad Admin", "email": "x@y.com", "phone": "+2010999",
                                            "password": "Passw0rd!", "role": "admin"})
    assert r.status_code == 422


def test_02_patient_identity_goes_to_admin_below_threshold():
    tok = register("patient", "pat1@meditrust-test.com", "+201111111111", "id_specimen_29901011234567.png",
                   "29901011234567")
    st = client.get("/identity/status", headers=auth(tok)).json()
    chk = st["check"]
    assert chk["ocr_number"] == "29901011234567"
    assert chk["checks"]["matches_entered_number"] is True
    assert 0 < chk["confidence"] < 0.99
    assert chk["status"] == "pending_admin"          # SC-2: below 0.99 never auto-accepted
    assert st["user_status"] == "pending_id"
    # patient cannot book or upload documents before activation
    assert client.get("/documents", headers=auth(tok)).status_code == 403
    q = client.get("/admin/identity-checks", headers=auth(S["admin"])).json()
    assert any(c["id"] == chk["id"] for c in q)
    r = client.post(f"/admin/identity-checks/{chk['id']}/approve", headers=auth(S["admin"]))
    assert r.status_code == 200
    me = client.get("/auth/me", headers=auth(tok)).json()
    assert me["status"] == "active" and me["birth_date"] == "1999-01-01" and me["gender"] == "female"
    S["patient"] = tok
    S["patient_id"] = me["id"]
    # identity image preview is available to its owner and the admin only
    assert client.get(f"/files/identity/{chk['id']}", headers=auth(tok)).headers["content-type"] == "image/png"


def test_03_mismatched_id_number_is_flagged():
    tok = register("patient", "pat2@meditrust-test.com", "+201111111112", "id_specimen_29901011234567.png",
                   "30005152101234")
    chk = client.get("/identity/status", headers=auth(tok)).json()["check"]
    assert chk["checks"]["matches_entered_number"] is False and chk["status"] == "pending_admin"
    r = client.post(f"/admin/identity-checks/{chk['id']}/reject", headers=auth(S["admin"]),
                    json={"reason": "Number does not match the card"})
    assert r.json()["status"] == "rejected"
    S["patient2_rejected"] = tok


def test_04_physician_registration_and_certification():
    tok = register("physician", "doc1@meditrust-test.com", "+201222222222", "id_specimen_28807010112345.png",
                   "28807010112345", specialty="Hematology")
    chk = client.get("/identity/status", headers=auth(tok)).json()["check"]
    client.post(f"/admin/identity-checks/{chk['id']}/approve", headers=auth(S["admin"]))
    me = client.get("/auth/me", headers=auth(tok)).json()
    assert me["status"] == "active" and me["physician"]["cert_status"] == "none"
    r = upload("certificate_specimen.png", "/physicians/me/certifications", tok, title="License")
    assert r.status_code == 200
    # not searchable before approval
    assert me["id"] not in [p["id"] for p in client.get("/physicians", headers=auth(S["patient"])).json()]
    certs = client.get("/admin/certifications", headers=auth(S["admin"])).json()
    client.post(f"/admin/certifications/{certs[0]['id']}/approve", headers=auth(S["admin"]))
    assert client.get("/auth/me", headers=auth(tok)).json()["physician"]["cert_status"] == "approved"
    S["doc"] = tok
    S["doc_id"] = me["id"]


def test_05_slots_search_and_booking():
    day = (date.today() + timedelta(days=2)).isoformat()
    r = client.post("/physicians/me/slots", headers=auth(S["doc"]),
                    json={"room_id": S["room"], "date": day, "start_time": "09:00", "end_time": "11:00",
                          "duration_minutes": 30})
    assert r.json()["created"] == 4
    # overlapping creation is skipped
    r = client.post("/physicians/me/slots", headers=auth(S["doc"]),
                    json={"room_id": S["room"], "date": day, "start_time": "10:00", "end_time": "12:00",
                          "duration_minutes": 30})
    assert r.json()["created"] == 2 and r.json()["skipped_overlapping"] == 2
    res = client.get("/physicians", headers=auth(S["patient"]),
                     params={"specialty": "Hematology", "city": "Cairo", "date": day}).json()
    mine = [p for p in res if p["id"] == S["doc_id"]]
    assert len(mine) == 1 and mine[0]["next_free_slot"] is not None
    assert S["doc_id"] not in [p["id"] for p in client.get("/physicians", headers=auth(S["patient"]),
                                                           params={"city": "Luxor"}).json()]
    slots = client.get(f"/physicians/{S['doc_id']}/slots", headers=auth(S["patient"])).json()
    S["slots"] = [s["id"] for s in slots]
    r = client.post("/appointments", headers=auth(S["patient"]), json={"slot_id": S["slots"][0], "reason": "Check-up"})
    assert r.status_code == 200 and r.json()["status"] == "requested"
    S["appt"] = r.json()["id"]
    # the same slot cannot be booked twice (SC-8)
    r = client.post("/appointments", headers=auth(S["patient"]), json={"slot_id": S["slots"][0]})
    assert r.status_code == 409


def test_06_concurrent_hold_only_one_wins():
    from app.scheduling import hold_slot as _hold
    sid = S["slots"][3]
    wins = []

    def attempt():
        db = SessionLocal()
        try:
            ok = _hold(db, sid)
            db.commit()
            wins.append(ok)
        except Exception:
            db.rollback()
            wins.append(False)
        finally:
            db.close()
    threads = [threading.Thread(target=attempt) for _ in range(20)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sum(wins) == 1
    db = SessionLocal()
    from app.models import Slot
    db.get(Slot, sid).state = "free"
    db.commit()
    db.close()


def test_07_document_pipeline_and_physician_review():
    r = upload("lab_cbc_bloodgroup_A.png", "/documents", S["patient"])
    assert r.status_code == 200
    doc = client.get(f"/documents/{r.json()['id']}", headers=auth(S["patient"])).json()
    assert doc["doc_type"] == "lab_result" and doc["specialty"] == "Hematology"
    assert doc["status"] == "pending_review"
    attrs = {e["attribute"]: e for e in doc["elements"]}
    assert attrs["hemoglobin"]["value"] == "13.8" and attrs["blood_group"]["value"] == "A+"
    assert attrs["blood_group"]["is_critical"] is True
    assert all(e["state"] == "S_PEND" for e in doc["elements"])          # SC-1
    assert all(e["provenance"]["source_type"] == "VLM_Ingested_Doc" for e in doc["elements"])  # SC-6
    S["doc_cbc"] = doc["id"]
    # duplicate upload refused
    assert upload("lab_cbc_bloodgroup_A.png", "/documents", S["patient"]).status_code == 409
    queue = client.get("/review/queue", headers=auth(S["doc"])).json()
    assert [d["id"] for d in queue] == [doc["id"]]
    rv = client.get(f"/review/documents/{doc['id']}", headers=auth(S["doc"])).json()
    for e in rv["elements"]:
        if e["attribute"] == "wbc":
            r = client.post(f"/review/elements/{e['id']}", headers=auth(S["doc"]),
                            json={"action": "edit", "value": "6.5", "reason": "Checked against the image"})
            assert r.json()["provenance"]["source_type"] == "Physician_Corrected_Value"
        else:
            client.post(f"/review/elements/{e['id']}", headers=auth(S["doc"]), json={"action": "confirm"})
    doc = client.get(f"/documents/{doc['id']}", headers=auth(S["patient"])).json()
    assert doc["status"] == "verified"
    prof = client.get("/patients/me/profile", headers=auth(S["patient"])).json()
    assert {e["attribute"] for e in prof["verified"]} >= {"hemoglobin", "blood_group"}
    assert client.get(f"/files/document/{doc['id']}", headers=auth(S["doc"])).status_code == 200


def test_08_conflict_detected_and_resolved():
    r = upload("lab_bloodgroup_O.png", "/documents", S["patient"])
    did = r.json()["id"]
    rv = client.get(f"/review/documents/{did}", headers=auth(S["doc"])).json()
    bg = [e for e in rv["elements"] if e["attribute"] == "blood_group"][0]
    assert bg["value"] == "O+"
    client.post(f"/review/elements/{bg['id']}", headers=auth(S["doc"]), json={"action": "confirm"})
    doc = client.get(f"/documents/{did}", headers=auth(S["patient"])).json()
    assert doc["status"] == "conflict"
    prof = client.get("/patients/me/profile", headers=auth(S["patient"])).json()
    assert len(prof["conflicts"]) == 1 and prof["conflicts"][0]["rule"] == "R1"        # SC-5
    cid = prof["conflicts"][0]["id"]
    r = client.post(f"/review/conflicts/{cid}/resolve", headers=auth(S["doc"]),
                    json={"resolution": "keep_both", "note": "x"})
    assert r.status_code == 422
    r = client.post(f"/review/conflicts/{cid}/resolve", headers=auth(S["doc"]),
                    json={"resolution": "keep_a", "note": "New blood grouping test confirmed A+"})
    assert r.json()["status"] == "resolved"
    prof = client.get("/patients/me/profile", headers=auth(S["patient"])).json()
    bgs = [e["value"] for e in prof["verified"] if e["attribute"] == "blood_group"]
    assert bgs == ["A+"] and prof["conflicts"] == []


def test_09_non_medical_document_rejected():
    r = upload("not_medical_receipt.png", "/documents", S["patient"])
    doc = client.get(f"/documents/{r.json()['id']}", headers=auth(S["patient"])).json()
    assert doc["status"] == "rejected" and doc["doc_type"] == "other" and doc["elements"] == []


def test_10_auto_verification_above_threshold(monkeypatch):
    monkeypatch.setattr(settings, "confidence_threshold", 0.90)
    r = upload("lab_lipid.png", "/documents", S["patient"])
    doc = client.get(f"/documents/{r.json()['id']}", headers=auth(S["patient"])).json()
    assert doc["specialty"] == "Cardiology"
    auto = [e for e in doc["elements"] if e["state"] == "S_VER"]
    assert auto and all(not e["is_critical"] for e in auto)


def test_11_critical_fields_never_auto_verified(monkeypatch):
    monkeypatch.setattr(settings, "confidence_threshold", 0.10)
    r = upload("prescription_amoxicillin.png", "/documents", S["patient"])
    doc = client.get(f"/documents/{r.json()['id']}", headers=auth(S["patient"])).json()
    meds = [e for e in doc["elements"] if e["attribute"] == "medication"]
    assert meds and all(e["state"] == "S_PEND" for e in meds)
    assert any(e["state"] == "S_VER" for e in doc["elements"] if e["attribute"] == "condition")


def test_12_consent_lifecycle_and_access():
    pid = S["patient_id"]
    assert client.get(f"/patients/{pid}/profile", headers=auth(S["doc"])).status_code == 200   # appointment consent
    # Administrators never see clinical data.
    assert client.get(f"/patients/{pid}/profile", headers=auth(S["admin"])).status_code == 403
    a = client.post(f"/appointments/{S['appt']}/complete", headers=auth(S["doc"]))
    assert a.status_code == 409                                    # must be accepted first
    client.post(f"/appointments/{S['appt']}/accept", headers=auth(S["doc"]))
    r = client.post(f"/appointments/{S['appt']}/rating", headers=auth(S["patient"]), json={"stars": 5})
    assert r.status_code == 409                                    # not completed yet
    client.post(f"/appointments/{S['appt']}/complete", headers=auth(S["doc"]))
    assert client.get(f"/patients/{pid}/profile", headers=auth(S["doc"])).status_code == 403   # consent ended
    r = client.post(f"/appointments/{S['appt']}/rating", headers=auth(S["patient"]),
                    json={"stars": 5, "comment": "Very clear"})
    assert r.json()["rating"]["stars"] == 5
    card = client.get(f"/physicians/{S['doc_id']}", headers=auth(S["patient"])).json()
    assert card["rating"] == {"average": 5.0, "count": 1}
    # explicit consent and revocation
    c = client.post("/consents", headers=auth(S["patient"]), json={"physician_id": S["doc_id"]}).json()
    assert client.get(f"/patients/{pid}/profile", headers=auth(S["doc"])).status_code == 200
    client.delete(f"/consents/{c['id']}", headers=auth(S["patient"]))
    assert client.get(f"/patients/{pid}/profile", headers=auth(S["doc"])).status_code == 403


def test_13_cancel_and_reschedule_free_slots():
    r = client.post("/appointments", headers=auth(S["patient"]), json={"slot_id": S["slots"][1]})
    aid = r.json()["id"]
    r = client.post(f"/appointments/{aid}/reschedule", headers=auth(S["patient"]), json={"slot_id": S["slots"][2]})
    assert r.json()["slot"]["id"] == S["slots"][2]
    free = [s["id"] for s in client.get(f"/physicians/{S['doc_id']}/slots", headers=auth(S["patient"])).json()]
    assert S["slots"][1] in free and S["slots"][2] not in free
    client.post(f"/appointments/{aid}/reject", headers=auth(S["doc"]), json={"note": "Away that day"})
    free = [s["id"] for s in client.get(f"/physicians/{S['doc_id']}/slots", headers=auth(S["patient"])).json()]
    assert S["slots"][2] in free


def test_14_block_and_ledger():
    users = client.get("/admin/users", headers=auth(S["admin"]), params={"q": "pat2"}).json()
    uid = users[0]["id"]
    client.post(f"/admin/users/{uid}/block", headers=auth(S["admin"]))
    assert client.get("/auth/me", headers=auth(S["patient2_rejected"])).status_code == 403
    v = client.get("/admin/ledger/verify", headers=auth(S["admin"])).json()
    assert v["valid"] is True and v["checked"] > 20
    hist = client.get("/ledger/me", headers=auth(S["patient"])).json()
    assert any(h["event_type"] == "PROFILE_VIEWED" for h in hist)
    stats = client.get("/admin/stats", headers=auth(S["admin"])).json()
    assert stats["users_by_role"]["patient"] >= 2   # other test modules share the database


def test_15_conflict_rules_r2_r3_unit():
    from app import conflicts
    from app.models import ClinicalElement, Document, S_CONF, S_VER
    db = SessionLocal()
    pid = S["patient_id"]
    d1 = Document(patient_id=pid, uploaded_by=pid, filename="a", file_path="x", mime="image/png", sha256="1",
                  status="verified", specialty="Cardiology")
    d2 = Document(patient_id=pid, uploaded_by=pid, filename="b", file_path="x", mime="image/png", sha256="2",
                  status="verified", specialty="Internal Medicine")
    db.add_all([d1, d2])
    db.flush()
    allergy = ClinicalElement(patient_id=pid, document_id=d1.id, attribute="allergy", label="Allergy",
                              value="Penicillin", actor_id=pid, state=S_VER)
    med = ClinicalElement(patient_id=pid, document_id=d2.id, attribute="medication", label="Medication",
                          value="Augmentin 1 g", actor_id=pid, state=S_VER)
    db.add_all([allergy, med])
    db.flush()
    found = conflicts.check(db, med)
    assert [c.rule for c in found] == ["R2"] and med.state == S_CONF and allergy.state == S_CONF
    med2 = ClinicalElement(patient_id=pid, document_id=d1.id, attribute="medication", label="Medication",
                           value="Augmentin 375 mg", actor_id=pid, state=S_VER)
    db.add(med2)
    db.flush()
    rules = sorted(c.rule for c in conflicts.check(db, med2))
    assert rules == ["R2", "R3"]
    db.rollback()
    db.close()
