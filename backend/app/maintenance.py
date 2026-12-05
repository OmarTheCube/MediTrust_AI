"""Maintenance commands for an existing database.

  python -m app.maintenance recheck-conflicts   # close conflicts the current rules no longer raise
  python -m app.maintenance verify-ledger       # check the audit hash chain
  python -m app.maintenance verify-chats        # check that no chat transcript was edited
  python -m app.maintenance remove-orphan-elements  # delete clinical values whose document is gone

Back up the database (pg_dump meditrust) before running a command that changes data.

Design: Command pattern. Each command is a function registered under its name with @command; main() looks
the name up and runs it. A new command is one decorated function.
"""
import argparse
import sys
from typing import Callable

from sqlalchemy import or_, select

from . import chatlog, conflicts, ledger, schema
from .db import SessionLocal
from .models import ClinicalElement, Conflict, Document

COMMANDS: dict[str, Callable[[], None]] = {}


def command(name: str):
    """Register a maintenance command under `name`."""
    def register(fn: Callable[[], None]) -> Callable[[], None]:
        COMMANDS[name] = fn
        return fn
    return register


@command("recheck-conflicts")
def recheck_conflicts() -> None:
    db = SessionLocal()
    try:
        closed = conflicts.recheck_open(db)
        db.commit()
        if not closed:
            print("No open conflict needs closing.")
        for c in closed:
            print(f"closed conflict #{c.id} ({c.rule}) for patient {c.patient_id}: {c.description}")
    finally:
        db.close()


@command("verify-ledger")
def verify_ledger() -> None:
    db = SessionLocal()
    try:
        print(ledger.verify_chain(db))
    finally:
        db.close()


@command("verify-chats")
def verify_chats() -> None:
    count, problems = chatlog.verify_all()
    for p in problems:
        print("BROKEN", p)
    print(f"{count} transcript(s) checked, {len(problems)} broken.")
    if problems:
        sys.exit(1)


@command("remove-orphan-elements")
def remove_orphan_elements() -> None:
    """Delete clinical values whose source document no longer exists (they can no longer be traced to
    evidence), with any conflict raised on them. Each patient's removal is written to the ledger."""
    db = SessionLocal()
    try:
        orphans = db.scalars(select(ClinicalElement)
                             .where(~ClinicalElement.document_id.in_(select(Document.id)))
                             .order_by(ClinicalElement.patient_id, ClinicalElement.id)).all()
        if not orphans:
            print("No clinical value is missing its document.")
            return
        ids = [e.id for e in orphans]
        stale = db.scalars(select(Conflict).where(or_(Conflict.element_a_id.in_(ids),
                                                      Conflict.element_b_id.in_(ids)))).all()
        by_patient: dict[int, list[ClinicalElement]] = {}
        for e in orphans:
            by_patient.setdefault(e.patient_id, []).append(e)
        for patient_id, items in by_patient.items():
            ledger.append(db, "DATA_REPAIR", None, patient_id, action="removed values whose document is missing",
                          elements=[{"id": e.id, "document_id": e.document_id, "attribute": e.attribute,
                                     "value": e.value, "unit": e.unit} for e in items],
                          conflicts=[c.id for c in stale if c.patient_id == patient_id])
            for e in items:
                print(f"patient {patient_id}: removed #{e.id} {e.attribute}={e.value} "
                      f"(document {e.document_id} is gone)")
        for c in stale:
            db.delete(c)
            print(f"removed conflict #{c.id} raised on those values")
        db.flush()
        for e in orphans:
            db.delete(e)
        db.commit()
    finally:
        db.close()


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("command", choices=list(COMMANDS))
    args = ap.parse_args()
    schema.create()
    COMMANDS[args.command]()


if __name__ == "__main__":
    main()
