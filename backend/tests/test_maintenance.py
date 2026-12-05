"""Maintenance: removing clinical values whose source document is gone."""
import uuid

from sqlalchemy import select, text

from app import ledger, maintenance
from app.db import SessionLocal, engine
from app.models import ACTIVE, ClinicalElement, Conflict, Document, LedgerEntry, User
from app.security import hash_password


def _patient_with_values(db):
    n = uuid.uuid4().hex[:8]
    u = User(email=f"maint-{n}@meditrust-test.com", password_hash=hash_password("Passw0rd!"),
             full_name=f"Maint {n}", role="patient", status=ACTIVE)
    db.add(u)
    db.flush()
    docs = [Document(patient_id=u.id, uploaded_by=u.id, filename=f"{i}.pdf", file_path="x", mime="application/pdf",
                     sha256=n) for i in range(2)]
    db.add_all(docs)
    db.flush()
    els = [ClinicalElement(patient_id=u.id, document_id=d.id, attribute="blood_group", label="Blood group", value=v,
                           actor_id=u.id) for d, v in zip(docs, ["A+", "B+"], strict=True)]
    db.add_all(els)
    db.flush()
    db.add(Conflict(patient_id=u.id, rule="R1", description="A+ vs B+", element_a_id=els[0].id,
                    element_b_id=els[1].id))
    db.commit()
    return u.id, docs, els


FK = "clinical_elements_document_id_fkey"


def test_values_whose_document_is_gone_are_removed_and_ledgered(capsys):
    with SessionLocal() as db:
        pid, docs, els = _patient_with_values(db)
        gone, kept = docs[0].id, els[1].id
    # The bad state the old SQLite database had: a document row deleted without its values. PostgreSQL's
    # foreign key refuses that, so it is lifted for the delete (DDL is transactional) and put back afterwards.
    with engine.begin() as c:
        c.execute(text("SET LOCAL lock_timeout = '10s'"))
        c.execute(text(f"ALTER TABLE clinical_elements DROP CONSTRAINT {FK}"))
        c.execute(text("DELETE FROM documents WHERE id = :id"), {"id": gone})
    try:
        maintenance.remove_orphan_elements()
    finally:
        with engine.begin() as c:
            c.execute(text(f"ALTER TABLE clinical_elements ADD CONSTRAINT {FK} "
                           "FOREIGN KEY (document_id) REFERENCES documents (id)"))
    out = capsys.readouterr().out
    assert f"patient {pid}: removed #{els[0].id} blood_group=A+" in out
    assert "removed conflict" in out

    with SessionLocal() as db:
        left = db.scalars(select(ClinicalElement.id).where(ClinicalElement.patient_id == pid)).all()
        assert left == [kept]
        assert db.scalar(select(Conflict).where(Conflict.patient_id == pid)) is None
        entry = db.scalar(select(LedgerEntry).where(LedgerEntry.event_type == "DATA_REPAIR",
                                                    LedgerEntry.subject_id == pid))
        assert entry is not None and entry.actor_id is None
        assert ledger.verify_chain(db)["valid"]

    maintenance.remove_orphan_elements()
    assert "No clinical value is missing its document." in capsys.readouterr().out
