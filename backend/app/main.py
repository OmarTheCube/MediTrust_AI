"""MediTrust AI prototype API.

Run:  uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
Docs: http://localhost:8000/docs
"""
import logging
import threading
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from . import pipeline, schema
from .config import settings
from .delegation import DelegationMiddleware
from .errors import DomainError
from .routers import admin, appointments, assistant, auth, guardian, messages, physicians, records, reports

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

schema.create()


@asynccontextmanager
async def lifespan(_: FastAPI):
    # Uploads that were still being read when the server stopped are read again, off the request path.
    threading.Thread(target=pipeline.recover_stuck, name="recover-stuck", daemon=True).start()
    yield


app = FastAPI(title="MediTrust AI API", version="0.2.0", lifespan=lifespan,
              description="Prototype backend: identity, documents with OCR/VLM verification, "
                          "physician review, conflicts, consent, appointments, admin.")

app.add_middleware(DelegationMiddleware)

# Browsers only. The API uses bearer tokens, never cookies, so credentials stay off.
_origins = [o.strip() for o in settings.cors_origins.split(",") if o.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_origins,
    # Flutter web in development runs on a random localhost port.
    allow_origin_regex=r"https?://(localhost|127\.0\.0\.1)(:\d+)?" if settings.dev_mode and not _origins else None,
    allow_credentials=False, allow_methods=["*"], allow_headers=["*"])

for r in (auth.router, physicians.router, appointments.router, records.router, admin.router, assistant.router,
          messages.router, guardian.router, reports.router):
    app.include_router(r)


@app.exception_handler(DomainError)
async def domain_error(_: Request, exc: DomainError):
    """A rule a domain module refused (errors.py), including status changes the lifecycle does not allow."""
    return JSONResponse(status_code=exc.status, content={"detail": exc.message})


@app.get("/health")
def health():
    from .ai.ocr import OcrUnavailable, _tess
    try:
        _tess()
        ocr = "tesseract available"
    except OcrUnavailable as exc:
        ocr = str(exc)
    from . import cache, mailer
    return {"status": "ok", "reader": settings.vlm_provider, "ocr": ocr,
            "email": f"SMTP {settings.smtp_host}:{settings.smtp_port}" if mailer.configured() else "not configured",
            "search_cache": cache.status(),
            "confidence_threshold": settings.confidence_threshold,
            "vlm_confidence_threshold": settings.vlm_confidence_threshold, "dev_mode": settings.dev_mode}
