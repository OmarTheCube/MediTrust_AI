"""Hash-chained, append-only consent ledger (Chapter 3, Section 3.4.6)."""
import hashlib
import json
from typing import Iterator

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from . import delegation
from .models import LedgerEntry, LedgerHead, server_now

GENESIS = "0" * 64


def _digest(prev_hash: str, event_type: str, actor_id, subject_id, details: dict, created: str) -> str:
    body = json.dumps(
        {"prev": prev_hash, "type": event_type, "actor": actor_id, "subject": subject_id,
         "details": details, "at": created},
        sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256(body.encode()).hexdigest()


def _lock_head(db: Session) -> LedgerHead:
    """Take the ledger lock for the rest of the transaction and return the head row.

    The UPDATE is what serializes writers: PostgreSQL holds the row lock until this transaction commits or
    rolls back, so the next writer waits and then reads the new head."""
    res = db.execute(update(LedgerHead).where(LedgerHead.id == 1).values(seq=LedgerHead.seq + 1))
    if res.rowcount == 0:
        # No head row (schema.create() makes it at startup; this covers a session opened before that).
        last = db.scalar(select(LedgerEntry).order_by(LedgerEntry.id.desc()).limit(1))
        head = LedgerHead(id=1, entry_hash=last.entry_hash if last else GENESIS, seq=1)
        db.add(head)
        db.flush()
        return head
    return db.get(LedgerHead, 1, populate_existing=True)


def append(db: Session, event_type: str, actor_id: int | None, subject_id: int | None = None,
           **details) -> LedgerEntry:
    acting = delegation.current()
    if acting is not None and actor_id == acting.dependent_id:
        # A guardian acting for a dependent: the guardian is who acted.
        actor_id = acting.guardian_id
        details = {**details, "on_behalf_of": acting.dependent_id}
    head = _lock_head(db)
    prev = head.entry_hash
    now = server_now()
    entry = LedgerEntry(event_type=event_type, actor_id=actor_id, subject_id=subject_id,
                        details=details, prev_hash=prev, created_at=now,
                        entry_hash=_digest(prev, event_type, actor_id, subject_id, details, now.isoformat()))
    db.add(entry)
    head.entry_hash = entry.entry_hash
    db.flush()
    return entry


def entries(db: Session) -> Iterator[LedgerEntry]:
    """Iterator over the whole ledger, oldest first. Rows are fetched in batches, so checking a long ledger
    never holds all of it in memory."""
    yield from db.scalars(select(LedgerEntry).order_by(LedgerEntry.id).execution_options(yield_per=500))


def verify_chain(db: Session) -> dict:
    prev = GENESIS
    count = 0
    for e in entries(db):
        expected = _digest(prev, e.event_type, e.actor_id, e.subject_id, e.details, e.created_at.isoformat())
        if e.prev_hash != prev or e.entry_hash != expected:
            return {"valid": False, "broken_at": e.id, "checked": count}
        prev = e.entry_hash
        count += 1
    head = db.get(LedgerHead, 1)
    if head is not None and head.entry_hash != prev:
        # The newest entries were deleted: the chain that is left is intact but shorter than recorded.
        return {"valid": False, "broken_at": None, "checked": count, "reason": "entries missing after the last one"}
    return {"valid": True, "checked": count, "head": prev}
