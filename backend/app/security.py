"""Passwords, session tokens, the signed-in user and the role guards every endpoint uses.

- A token names the user and their token_version; bumping the version (password change, block) ends every
  session issued before. A logged-out token is kept in revoked_tokens until it would have expired.
- A guardian acting for a child or elder gets a token on the dependent's account that also names the guardian
  ("act"); current_user checks the guardian is still allowed and sets user.acting_guardian_id.
- require(*roles) builds the guard an endpoint depends on (a Factory): the right role and an active account.
"""
import uuid
from datetime import datetime, timedelta, timezone

import bcrypt
import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import delete
from sqlalchemy.orm import Session

from .config import settings
from .db import get_db
from .models import ACTIVE, BLOCKED, RevokedToken, User, server_now

_bearer = HTTPBearer(auto_error=False)


def hash_password(pw: str) -> str:
    return bcrypt.hashpw(pw.encode()[:72], bcrypt.gensalt()).decode()


def verify_password(pw: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(pw.encode()[:72], hashed.encode())
    except ValueError:
        return False


def create_token(user: User, acting_guardian: User | None = None) -> str:
    """A session for [user]. With [acting_guardian], a guardian's session on a dependent's account."""
    now = datetime.now(timezone.utc)
    payload = {
        "sub": str(user.id),
        "role": user.role,
        "ver": user.token_version or 0,
        "iat": now,
        "exp": now + timedelta(minutes=settings.jwt_minutes),
        "jti": uuid.uuid4().hex,
    }
    if acting_guardian is not None:
        payload["act"] = acting_guardian.id
        payload["act_ver"] = acting_guardian.token_version or 0
    return jwt.encode(payload, settings.jwt_secret, algorithm="HS256")


def revoke_token(db: Session, token: str) -> None:
    """Log one token out. Stored in the database, so a restart does not bring it back."""
    try:
        data = jwt.decode(token, settings.jwt_secret, algorithms=["HS256"])
    except jwt.PyJWTError:
        return
    jti = data.get("jti")
    if not jti or db.get(RevokedToken, jti):
        return
    # exp is UTC; stored as the server's local clock like every other timestamp.
    remaining = datetime.fromtimestamp(data["exp"], timezone.utc) - datetime.now(timezone.utc)
    db.execute(delete(RevokedToken).where(RevokedToken.expires_at < server_now()))
    db.add(RevokedToken(jti=jti, expires_at=server_now() + max(remaining, timedelta(0))))
    db.commit()


def _decode(creds: HTTPAuthorizationCredentials | None) -> dict:
    if creds is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Not authenticated")
    try:
        return jwt.decode(creds.credentials, settings.jwt_secret, algorithms=["HS256"])
    except jwt.ExpiredSignatureError:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Session expired, please log in again") from None
    except jwt.PyJWTError:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Invalid token") from None


def current_user(creds: HTTPAuthorizationCredentials | None = Depends(_bearer),
                 db: Session = Depends(get_db)) -> User:
    data = _decode(creds)
    if db.get(RevokedToken, data.get("jti", "")) is not None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Logged out")
    user = db.get(User, int(data["sub"]))
    if user is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "User not found")
    if user.status == BLOCKED:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "This account is blocked")
    if data.get("ver", 0) != (user.token_version or 0):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Session ended, please log in again")
    user.acting_guardian_id = None
    if data.get("act"):
        # A guardian acting for this account: they must still be an active adult and still its guardian,
        # and their own sessions must not have been ended (password change, block).
        guardian = db.get(User, int(data["act"]))
        if (guardian is None or guardian.status != ACTIVE or user.guardian_id != guardian.id
                or data.get("act_ver", 0) != (guardian.token_version or 0)):
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Your session for this person has ended")
        user.acting_guardian_id = guardian.id
    return user


def ensure_can_act(user: User) -> None:
    """Booking, messaging physicians, uploading documents and sharing records: a child's account does these
    only through the guardian (who signs in for them from their own account)."""
    if user.needs_guardian_to_act:
        raise HTTPException(status.HTTP_403_FORBIDDEN,
                            "Only your guardian can do this for you, from their own MediTrust account.")


def actor_id(user: User) -> int:
    """Who really acted: the guardian when they act for the account, otherwise the account holder."""
    return user.acting_guardian_id or user.id


def require(*roles: str, active: bool = True):
    """RBAC guard: the caller must hold one of `roles` and (by default) an active account."""
    def guard(user: User = Depends(current_user)) -> User:
        if roles and user.role not in roles:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Your role cannot perform this action")
        if active and user.status != ACTIVE:
            raise HTTPException(status.HTTP_403_FORBIDDEN,
                                "Finish account verification first (contact code and national ID)")
        return user
    return guard
