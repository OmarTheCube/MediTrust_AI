"""The PostgreSQL connection: one engine (connection pool) and one session factory for the whole process."""
from sqlalchemy import create_engine
from sqlalchemy.orm import DeclarativeBase, sessionmaker

from .config import settings

if not settings.database_url.startswith("postgresql"):
    raise RuntimeError("DATABASE_URL must be a PostgreSQL URL, for example "
                       "postgresql+psycopg://meditrust:meditrust@localhost:5432/meditrust")

engine = create_engine(settings.database_url, pool_pre_ping=True)
SessionLocal = sessionmaker(bind=engine, autoflush=False, expire_on_commit=False)


class Base(DeclarativeBase):
    pass


# Registers the session hooks that drop cached physician search results after relevant writes. Imported here so
# that every session (API, background threads, maintenance commands) has them.
from . import cache  # noqa: E402,F401


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
