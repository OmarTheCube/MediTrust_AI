"""Outgoing email over SMTP (verification codes).

Configured with SMTP_* in .env. Works with a local catcher such as Mailpit for development, or with a real
mailbox (for example Gmail with an app password). Without SMTP_HOST nothing is sent and the code is only
available through dev mode.

Mail is sent on a background thread, so a slow or unreachable mail server never holds up a request. A
failure is logged; the user can ask for a new code.
"""
import logging
import smtplib
import ssl
import threading
from email.message import EmailMessage

from .config import settings

log = logging.getLogger("meditrust.mail")
TIMEOUT = 20


def configured() -> bool:
    return bool(settings.smtp_host)


def _sender() -> str:
    return settings.smtp_from or settings.smtp_user or "MediTrust <no-reply@meditrust.local>"


def send_now(to: str, subject: str, body: str) -> None:
    """Send one plain-text email. Raises on failure (send() is the fire-and-forget version)."""
    msg = EmailMessage()
    msg["From"], msg["To"], msg["Subject"] = _sender(), to, subject
    msg.set_content(body)
    security = settings.smtp_security
    if security == "ssl":
        server = smtplib.SMTP_SSL(settings.smtp_host, settings.smtp_port, timeout=TIMEOUT,
                                  context=ssl.create_default_context())
    else:
        server = smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=TIMEOUT)
    with server:
        if security == "starttls":
            server.starttls(context=ssl.create_default_context())
        if settings.smtp_user:
            server.login(settings.smtp_user, settings.smtp_password)
        server.send_message(msg)


def _send_logged(to: str, subject: str, body: str) -> None:
    try:
        send_now(to, subject, body)
        log.info("email sent to %s: %s", to, subject)
    except (OSError, smtplib.SMTPException) as exc:
        log.warning("email to %s failed: %s", to, exc)


def send(to: str, subject: str, body: str) -> bool:
    """Queue an email. False when no mail server is configured."""
    if not configured():
        return False
    threading.Thread(target=_send_logged, args=(to, subject, body), name="mail", daemon=True).start()
    return True
