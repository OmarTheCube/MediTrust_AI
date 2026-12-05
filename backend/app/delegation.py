"""Guardians acting for a dependent (a child or an elder).

A guardian's app asks for a delegated token (POST /guardian/dependents/{id}/session): it signs in as the
dependent, with the guardian named in the token ("act"). Every existing patient endpoint then works on the
dependent's account, and:

- security.current_user checks that the guardian is still active and still linked to the dependent, and
  sets user.acting_guardian_id, which is what lets a child's account book, message or upload;
- this module's middleware notes the pair for the whole request, so every ledger entry written by the
  dependent's account is recorded with the guardian as actor (ledger.append), and records such as
  documents, appointments and messages store who really acted.
"""
from contextvars import ContextVar
from dataclasses import dataclass

import jwt

from .config import settings


@dataclass(frozen=True)
class Delegation:
    dependent_id: int
    guardian_id: int


_current: ContextVar[Delegation | None] = ContextVar("meditrust_delegation", default=None)


def current() -> Delegation | None:
    return _current.get()


def from_token(token: str | None) -> Delegation | None:
    """The delegation a signed token carries. Authorization itself is checked in security.current_user."""
    if not token:
        return None
    try:
        data = jwt.decode(token, settings.jwt_secret, algorithms=["HS256"])
    except jwt.PyJWTError:
        return None
    act = data.get("act")
    return Delegation(int(data["sub"]), int(act)) if act else None


class DelegationMiddleware:
    """Pure ASGI middleware: the context variable it sets is copied into the worker threads that run the
    (synchronous) endpoints, so ledger.append can read it."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        token = None
        if scope["type"] == "http":
            for key, value in scope.get("headers", []):
                if key == b"authorization" and value[:7].lower() == b"bearer ":
                    token = value[7:].decode("latin-1").strip()
        reset = _current.set(from_token(token))
        try:
            await self.app(scope, receive, send)
        finally:
            _current.reset(reset)
