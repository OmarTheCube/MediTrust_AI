"""Blood group parsing, merging and conflict rule R1. No OCR or network needed.

Regression: a report with "Blood Group: O +" and "Rh factor: positive" was read as two blood_group
values ("O+" and "positive"), and R1 flagged them as a contradiction.
"""
import pytest

from app import conflicts
from app.ai import catalog as C
from app.ai import reader, rules_reader
from app.ai.ocr import Line
from app.db import SessionLocal
from app.models import S_VER, ClinicalElement, Document, User


@pytest.mark.parametrize("text, expected", [
    ("O+", ("O", "+")),
    ("O +", ("O", "+")),
    ("O positive", ("O", "+")),
    ("o Rh-positive", ("O", "+")),
    ("AB Rh(D) negative", ("AB", "-")),
    ("A -ve", ("A", "-")),
    ("B", ("B", None)),
    ("positive", (None, "+")),
    ("Rh factor: positive", (None, "+")),
    ("Rh-negative", (None, "-")),
    ("+", (None, "+")),
    ("unknown", (None, None)),
])
def test_parse_blood_group(text, expected):
    assert C.parse_blood_group(text) == expected


@pytest.mark.parametrize("a, b, conflict", [
    ("O+", "positive", False),          # the reported bug
    ("O+", "Rh positive", False),
    ("O+", "O positive", False),
    ("O", "Rh+", False),
    ("O+", "O", False),
    ("O+", "A+", True),
    ("O+", "negative", True),
    ("O+", "O-", True),
    ("O+", "unknown", True),            # unreadable: a physician decides
])
def test_blood_groups_conflict(a, b, conflict):
    assert C.blood_groups_conflict(a, b) is conflict
    assert C.blood_groups_conflict(b, a) is conflict


def test_vlm_output_with_separate_rh_field_is_merged():
    # Exactly what the local model returned for lab_bloodgroup_O.png.
    raw = {"doc_type": "lab_result", "type_confidence": 0.97, "specialty": "Hematology", "fields": [
        {"attribute": "blood_group", "label": "Blood Group:", "value": "O+", "confidence": 0.95},
        {"attribute": "blood_group", "label": "Rh factor:", "value": "positive", "confidence": 0.92},
        {"attribute": "hemoglobin", "label": "Hb", "value": "13.1", "unit": "g/dL", "confidence": 0.9},
    ]}
    fields = reader._normalize(raw, "local")["fields"]
    bg = [f for f in fields if f["attribute"] == "blood_group"]
    assert len(bg) == 1 and bg[0]["value"] == "O+" and bg[0]["confidence"] == 0.92
    assert [f["attribute"] for f in fields] == ["blood_group", "hemoglobin"]


def test_contradiction_inside_one_document_is_kept():
    fields = [{"attribute": "blood_group", "label": "x", "value": "O+", "confidence": 0.9},
              {"attribute": "blood_group", "label": "y", "value": "negative", "confidence": 0.9}]
    assert C.merge_blood_group_fields(fields) == fields


def _read(lines):
    # A short header so the classifier accepts the page as a laboratory result.
    header = ["NILE LABORATORY - test results", "Specimen: Blood   Reported: 2026-11-23"]
    return [f for f in rules_reader.read([Line(t, 0.93) for t in header + lines])["fields"]
            if f["attribute"] == "blood_group"]


def test_tesseract_reader_merges_rh_line():
    bg = _read(["ALEX BLOOD BANK LABORATORY", "Blood Group: O +", "Rh factor: positive"])
    assert [f["value"] for f in bg] == ["O+"]


def test_tesseract_reader_abo_and_rh_on_separate_lines():
    bg = _read(["Laboratory report", "Blood Group: B", "Rh: Negative"])
    assert [f["value"] for f in bg] == ["B-"]


def test_tesseract_reader_unchanged_for_combined_line():
    bg = _read(["Laboratory report", "Blood Group: A +"])
    assert [f["value"] for f in bg] == ["A+"]


@pytest.fixture
def db():
    """A session on the test database whose changes are rolled back afterwards."""
    with SessionLocal() as s:
        yield s
        s.rollback()


def _element(db, patient, value):
    doc = Document(patient_id=patient.id, uploaded_by=patient.id, filename="f", file_path="x", mime="image/png",
                   sha256=value, status="verified", specialty="Hematology")
    db.add(doc)
    db.flush()
    el = ClinicalElement(patient_id=patient.id, document_id=doc.id, attribute="blood_group", label="Blood group",
                         value=value, actor_id=patient.id, state=S_VER, is_critical=True)
    db.add(el)
    db.flush()
    return el


@pytest.fixture
def patient(db):
    u = User(email="p@test.local", phone="+20100", password_hash="x", full_name="P", role="patient")
    db.add(u)
    db.flush()
    return u


def test_r1_ignores_matching_rh_factor(db, patient):
    _element(db, patient, "O+")
    assert conflicts.check(db, _element(db, patient, "positive")) == []


def test_r1_still_flags_different_group(db, patient):
    _element(db, patient, "O+")
    assert [c.rule for c in conflicts.check(db, _element(db, patient, "A+"))] == ["R1"]
