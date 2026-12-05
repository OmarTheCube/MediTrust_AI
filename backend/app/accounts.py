"""Accounts: registration, verification codes, signing in, account details, email changes and guardians.

How an account proves who it is:
- An adult confirms a code sent to their email, then their national ID (credentials.py).
- A child or an elder names a guardian (or caregiver). The code goes to that person, who passes it on.
- A new email address replaces the old one only after a code sent to the new address is entered. So an
  account's email is always an address it has shown it controls (User.email_verified_at).
- A guardian's account is linked to the people who named its email only once that email is verified.

The functions change the session but do not commit: the router commits once the request has succeeded. The
exception is a failed attempt that must count even though the request fails (a wrong code, a wrong password):
those functions commit the count before raising.
"""
import logging
import random
import re
import secrets
from datetime import date, timedelta

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import ledger, mailer
from .ai.catalog import SPECIALTIES
from .ai.national_id import normalize as normalize_nid
from .ai.national_id import parse as parse_nid
from .config import settings
from .errors import BadRequest, Forbidden, Invalid, NotFound, Refused, TooMany, Unauthorized
from .models import (ACTIVE, ADMIN, BLOCKED, CHILD, ELDER, GUARDED, PATIENT, PENDING_CONTACT, PENDING_ID, PHYSICIAN,
                     PhysicianProfile, User, VerificationCode, server_now)
from .security import hash_password, verify_password

log = logging.getLogger("meditrust.auth")
_DUMMY_HASH = hash_password("timing-equalizer-not-a-real-password-1")

# What a verification code is for.
CONTACT = "contact"              # activates a new account
EMAIL_CHANGE = "email_change"    # confirms a new email address
GUARDIAN_ADD = "guardian_add"    # an elder names a caregiver after signing up: the caregiver gets the code
CODE_MINUTES = 10

GUARDIAN_WORD = {CHILD: "parent or guardian", ELDER: "caregiver"}


# ------------------------------------------------------------------ small rules
def normalize_phone(phone: str) -> str:
    return re.sub(r"[^\d+]", "", phone)


def check_password_strength(pw: str) -> None:
    if not (re.search(r"[A-Za-z]", pw) and re.search(r"\d", pw)):
        raise Invalid("Password must contain letters and numbers")


def set_phone(db: Session, user: User, raw: str) -> None:
    phone = normalize_phone(raw)
    if len(phone) < 8:
        raise Invalid("Enter a valid phone number")
    if phone != user.phone and db.scalar(select(User.id).where(User.phone == phone)):
        raise Refused("Phone already in use")
    user.phone = phone


def get_user(db: Session, uid: int) -> User:
    u = db.get(User, uid)
    if u is None:
        raise NotFound("Not found")
    return u


# ------------------------------------------------------------------ verification codes
def codes_shown_in_responses() -> bool:
    """Return codes in API responses only in dev mode with no mail server: once email is set up, a child
    cannot read the guardian's code off the screen."""
    return settings.dev_mode and not mailer.configured()


def with_dev_code(out: dict, code: str) -> dict:
    """Adds the code to an API answer, only when codes_shown_in_responses() allows it."""
    if codes_shown_in_responses():
        out["dev_code"] = code
    return out


def _issue_code(db: Session, user: User, purpose: str, new_email: str | None = None) -> str:
    code = f"{random.SystemRandom().randint(0, 999999):06d}"
    now = server_now()
    # Only the newest code of each kind is accepted: retire the older ones.
    for old in db.scalars(select(VerificationCode).where(VerificationCode.user_id == user.id,
                                                         VerificationCode.purpose == purpose,
                                                         VerificationCode.used.is_(False))):
        old.used = True
    db.add(VerificationCode(user_id=user.id, purpose=purpose, new_email=new_email, code=code, created_at=now,
                            expires_at=now + timedelta(minutes=CODE_MINUTES)))
    return code


def _print_in_dev(user: User, to: str, code: str) -> None:
    # Email only goes out when SMTP is configured, so dev mode also prints every code.
    if settings.dev_mode:
        log.warning("Verification code for %s, sent to %s: %s", user.email, to, code)
        print(f"[MediTrust] verification code for {user.email} (to {to}): {code}", flush=True)


def _wait_between_codes(db: Session, user: User, purpose: str) -> None:
    last = db.scalar(select(VerificationCode.created_at).where(VerificationCode.user_id == user.id,
                                                              VerificationCode.purpose == purpose)
                     .order_by(VerificationCode.id.desc()).limit(1))
    if last and (server_now() - last).total_seconds() < settings.code_resend_seconds:
        raise TooMany(f"Wait {settings.code_resend_seconds} seconds before asking for another code")


def _redeem(db: Session, user: User, purpose: str, entered: str, missing: str) -> VerificationCode:
    """Use the newest code of this kind. A 6-digit code must not be guessable: after a few wrong tries it
    stops working (the tries are committed even though the request fails)."""
    vc = db.scalar(select(VerificationCode).where(
        VerificationCode.user_id == user.id, VerificationCode.purpose == purpose, VerificationCode.used.is_(False))
        .order_by(VerificationCode.id.desc()).limit(1))
    if vc is None:
        raise BadRequest(missing)
    if vc.expires_at < server_now():
        raise BadRequest("The code has expired. Ask for a new one.")
    if not secrets.compare_digest(vc.code, entered.strip()):
        vc.attempts = (vc.attempts or 0) + 1
        if vc.attempts >= settings.max_code_attempts:
            vc.used = True
            db.commit()
            raise BadRequest("Too many wrong codes. Ask for a new one.")
        db.commit()
        raise BadRequest("The code is wrong")
    vc.used = True
    return vc


def _send_contact_code(db: Session, user: User) -> str:
    code = _issue_code(db, user, CONTACT)
    if user.codes_to_guardian:
        kind = "child" if user.account_type == CHILD else "elder"
        next_step = ("After the code, you will be asked for the child's Egyptian national ID number. "
                     if user.account_type == CHILD else "")
        mailer.send(user.guardian_email, f"MediTrust: activation code for {user.full_name}",
                    f"{user.full_name} ({user.email}) created a MediTrust {kind} account and named you as their "
                    f"{GUARDIAN_WORD[user.account_type]}.\n\n"
                    f"Activation code: {code}\n\n"
                    "Give this code to them only if you agree to be their guardian. "
                    f"{next_step}It expires in {CODE_MINUTES} minutes.\n\n"
                    "To book appointments, upload documents or message physicians for them, sign in to your own "
                    "adult MediTrust account with this email address and open the Family tab.\n\n"
                    "If you do not know this person, ignore this email.")
        _print_in_dev(user, f"guardian {user.guardian_email}", code)
    else:
        mailer.send(user.email, "MediTrust: your verification code",
                    f"Your MediTrust verification code is {code}. It expires in {CODE_MINUTES} minutes.\n\n"
                    "If you did not create a MediTrust account, ignore this email.")
        _print_in_dev(user, user.email, code)
    return code


def code_sent_to(user: User) -> str:
    if user.codes_to_guardian:
        return (f"We sent a verification code to your {GUARDIAN_WORD[user.account_type]} at "
                f"{user.guardian_email}. Ask them for it to activate your account.")
    return "We sent a verification code to your email."


# ------------------------------------------------------------------ registration and activation
def register(db: Session, *, account_type: str, full_name: str, email: str, phone: str | None,
             guardian_email: str | None, password: str, role: str, specialty: str | None) -> tuple[User, str]:
    """A new account waiting for its code. Returns the account and the code that was sent."""
    check_password_strength(password)
    email = email.lower()
    guarded = account_type in GUARDED
    guardian = None
    if guarded:
        word = GUARDIAN_WORD[account_type]
        if role != PATIENT:
            raise Invalid("Physicians register as adults, with their national ID")
        # A child always needs a guardian. An elder may sign up alone: the code then goes to their own email,
        # and they can name a caregiver later (request_guardian).
        if guardian_email is None and account_type == CHILD:
            raise Invalid(f"Enter your {word}'s email")
        guardian = guardian_email.lower() if guardian_email else None
        if guardian == email:
            raise Invalid(f"Your {word}'s email must be different from yours")
        phone = normalize_phone(phone) if phone else None   # optional
    else:
        phone = normalize_phone(phone or "")
    if phone is not None and len(phone) < 8:
        raise Invalid("Enter a valid phone number")
    if db.scalar(select(User).where(User.email == email)):
        raise Refused("An account with this email already exists")
    if phone and db.scalar(select(User).where(User.phone == phone)):
        raise Refused("An account with this phone number already exists")
    if role == PHYSICIAN and specialty not in SPECIALTIES:
        raise Invalid("Choose a valid specialty")
    user = User(full_name=full_name.strip(), email=email, phone=phone, password_hash=hash_password(password),
                role=role, status=PENDING_CONTACT, account_type=account_type, guardian_email=guardian)
    db.add(user)
    db.flush()
    if role == PHYSICIAN:
        db.add(PhysicianProfile(user_id=user.id, specialty=specialty))
    code = _send_contact_code(db, user)
    ledger.append(db, "USER_REGISTERED", user.id, user.id, role=user.role, account_type=user.account_type,
                  **({"guardian_email": guardian} if guardian else {}))
    return user, code


def verify_contact(db: Session, user: User, entered: str) -> None:
    """The activation code. Does nothing for an account that is already past this step."""
    if user.status != PENDING_CONTACT:
        return
    _redeem(db, user, CONTACT, entered, missing="The code has expired. Ask for a new one.")
    if user.codes_to_guardian:
        # The guardian received the code and passed it on. An elder's account is then active; a child's
        # account next needs the child's national ID number.
        user.status = PENDING_ID if user.account_type == CHILD else ACTIVE
        ledger.append(db, "GUARDIAN_VERIFIED", user.id, user.id, guardian_email=user.guardian_email)
    else:
        # The code went to the account's own email: that address is now proven. An adult next verifies their
        # national ID; an elder who signed up without a caregiver needs none, as with a caregiver.
        user.status = ACTIVE if user.account_type == ELDER else PENDING_ID
        user.email_verified_at = server_now()
        ledger.append(db, "CONTACT_VERIFIED", user.id, user.id)


def resend_contact_code(db: Session, user: User) -> str:
    if user.status != PENDING_CONTACT:
        raise BadRequest("Your contact details are already verified")
    _wait_between_codes(db, user, CONTACT)
    return _send_contact_code(db, user)


def _age(birth: date, today: date) -> int:
    return today.year - birth.year - ((today.month, today.day) < (birth.month, birth.day))


def record_child_national_id(db: Session, user: User, national_id: str) -> None:
    """After the guardian's code, a child's account asks for the child's national ID number (children have
    one from their birth certificate; no card photo). It must be valid, unused, and show an age under 18."""
    if user.account_type != CHILD:
        raise BadRequest("Only a child's account enters a national ID number here")
    if user.status == PENDING_CONTACT:
        raise BadRequest("Enter the code from your guardian first")
    if user.status != PENDING_ID:
        raise BadRequest("The national ID is already recorded")
    nid = normalize_nid(national_id)
    structure = parse_nid(nid)
    if not structure["valid"]:
        raise Invalid("National ID number is invalid: " + ", ".join(structure["errors"]))
    if _age(date.fromisoformat(structure["birth_date"]), date.today()) >= 18:
        raise Invalid("This national ID belongs to someone 18 or older. Adults register with "
                      "\"I am an adult (18+)\" and their ID card.")
    if db.scalar(select(User.id).where(User.national_id == nid, User.id != user.id)):
        raise Refused("This national ID is already linked to another account")
    user.national_id, user.birth_date, user.gender = nid, structure["birth_date"], structure["gender"]
    user.status = ACTIVE
    ledger.append(db, "CHILD_ID_RECORDED", user.id, user.id, governorate=structure["governorate"])


# ------------------------------------------------------------------ signing in
def login(db: Session, email: str, password: str) -> User:
    user = db.scalar(select(User).where(User.email == email.strip().lower()))
    if user is None:
        verify_password(password, _DUMMY_HASH)  # same timing as a real check
        raise Unauthorized("Wrong email or password")
    now = server_now()
    if user.locked_until and user.locked_until > now:
        minutes = max(1, int((user.locked_until - now).total_seconds() // 60) + 1)
        raise TooMany(f"Too many failed logins. Try again in {minutes} minutes.")
    if not verify_password(password, user.password_hash):
        user.failed_logins = (user.failed_logins or 0) + 1
        if user.failed_logins >= settings.max_login_failures:
            user.failed_logins = 0
            user.locked_until = now + timedelta(minutes=settings.login_lock_minutes)
            ledger.append(db, "LOGIN_LOCKED", None, user.id)
        db.commit()
        raise Unauthorized("Wrong email or password")
    if user.status == BLOCKED:
        raise Forbidden("This account is blocked. Contact the administrator.")
    user.failed_logins, user.locked_until = 0, None
    ledger.append(db, "LOGIN", user.id, user.id)
    return user


# ------------------------------------------------------------------ account details
def ensure_may_edit_account(user: User) -> None:
    """A child's name, email, phone and password are changed by the guardian, acting for them."""
    if user.needs_guardian_to_act:
        raise Forbidden("Only your guardian can change your account details, from their own MediTrust account.")


def update_account(db: Session, user: User, *, current_password: str, full_name: str | None = None,
                   email: str | None = None, phone: str | None = None,
                   new_password: str | None = None) -> str | None:
    """Account details only: medical data changes only through verified documents.

    Name, phone and password change at once. A new email does not: a code goes to the new address, and
    confirm_email_change() switches to it. Returns that code when one was sent, otherwise None.

    A child's account cannot change its details alone: the guardian does it, acting for them. A guardian
    confirms with their own password (they need not know the child's or elder's)."""
    ensure_may_edit_account(user)
    confirmer = db.get(User, user.acting_guardian_id) if user.acting_guardian_id else user
    if not verify_password(current_password, confirmer.password_hash):
        raise Unauthorized("Your guardian password is wrong" if user.acting_guardian_id
                           else "Current password is wrong")
    # Every check runs before anything is sent, so a refused request never mails a code.
    if phone:
        set_phone(db, user, phone)
    if new_password:
        check_password_strength(new_password)
    if full_name:
        user.full_name = full_name.strip()
    if new_password:
        user.password_hash = hash_password(new_password)
        # Sign out every other session; the router gives this session a new token.
        user.token_version = (user.token_version or 0) + 1
    ledger.append(db, "ACCOUNT_UPDATED", user.id, user.id, password_changed=bool(new_password))
    if email and email.lower() != user.email:
        return request_email_change(db, user, email)
    return None


def request_email_change(db: Session, user: User, new_email: str) -> str:
    """Send a code to [new_email]. The account keeps its current email until the code is entered."""
    new_email = new_email.lower()
    if db.scalar(select(User.id).where(User.email == new_email)):
        raise Refused("Email already in use")
    _wait_between_codes(db, user, EMAIL_CHANGE)
    code = _issue_code(db, user, EMAIL_CHANGE, new_email=new_email)
    mailer.send(new_email, "MediTrust: confirm your new email address",
                f"{user.full_name} asked to use this address for their MediTrust account.\n\n"
                f"Confirmation code: {code}\n\n"
                f"Enter it in the app to switch the account to this address. It expires in {CODE_MINUTES} "
                "minutes.\n\nIf this was not you, ignore this email: nothing changes without the code.")
    _print_in_dev(user, new_email, code)
    ledger.append(db, "EMAIL_CHANGE_REQUESTED", user.id, user.id, new_email=new_email)
    return code


def confirm_email_change(db: Session, user: User, entered: str) -> None:
    ensure_may_edit_account(user)
    vc = _redeem(db, user, EMAIL_CHANGE, entered,
                 missing="No email change is waiting for a code. Save the new address again.")
    new_email = vc.new_email
    if db.scalar(select(User.id).where(User.email == new_email, User.id != user.id)):
        raise Refused("Email already in use")
    old_email = user.email
    user.email, user.email_verified_at = new_email, server_now()
    # People this account looks after keep pointing at their guardian: future codes go to the new address.
    for d in db.scalars(select(User).where(User.guardian_id == user.id)):
        d.guardian_email = new_email
    ledger.append(db, "EMAIL_CHANGED", user.id, user.id, old_email=old_email, new_email=new_email)
    mailer.send(old_email, "MediTrust: your email address was changed",
                f"The email address of your MediTrust account was changed to {new_email}.\n\n"
                "If this was not you, contact the MediTrust administrator.")


# ------------------------------------------------------------------ guardians
def link_dependents(db: Session, guardian: User) -> None:
    """Link everyone who named this account's email as their guardian and is not linked yet. Only a verified
    email counts: otherwise anyone could type a parent's address into their own account and be linked."""
    if guardian.email_verified_at is None:
        return
    for d in db.scalars(select(User).where(User.account_type.in_(GUARDED), User.guardian_id.is_(None),
                                           func.lower(User.guardian_email) == guardian.email.lower())):
        d.guardian_id = guardian.id
        ledger.append(db, "GUARDIAN_LINKED", guardian.id, d.id, account_type=d.account_type)


def _ensure_elder_alone(user: User) -> None:
    """Only the elder, in their own session, chooses or removes their caregiver."""
    if user.account_type != ELDER:
        raise Forbidden("Only an elder's account chooses its own caregiver here")
    if user.acting_guardian_id:
        raise Forbidden("Only the elder can change their caregiver, from their own sign-in")


def request_guardian(db: Session, user: User, guardian_email: str) -> str:
    """An elder names a caregiver after signing up (or replaces one). As at sign-up, the code goes to the
    caregiver, who passes it on if they agree; confirm_guardian() then names them."""
    _ensure_elder_alone(user)
    guardian = guardian_email.strip().lower()
    if guardian == user.email.lower():
        raise Invalid("Your caregiver's email must be different from yours")
    if user.guardian_email and guardian == user.guardian_email.lower():
        raise Refused("This person is already your caregiver")
    _wait_between_codes(db, user, GUARDIAN_ADD)
    code = _issue_code(db, user, GUARDIAN_ADD, new_email=guardian)
    mailer.send(guardian, f"MediTrust: {user.full_name} asks you to be their caregiver",
                f"{user.full_name} ({user.email}) asked to name you as their caregiver on MediTrust.\n\n"
                f"Code: {code}\n\n"
                "Give this code to them only if you agree to be their caregiver. "
                f"It expires in {CODE_MINUTES} minutes.\n\n"
                "To book appointments, upload documents or message physicians for them, sign in to your own "
                "adult MediTrust account with this email address and open the Family tab.\n\n"
                "If you do not know this person, ignore this email.")
    _print_in_dev(user, f"caregiver {guardian}", code)
    ledger.append(db, "GUARDIAN_REQUESTED", user.id, user.id, guardian_email=guardian)
    return code


def confirm_guardian(db: Session, user: User, entered: str) -> None:
    _ensure_elder_alone(user)
    vc = _redeem(db, user, GUARDIAN_ADD, entered,
                 missing="No caregiver is waiting for a code. Enter their email again.")
    old = user.guardian_email
    # Linked to the caregiver's account when they next open MediTrust (link_dependents). A previous
    # caregiver loses access at once: their sessions for this account check guardian_id.
    user.guardian_email, user.guardian_id = vc.new_email, None
    ledger.append(db, "GUARDIAN_ADDED", user.id, user.id, guardian_email=vc.new_email,
                  **({"previous_guardian_email": old} if old else {}))


def remove_guardian(db: Session, user: User) -> None:
    _ensure_elder_alone(user)
    if not user.guardian_email:
        raise BadRequest("You have no caregiver")
    old = user.guardian_email
    user.guardian_email, user.guardian_id = None, None
    ledger.append(db, "GUARDIAN_REMOVED", user.id, user.id, guardian_email=old)


def guardian_of(db: Session, user: User) -> dict:
    """What a child's or elder's own Family tab shows about the person who looks after them."""
    linked = db.get(User, user.guardian_id) if user.guardian_id else None
    return {"account_type": user.account_type, "guardian_email": user.guardian_email,
            "guardian_name": linked.full_name if linked else None, "linked": linked is not None,
            "can_change": user.account_type == ELDER and not user.acting_guardian_id}


def dependent_for_session(db: Session, guardian: User, dependent_id: int) -> User:
    """The dependent a guardian wants to act for, once the rules allow it."""
    link_dependents(db, guardian)
    d = db.get(User, dependent_id)
    if d is None or d.guardian_id != guardian.id:
        raise NotFound("This person is not in your family list")
    if d.status not in (ACTIVE, PENDING_ID):
        raise Refused("This account is not active yet: they need the code that was emailed to you"
                      if d.status == PENDING_CONTACT else "This account is not available")
    ledger.append(db, "GUARDIAN_SESSION_STARTED", guardian.id, d.id)
    return d


# ------------------------------------------------------------------ administrators
def admin_update(db: Session, admin: User, uid: int, full_name: str | None, phone: str | None) -> User:
    u = get_user(db, uid)
    if full_name:
        u.full_name = full_name.strip()
    if phone:
        set_phone(db, u, phone)
    ledger.append(db, "USER_UPDATED_BY_ADMIN", admin.id, u.id)
    return u


def block(db: Session, admin: User, uid: int) -> User:
    u = db.get(User, uid)
    if u is None or u.role == ADMIN:
        raise NotFound("Not found")
    if u.status == BLOCKED:
        raise Refused("Already blocked")
    u.blocked_from, u.status = u.status, BLOCKED
    u.token_version = (u.token_version or 0) + 1  # end every open session now
    ledger.append(db, "USER_BLOCKED", admin.id, u.id)
    return u


def unblock(db: Session, admin: User, uid: int) -> User:
    u = db.get(User, uid)
    if u is None or u.status != BLOCKED:
        raise NotFound("Not found")
    # Back to where the account was. Accounts blocked before this was recorded fall back to the
    # safest status their data supports.
    u.status = u.blocked_from or (ACTIVE if u.national_id else PENDING_ID)
    u.blocked_from = None
    ledger.append(db, "USER_UNBLOCKED", admin.id, u.id, status=u.status)
    return u
