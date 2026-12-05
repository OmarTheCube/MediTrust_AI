"""Runtime settings, read from environment variables (or a .env file next to the backend)."""
import logging
import os
import secrets
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
log = logging.getLogger("meditrust.config")

# The old built-in default. Anyone who knows it can sign tokens, so it is refused.
_INSECURE_SECRETS = {"", "change-me-in-production-please-32+chars", "replace-with-a-long-random-string"}


def _load_dotenv() -> None:
    env = BASE_DIR / ".env"
    if not env.exists():
        return
    for line in env.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        os.environ.setdefault(key.strip(), val.strip().strip('"').strip("'"))


_load_dotenv()


def _flag(name: str, default: str) -> bool:
    return os.getenv(name, default).strip().lower() in ("1", "true", "yes")


class Settings:
    # PostgreSQL only (app/db.py refuses anything else).
    database_url: str = os.getenv("DATABASE_URL", "postgresql+psycopg://meditrust:meditrust@localhost:5432/meditrust")
    storage_dir: Path = Path(os.getenv("STORAGE_DIR", str(BASE_DIR / "storage")))
    jwt_secret: str = os.getenv("JWT_SECRET", "")
    jwt_minutes: int = int(os.getenv("JWT_MINUTES", "120"))
    # Confidence threshold theta from Chapter 3 (Equation 3.3), for local OCR confidences.
    confidence_threshold: float = float(os.getenv("CONFIDENCE_THRESHOLD", "0.99"))
    # Threshold for confidences that a vision-language model reports about itself. Those are not
    # calibrated, so by default (above 1.0) no VLM value is verified without a physician.
    vlm_confidence_threshold: float = float(os.getenv("VLM_CONFIDENCE_THRESHOLD", "1.01"))
    # Share of automatically verified fields that is also queued for physician audit.
    audit_sample_rate: float = float(os.getenv("AUDIT_SAMPLE_RATE", "0.05"))
    # Document reader: "tesseract" (local OCR, default), "claude", "gemini", "chatgpt",
    # "grok", "local" (e.g. LM Studio), or "mock".
    vlm_provider: str = os.getenv("VLM_PROVIDER", "tesseract").strip().lower()
    vlm_model: str = os.getenv("VLM_MODEL", "")
    vlm_model_api_key: str = os.getenv("VLM_MODEL_API_KEY", "")
    vlm_model_url: str = os.getenv("VLM_MODEL_URL", "")
    # Full path to tesseract.exe when it is not on PATH (Windows).
    tesseract_cmd: str = os.getenv("TESSERACT_CMD", "")
    # In dev mode verification codes are also printed to the console, and returned by the API when no mail
    # server is set up (SMTP_HOST empty). Off unless switched on explicitly.
    dev_mode: bool = _flag("DEV_MODE", "false")
    # Comma-separated browser origins allowed to call the API. Empty: in dev mode any localhost
    # origin (Flutter web picks a random port); otherwise none. Mobile apps do not need CORS.
    cors_origins: str = os.getenv("CORS_ORIGINS", "")
    # Brute-force limits.
    max_code_attempts: int = int(os.getenv("MAX_CODE_ATTEMPTS", "5"))
    max_login_failures: int = int(os.getenv("MAX_LOGIN_FAILURES", "5"))
    login_lock_minutes: int = int(os.getenv("LOGIN_LOCK_MINUTES", "15"))
    code_resend_seconds: int = int(os.getenv("CODE_RESEND_SECONDS", "60"))
    # Outgoing email for verification codes (app/mailer.py). Empty SMTP_HOST: no email is sent.
    # Local testing: Mailpit (SMTP_HOST=localhost, SMTP_PORT=1025, SMTP_SECURITY=none).
    smtp_host: str = os.getenv("SMTP_HOST", "").strip()
    smtp_port: int = int(os.getenv("SMTP_PORT", "587"))
    smtp_security: str = os.getenv("SMTP_SECURITY", "starttls").strip().lower()  # starttls | ssl | none
    smtp_user: str = os.getenv("SMTP_USER", "")
    smtp_password: str = os.getenv("SMTP_PASSWORD", "")
    smtp_from: str = os.getenv("SMTP_FROM", "")
    # Redis cache for physician search (app/cache.py), e.g. redis://localhost:6379/0. Empty: no cache, search
    # reads the database every time. Results are dropped whenever a write could change them, and expire after
    # SEARCH_CACHE_SECONDS in any case (slots that start in the meantime drop out of search by time alone).
    redis_url: str = os.getenv("REDIS_URL", "").strip()
    search_cache_seconds: int = int(os.getenv("SEARCH_CACHE_SECONDS", "60"))


settings = Settings()
settings.storage_dir.mkdir(parents=True, exist_ok=True)


def _resolve_jwt_secret() -> None:
    if settings.jwt_secret not in _INSECURE_SECRETS and len(settings.jwt_secret) >= 32:
        return
    if not settings.dev_mode:
        raise RuntimeError("JWT_SECRET must be set to a random string of at least 32 characters "
                           "(or set DEV_MODE=true for local development).")
    # Dev mode: a random secret kept in the storage folder, so tokens survive restarts but the
    # secret is never a value that is published in the source code.
    path = settings.storage_dir / ".jwt_secret"
    if not path.exists():
        path.write_text(secrets.token_urlsafe(48), encoding="utf-8")
    settings.jwt_secret = path.read_text(encoding="utf-8").strip()
    log.warning("JWT_SECRET is not set; using a generated development secret from %s", path)


_resolve_jwt_secret()
