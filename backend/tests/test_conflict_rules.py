"""Conflict rules R1-R3 one at a time (app/conflicts.py), including the directions and limits the end-to-end
flow does not reach."""
import uuid
from datetime import timedelta

import pytest

from app import conflicts
from app.db import SessionLocal
from app.models import ACTIVE, S_CONF, S_PEND, S_VER, ClinicalElement, Document, User, server_now
from app.security import hash_password


@pytest.fixture
def db():
    session = SessionLocal()
    yield session
    session.rollback()
    session.close()


@pytest.fixture
def patient(db):
    n = uuid.uuid4().hex[:8]
    u = User(email=f"rules-{n}@meditrust-test.com", phone=f"+2016{int(n, 16) % 10**8:08d}",
             password_hash=hash_password("Passw0rd!"), full_name="Rules Patient", role="patient", status=ACTIVE)
    db.add(u)
    db.flush()
    return u


def doc(db, patient):
    d = Document(patient_id=patient.id, uploaded_by=patient.id, filename="f", file_path="x", mime="image/png",
                 sha256=uuid.uuid4().hex, status="verified", specialty="Internal Medicine")
    db.add(d)
    db.flush()
    return d


def value(db, patient, document, attribute, text, state=S_VER, days_ago=0):
    el = ClinicalElement(patient_id=patient.id, document_id=document.id, attribute=attribute,
                         label=attribute.replace("_", " ").title(), value=text, actor_id=patient.id, state=state,
                         created_at=server_now() - timedelta(days=days_ago))
    db.add(el)
    db.flush()
    return el


def test_rules_are_listed_in_table_order():
    assert [r.code for r in conflicts.RULES] == ["R1", "R2", "R3"]


def test_r1_contradicting_single_value(db, patient):
    value(db, patient, doc(db, patient), "blood_group", "A+")
    new = value(db, patient, doc(db, patient), "blood_group", "B+")
    found = conflicts.check(db, new)
    assert [(c.rule, c.description) for c in found] == [("R1", "Blood Group: A+ on record, new document says B+")]
    assert new.state == S_CONF


def test_r1_ignores_values_waiting_for_review(db, patient):
    value(db, patient, doc(db, patient), "blood_group", "A+", state=S_PEND)
    assert conflicts.check(db, value(db, patient, doc(db, patient), "blood_group", "B+")) == []


def test_r2_allergy_arriving_after_the_medication(db, patient):
    med = value(db, patient, doc(db, patient), "medication", "Amoxicillin 500 mg")
    new = value(db, patient, doc(db, patient), "allergy", "Penicillin")
    found = conflicts.check(db, new)
    assert [(c.rule, c.description) for c in found] == [
        ("R2", "Recorded medication Amoxicillin 500 mg conflicts with new allergy: Penicillin")]
    assert med.state == S_CONF and new.state == S_CONF


def test_r2_medication_arriving_after_the_allergy(db, patient):
    value(db, patient, doc(db, patient), "allergy", "Penicillin")
    found = conflicts.check(db, value(db, patient, doc(db, patient), "medication", "Amoxicillin 500 mg"))
    assert [(c.rule, c.description) for c in found] == [
        ("R2", "Amoxicillin 500 mg conflicts with recorded allergy: Penicillin")]


def test_r2_unrelated_allergy_and_medication(db, patient):
    value(db, patient, doc(db, patient), "medication", "Metformin 500 mg")
    assert conflicts.check(db, value(db, patient, doc(db, patient), "allergy", "Penicillin")) == []
    assert conflicts.check(db, value(db, patient, doc(db, patient), "allergy", "Pollen")) == []


def test_r3_same_drug_within_90_days_from_another_document(db, patient):
    value(db, patient, doc(db, patient), "medication", "Metformin 500 mg", days_ago=30)
    found = conflicts.check(db, value(db, patient, doc(db, patient), "medication", "Metformin 850 mg"))
    assert [(c.rule, c.description) for c in found] == [
        ("R3", "Metformin recorded twice within 90 days (Metformin 500 mg and Metformin 850 mg)")]


def test_r3_limits(db, patient):
    same = doc(db, patient)
    value(db, patient, same, "medication", "Metformin 500 mg")
    value(db, patient, doc(db, patient), "medication", "Metformin 500 mg", days_ago=120)
    # The same document listing the drug twice, and a prescription from four months ago, are not overlaps.
    assert conflicts.check(db, value(db, patient, same, "medication", "Metformin 850 mg")) == []
