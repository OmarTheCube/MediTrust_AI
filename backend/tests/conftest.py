"""Point every test at the PostgreSQL test database and a throwaway storage folder before any test module
imports the app, and start each run with empty tables.

Without this, the first module to import `app` would read backend/.env and open the real database.
Environment variables set here win over .env, because the .env loader never overrides them.

The test database is TEST_DATABASE_URL, by default the meditrust_test database next to the real one. Its
tables are dropped and made again at the start of every run, so its name must end in "_test".
"""
import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

TEST_DATABASE_URL = os.getenv("TEST_DATABASE_URL",
                              "postgresql+psycopg://meditrust:meditrust@localhost:5432/meditrust_test")
_tmp = tempfile.mkdtemp(prefix="meditrust_test_")
os.environ["DATABASE_URL"] = TEST_DATABASE_URL
os.environ["STORAGE_DIR"] = f"{_tmp}/storage"
os.environ["CONFIDENCE_THRESHOLD"] = "0.99"
os.environ["AUDIT_SAMPLE_RATE"] = "0"
os.environ["VLM_PROVIDER"] = "tesseract"
os.environ["DEV_MODE"] = "true"            # the flow tests read the verification code from the API
os.environ["JWT_SECRET"] = "test-secret-" + "x" * 40
os.environ["CORS_ORIGINS"] = ""
os.environ["SMTP_HOST"] = ""             # never send real mail from tests, whatever .env says (mailer tests patch it)
os.environ["REDIS_URL"] = ""             # never touch the developer's Redis (cache tests use an in-memory fake)

from sqlalchemy.engine import make_url  # noqa: E402

if not (make_url(TEST_DATABASE_URL).database or "").endswith("_test"):
    raise RuntimeError(f"The test database's name must end in _test (its tables are dropped): {TEST_DATABASE_URL}")

from app import schema  # noqa: E402
from app.db import Base, engine  # noqa: E402

Base.metadata.drop_all(engine)
schema.create()
