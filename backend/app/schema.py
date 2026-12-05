"""Creates the database tables from the models, and the ledger's first row.

There are no migration files: app/models.py is the schema. create() runs when the server, the seed script or
a maintenance command starts. It makes every table that is missing and leaves existing tables as they are, so
it never changes or drops a column. After changing a column of an existing table in models.py, change the
table in PostgreSQL to match (ALTER TABLE ...).
"""
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from . import models
from .db import Base, SessionLocal, engine
from .ledger import GENESIS


def create() -> None:
    Base.metadata.create_all(engine)
    _start_ledger()


def _start_ledger() -> None:
    """The ledger's head row, which every append locks (ledger.py). Made here, once, so that two first appends
    can never both try to create it."""
    with SessionLocal() as db:
        if db.get(models.LedgerHead, 1) is not None:
            return
        last = db.scalar(select(models.LedgerEntry.entry_hash).order_by(models.LedgerEntry.id.desc()).limit(1))
        count = db.scalar(select(func.count(models.LedgerEntry.id)))
        db.add(models.LedgerHead(id=1, entry_hash=last or GENESIS, seq=count))
        try:
            db.commit()
        except IntegrityError:   # another process made it at the same moment
            db.rollback()
