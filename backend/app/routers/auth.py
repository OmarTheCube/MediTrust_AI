"""Sign-up, codes, signing in, the account's own details, and the national ID steps.

The rules live in accounts.py and credentials.py; these endpoints read the request, call them, commit and
answer.
"""
from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, UploadFile
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import accounts, credentials, pipeline
from ..db import get_db
from ..models import ADULT, PATIENT, IdentityCheck, User
from ..security import create_token, current_user, revoke_token
from ..serializers import identity_out, user_out
from ..storage import read_upload

router = APIRouter(tags=["auth"])


class RegisterIn(BaseModel):
    # adult (18+): a phone number, then the code sent to their email, then the national ID. child / elder: a
    # guardian's (or caregiver's) email instead; the code goes to that person, and entering it activates the account.
    # An elder may leave guardian_email out: the code then goes to their own email.
    account_type: str = Field(default=ADULT, pattern="^(adult|child|elder)$")
    full_name: str = Field(min_length=3, max_length=120)
    email: EmailStr
    phone: str | None = Field(default=None, max_length=20)
    guardian_email: EmailStr | None = None
    password: str = Field(min_length=8, max_length=72)
    role: str = Field(default=PATIENT, pattern="^(patient|physician)$")
    specialty: str | None = None


class LoginIn(BaseModel):
    email: str = Field(min_length=3, max_length=255)
    password: str


class CodeIn(BaseModel):
    code: str = Field(min_length=4, max_length=8)


class AccountUpdateIn(BaseModel):
    current_password: str
    full_name: str | None = Field(default=None, min_length=3, max_length=120)
    email: EmailStr | None = None
    phone: str | None = Field(default=None, min_length=8, max_length=20)
    new_password: str | None = Field(default=None, min_length=8, max_length=72)


@router.post("/auth/register")
def register(body: RegisterIn, db: Session = Depends(get_db)):
    user, code = accounts.register(db, **body.model_dump())
    db.commit()
    db.refresh(user)
    return accounts.with_dev_code({"token": create_token(user), "user": user_out(user, db),
                                   "message": accounts.code_sent_to(user)}, code)


@router.post("/auth/verify-code")
def verify_code(body: CodeIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    accounts.verify_contact(db, user, body.code)
    db.commit()
    return {"user": user_out(user, db)}


@router.post("/auth/resend-code")
def resend_code(user: User = Depends(current_user), db: Session = Depends(get_db)):
    code = accounts.resend_contact_code(db, user)
    db.commit()
    message = (f"A new code was sent to {user.guardian_email}." if user.codes_to_guardian
               else "A new code was sent.")
    return accounts.with_dev_code({"message": message}, code)


@router.post("/auth/login")
def login(body: LoginIn, db: Session = Depends(get_db)):
    user = accounts.login(db, body.email, body.password)
    db.commit()
    return {"token": create_token(user), "user": user_out(user, db)}


@router.post("/auth/logout")
def logout(creds: HTTPAuthorizationCredentials = Depends(HTTPBearer()), db: Session = Depends(get_db)):
    revoke_token(db, creds.credentials)
    return {"ok": True}


@router.get("/auth/me")
def me(user: User = Depends(current_user), db: Session = Depends(get_db)):
    return user_out(user, db)


@router.patch("/auth/me")
def update_me(body: AccountUpdateIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    """Account details only. Medical data can change only through verified documents. A new email waits for
    the code sent to it (POST /auth/me/email/confirm); the answer's email_change says so."""
    code = accounts.update_account(db, user, **body.model_dump())
    db.commit()
    out = user_out(user, db)
    if body.new_password:
        # Every older session has ended. A guardian acting for the account keeps acting: the new token
        # still names them.
        guardian = db.get(User, user.acting_guardian_id) if user.acting_guardian_id else None
        out["token"] = create_token(user, acting_guardian=guardian)
    if code is not None:
        new_email = body.email.lower()
        out["email_change"] = accounts.with_dev_code({
            "new_email": new_email,
            "message": f"We sent a code to {new_email}. Enter it to switch your account to this address."}, code)
    return out


@router.post("/auth/me/email/confirm")
def confirm_email(body: CodeIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    accounts.confirm_email_change(db, user, body.code)
    db.commit()
    return user_out(user, db)


# ------------------------------------------------------------------ national ID
@router.post("/identity/national-id")
async def upload_national_id(background: BackgroundTasks, national_id: str = Form(...),
                             file: UploadFile = File(...), user: User = Depends(current_user),
                             db: Session = Depends(get_db)):
    nid = credentials.national_id_to_check(db, user, national_id)
    up = await read_upload(file)
    chk = credentials.submit_national_id(db, user, nid, up, file.filename)
    db.commit()
    background.add_task(pipeline.process_identity, chk.id)
    return identity_out(chk)


@router.get("/identity/status")
def identity_status(user: User = Depends(current_user), db: Session = Depends(get_db)):
    chk = db.scalar(select(IdentityCheck).where(IdentityCheck.user_id == user.id)
                    .order_by(IdentityCheck.id.desc()).limit(1))
    return {"user_status": user.status, "check": identity_out(chk) if chk else None}


class ChildIdIn(BaseModel):
    national_id: str = Field(min_length=14, max_length=20)


@router.post("/identity/child-national-id")
def child_national_id(body: ChildIdIn, user: User = Depends(current_user), db: Session = Depends(get_db)):
    accounts.record_child_national_id(db, user, body.national_id)
    db.commit()
    return {"user": user_out(user, db)}
