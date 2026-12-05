"""Guardians: an adult patient whose email a child or an elder gave when registering.

The guardian's own account lists those people and can open a session on their behalf. In that session:
- a child's account can book, cancel, message physicians, upload documents and share records, which it
  cannot do alone;
- an elder's account can do what the elder can (for an elder who cannot use the app);
- every action is recorded with the guardian as the actor (see delegation.py).

The guardian's email must be verified before anyone is linked to it (accounts.link_dependents).

The other side, under /guardian/mine: a child's or elder's own account sees who looks after them, and an elder
can name a caregiver (the caregiver gets a code, as at sign-up), replace them, or remove them.
"""
from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, EmailStr, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import accounts
from ..db import get_db
from ..models import ADULT, GUARDED, PATIENT, User
from ..security import create_token, require
from ..serializers import dependent_out, user_out

router = APIRouter(prefix="/guardian", tags=["guardian"])


class GuardianEmailIn(BaseModel):
    email: EmailStr


class GuardianCodeIn(BaseModel):
    code: str = Field(min_length=4, max_length=8)


def guardian_account(user: User = Depends(require(PATIENT))) -> User:
    if user.acting_guardian_id or (user.account_type or ADULT) != ADULT:
        raise HTTPException(403, "Only an adult patient's own account can look after other people")
    return user


@router.get("/dependents")
def dependents(user: User = Depends(guardian_account), db: Session = Depends(get_db)):
    accounts.link_dependents(db, user)
    db.commit()
    people = db.scalars(select(User).where(User.guardian_id == user.id).order_by(User.full_name))
    return [dependent_out(d) for d in people]


@router.post("/dependents/{did}/session")
def act_for(did: int, user: User = Depends(guardian_account), db: Session = Depends(get_db)):
    """A session on the dependent's account, carrying the guardian's identity."""
    d = accounts.dependent_for_session(db, user, did)
    db.commit()
    d.acting_guardian_id = user.id
    return {"token": create_token(d, acting_guardian=user), "user": user_out(d, db)}


# ------------------------------------------------------------------ a child's or elder's own side
def guarded_account(user: User = Depends(require(PATIENT))) -> User:
    if user.account_type not in GUARDED:
        raise HTTPException(403, "Only a child's or an elder's account has a guardian")
    return user


@router.get("/mine")
def my_guardian(user: User = Depends(guarded_account), db: Session = Depends(get_db)):
    return accounts.guardian_of(db, user)


@router.post("/mine")
def request_guardian(body: GuardianEmailIn, user: User = Depends(guarded_account), db: Session = Depends(get_db)):
    """An elder names a caregiver: the code goes to them, as at sign-up."""
    code = accounts.request_guardian(db, user, body.email)
    db.commit()
    email = body.email.lower()
    return accounts.with_dev_code(
        {"guardian_email": email, "message": f"We sent a code to {email}. Ask them for it and enter it here."}, code)


@router.post("/mine/confirm")
def confirm_guardian(body: GuardianCodeIn, user: User = Depends(guarded_account), db: Session = Depends(get_db)):
    accounts.confirm_guardian(db, user, body.code)
    db.commit()
    return {"guardian": accounts.guardian_of(db, user), "user": user_out(user, db)}


@router.delete("/mine")
def remove_guardian(user: User = Depends(guarded_account), db: Session = Depends(get_db)):
    accounts.remove_guardian(db, user)
    db.commit()
    return {"guardian": accounts.guardian_of(db, user), "user": user_out(user, db)}
