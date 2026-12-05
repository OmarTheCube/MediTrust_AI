"""Database models. Field names follow Chapter 4, Section 4.1.4 (Data Design)."""
from datetime import datetime

from sqlalchemy import (JSON, Boolean, DateTime, Float, ForeignKey, Integer, String, Text,
                        UniqueConstraint)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base


def server_now() -> datetime:
    """Naive server-local time. Slot times are entered as clinic-local wall-clock times, so every
    timestamp in the prototype uses the same local clock (run the server in the clinics' time zone)."""
    return datetime.now()


# Roles
PATIENT, PHYSICIAN, ADMIN = "patient", "physician", "admin"

# Account status
PENDING_CONTACT = "pending_contact"   # the emailed activation code is not confirmed yet
PENDING_ID = "pending_id"             # national ID not uploaded or not yet approved
ACTIVE = "active"
BLOCKED = "blocked"

# Account types: adults verify their email and national ID; children and elders are verified by a guardian.
ADULT, CHILD, ELDER = "adult", "child", "elder"
GUARDED = (CHILD, ELDER)

# Verification states of a clinical element (Chapter 3, Table 3.1)
S_VER, S_PEND, S_CONF, S_REJ = "S_VER", "S_PEND", "S_CONF", "REJECTED"


class User(Base):
    __tablename__ = "users"
    id: Mapped[int] = mapped_column(primary_key=True)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    # When the account proved it receives mail at [email]: the activation code when it went to this address (an
    # adult, or an elder without a caregiver), or the code that confirmed an email change. Empty when the
    # activation code went to a guardian. Guardian linking trusts only a verified email (accounts.link_dependents).
    email_verified_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # Required for adults; a child's or elder's account may have none.
    phone: Mapped[str | None] = mapped_column(String(32), unique=True, index=True, nullable=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    full_name: Mapped[str] = mapped_column(String(255))
    role: Mapped[str] = mapped_column(String(16), index=True)
    status: Mapped[str] = mapped_column(String(24), default=PENDING_CONTACT)
    national_id: Mapped[str | None] = mapped_column(String(14), unique=True, nullable=True)
    birth_date: Mapped[str | None] = mapped_column(String(10), nullable=True)
    gender: Mapped[str | None] = mapped_column(String(8), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=server_now)
    # Bumped on password change and block: every token issued before stops working.
    token_version: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    failed_logins: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    locked_until: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # Status the account had when it was blocked, restored on unblock.
    blocked_from: Mapped[str | None] = mapped_column(String(24), nullable=True)
    # adult | child | elder. Children and elders need no phone or ID card. A child names a guardian, an elder
    # may name a caregiver; the activation code goes to that person, who passes it on (codes_to_guardian).
    account_type: Mapped[str] = mapped_column(String(8), default=ADULT, server_default=ADULT)
    guardian_email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    # The guardian's own (adult patient) account, linked once someone with guardian_email signs in.
    guardian_id: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True, index=True)

    # Not stored: set by security.current_user when a guardian is acting for this account.
    acting_guardian_id = None

    @property
    def is_child_or_elder(self) -> bool:
        """A child's or elder's account (no national ID card, no chatbot), whether or not a guardian is named."""
        return self.account_type in GUARDED

    @property
    def codes_to_guardian(self) -> bool:
        """The activation code goes to the guardian. Always for a child; for an elder only when they named one
        (an elder may sign up alone, and then gets the code at their own email like an adult)."""
        return self.account_type in GUARDED and bool(self.guardian_email)

    @property
    def needs_guardian_to_act(self) -> bool:
        """A child books, messages, uploads and shares records only through the guardian."""
        return self.account_type == CHILD and not self.acting_guardian_id

    physician: Mapped["PhysicianProfile | None"] = relationship(back_populates="user", uselist=False,
                                                              foreign_keys="PhysicianProfile.user_id")


class VerificationCode(Base):
    __tablename__ = "verification_codes"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    # contact: activates a new account. email_change: confirms [new_email] before it replaces the account's email.
    # guardian_add: an elder's new caregiver at [new_email] agrees by passing the code on (accounts.py).
    purpose: Mapped[str] = mapped_column(String(24), default="contact")
    new_email: Mapped[str | None] = mapped_column(String(255), nullable=True)
    code: Mapped[str] = mapped_column(String(8))
    expires_at: Mapped[datetime] = mapped_column(DateTime)
    used: Mapped[bool] = mapped_column(Boolean, default=False)
    attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    created_at: Mapped[datetime | None] = mapped_column(DateTime, default=server_now, nullable=True)


class RevokedToken(Base):
    """Logged-out token ids, kept until the token would have expired anyway."""
    __tablename__ = "revoked_tokens"
    jti: Mapped[str] = mapped_column(String(64), primary_key=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime, index=True)


class IdentityCheck(Base):
    __tablename__ = "identity_checks"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    national_id_entered: Mapped[str] = mapped_column(String(14))
    file_path: Mapped[str] = mapped_column(String(512))
    filename: Mapped[str] = mapped_column(String(255))
    ocr_number: Mapped[str | None] = mapped_column(String(32), nullable=True)
    ocr_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    confidence: Mapped[float] = mapped_column(Float, default=0.0)
    checks: Mapped[dict] = mapped_column(JSON, default=dict)
    # processing | auto_approved | pending_admin | approved | rejected
    status: Mapped[str] = mapped_column(String(24), default="processing")
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    reviewed_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=server_now)


class PhysicianProfile(Base):
    __tablename__ = "physician_profiles"
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    specialty: Mapped[str] = mapped_column(String(64), index=True)
    bio: Mapped[str] = mapped_column(Text, default="")
    years_experience: Mapped[int] = mapped_column(Integer, default=0)
    consultation_fee: Mapped[int] = mapped_column(Integer, default=0)
    # none | pending | approved | rejected
    cert_status: Mapped[str] = mapped_column(String(16), default="none")
    user: Mapped[User] = relationship(back_populates="physician")


class Certification(Base):
    __tablename__ = "certifications"
    id: Mapped[int] = mapped_column(primary_key=True)
    physician_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    title: Mapped[str] = mapped_column(String(255))
    file_path: Mapped[str] = mapped_column(String(512))
    filename: Mapped[str] = mapped_column(String(255))
    status: Mapped[str] = mapped_column(String(16), default="pending")  # pending | approved | rejected
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    reviewed_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=server_now)


class Hospital(Base):
    __tablename__ = "hospitals"
    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(255))
    city: Mapped[str] = mapped_column(String(64), index=True)
    address: Mapped[str] = mapped_column(String(255), default="")
    rooms: Mapped[list["Room"]] = relationship(back_populates="hospital", cascade="all, delete-orphan")


class Room(Base):
    __tablename__ = "rooms"
    id: Mapped[int] = mapped_column(primary_key=True)
    hospital_id: Mapped[int] = mapped_column(ForeignKey("hospitals.id", ondelete="CASCADE"), index=True)
    name: Mapped[str] = mapped_column(String(64))
    hospital: Mapped[Hospital] = relationship(back_populates="rooms")


class Slot(Base):
    __tablename__ = "slots"
    __table_args__ = (UniqueConstraint("physician_id", "start", name="uq_physician_slot_start"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    physician_id: Mapped[int] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), index=True)
    room_id: Mapped[int] = mapped_column(ForeignKey("rooms.id", ondelete="CASCADE"))
    start: Mapped[datetime] = mapped_column(DateTime, index=True)
    end: Mapped[datetime] = mapped_column(DateTime)
    # free | held | closed. Holding is done with a conditional UPDATE, so two bookings can never
    # both succeed (Equation 3.5, SC-8). "closed" is a slot the physician removed that is still
    # referenced by past appointments, so it cannot be deleted.
    state: Mapped[str] = mapped_column(String(8), default="free")
    room: Mapped[Room] = relationship()


class Appointment(Base):
    __tablename__ = "appointments"
    id: Mapped[int] = mapped_column(primary_key=True)
    patient_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    physician_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    slot_id: Mapped[int] = mapped_column(ForeignKey("slots.id"))
    booked_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    # requested | accepted | rejected | cancelled | completed
    status: Mapped[str] = mapped_column(String(16), default="requested", index=True)
    reason: Mapped[str] = mapped_column(Text, default="")        # patient's reason for visit
    note: Mapped[str | None] = mapped_column(Text, nullable=True)  # rejection / cancellation note
    created_at: Mapped[datetime] = mapped_column(DateTime, default=server_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=server_now, onupdate=server_now)
    slot: Mapped[Slot] = relationship()


class Consent(Base):
    __tablename__ = "consents"
    id: Mapped[int] = mapped_column(primary_key=True)
    patient_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    physician_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    source: Mapped[str] = mapped_column(String(16))  # appointment | explicit
    appointment_id: Mapped[int | None] = mapped_column(ForeignKey("appointments.id"), nullable=True)
    scope: Mapped[str] = mapped_column(String(32), default="all")
    start: Mapped[datetime] = mapped_column(DateTime, default=server_now)
    end: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    status: Mapped[str] = mapped_column(String(16), default="active")  # active | ended | revoked


class Document(Base):
    __tablename__ = "documents"
    id: Mapped[int] = mapped_column(primary_key=True)
    patient_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    uploaded_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    filename: Mapped[str] = mapped_column(String(255))
    file_path: Mapped[str] = mapped_column(String(512))
    mime: Mapped[str] = mapped_column(String(64))
    sha256: Mapped[str] = mapped_column(String(64))
    # processing | rejected | pending_review | conflict | verified
    status: Mapped[str] = mapped_column(String(24), default="processing", index=True)
    doc_type: Mapped[str | None] = mapped_column(String(24), nullable=True)  # lab_result | clinical_result | other
    type_confidence: Mapped[float] = mapped_column(Float, default=0.0)
    ocr_confidence: Mapped[float] = mapped_column(Float, default=0.0)
    specialty: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)
    provider: Mapped[str] = mapped_column(String(64), default="")
    raw_text: Mapped[str | None] = mapped_column(Text, nullable=True)
    reject_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    correction_requested: Mapped[bool] = mapped_column(Boolean, default=False)
    correction_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=server_now)
    elements: Mapped[list["ClinicalElement"]] = relationship(back_populates="document")


class ClinicalElement(Base):
    """One tuple (a_k, v_k, tau_k, s_k) of the Evidence-Based Medical Profile (Equation 3.1)."""
    __tablename__ = "clinical_elements"
    id: Mapped[int] = mapped_column(primary_key=True)
    patient_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    document_id: Mapped[int] = mapped_column(ForeignKey("documents.id"), index=True)
    attribute: Mapped[str] = mapped_column(String(48), index=True)
    label: Mapped[str] = mapped_column(String(128))
    value: Mapped[str] = mapped_column(String(255))
    unit: Mapped[str] = mapped_column(String(32), default="")
    is_critical: Mapped[bool] = mapped_column(Boolean, default=False)
    state: Mapped[str] = mapped_column(String(12), default=S_PEND, index=True)
    audit_sample: Mapped[bool] = mapped_column(Boolean, default=False)
    # Provenance tag (Equation 3.2)
    source_type: Mapped[str] = mapped_column(String(32), default="VLM_Ingested_Doc")
    actor_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    confidence: Mapped[float] = mapped_column(Float, default=0.0)
    reviewed_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    review_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=server_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=server_now, onupdate=server_now)
    document: Mapped[Document] = relationship(back_populates="elements")


class Conflict(Base):
    __tablename__ = "conflicts"
    id: Mapped[int] = mapped_column(primary_key=True)
    patient_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    rule: Mapped[str] = mapped_column(String(8))  # R1 | R2 | R3
    description: Mapped[str] = mapped_column(Text)
    element_a_id: Mapped[int] = mapped_column(ForeignKey("clinical_elements.id"))
    element_b_id: Mapped[int] = mapped_column(ForeignKey("clinical_elements.id"))
    specialty: Mapped[str | None] = mapped_column(String(64), nullable=True)
    status: Mapped[str] = mapped_column(String(12), default="open")  # open | resolved
    resolved_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    resolution: Mapped[str | None] = mapped_column(String(16), nullable=True)  # keep_a | keep_b | keep_both
    resolution_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=server_now)


class Rating(Base):
    __tablename__ = "ratings"
    id: Mapped[int] = mapped_column(primary_key=True)
    appointment_id: Mapped[int] = mapped_column(ForeignKey("appointments.id"), unique=True)
    patient_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    physician_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    stars: Mapped[int] = mapped_column(Integer)
    comment: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=server_now)


class Conversation(Base):
    """Messages between one patient and one physician. Only a patient can open one, and the physician can
    write only after the patient has written. Every message is also appended to the transcript in
    storage/chats (see chatlog.py)."""
    __tablename__ = "conversations"
    __table_args__ = (UniqueConstraint("patient_id", "physician_id", name="uq_conversation_pair"),)
    id: Mapped[int] = mapped_column(primary_key=True)
    patient_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    physician_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=server_now)
    last_message_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True, index=True)
    # Id of the newest message each side has seen (for unread counts).
    patient_read_id: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    physician_read_id: Mapped[int] = mapped_column(Integer, default=0, server_default="0")


class Message(Base):
    __tablename__ = "messages"
    id: Mapped[int] = mapped_column(primary_key=True)
    conversation_id: Mapped[int] = mapped_column(ForeignKey("conversations.id"), index=True)
    sender_id: Mapped[int] = mapped_column(ForeignKey("users.id"))
    # The guardian who wrote it for the patient (sender_id is still the patient).
    on_behalf_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    body: Mapped[str] = mapped_column(Text, default="")
    # A document the patient sent (physicians cannot send files).
    file_path: Mapped[str | None] = mapped_column(String(512), nullable=True)
    filename: Mapped[str | None] = mapped_column(String(255), nullable=True)
    mime: Mapped[str | None] = mapped_column(String(64), nullable=True)
    sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    size: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=server_now)


REPORT_OPEN, REPORT_VALIDATED, REPORT_DISMISSED = "open", "validated", "dismissed"
REPORT_CATEGORIES = ("harassment", "inappropriate", "unprofessional", "fraud", "privacy", "spam", "other")


class Report(Base):
    """A user's complaint about another user, reviewed by an administrator. Patients report physicians;
    physicians report patients they have a conversation or appointment with."""
    __tablename__ = "reports"
    id: Mapped[int] = mapped_column(primary_key=True)
    reporter_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    reported_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    # The guardian who filed it for a child or elder (reporter_id is still the dependent).
    on_behalf_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    category: Mapped[str] = mapped_column(String(24))
    description: Mapped[str] = mapped_column(Text)
    # Where it was filed from, when it was filed from a conversation.
    conversation_id: Mapped[int | None] = mapped_column(ForeignKey("conversations.id"), nullable=True)
    status: Mapped[str] = mapped_column(String(12), default=REPORT_OPEN, index=True)
    admin_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    reviewed_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=server_now)


class AccountWarning(Base):
    """A warning an administrator sends a user after validating a report. The user sees it the next time
    they open the app and must acknowledge it before going on."""
    __tablename__ = "warnings"
    id: Mapped[int] = mapped_column(primary_key=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("users.id"), index=True)
    # Kept when the report is deleted (the warning was still given).
    report_id: Mapped[int | None] = mapped_column(ForeignKey("reports.id", ondelete="SET NULL"), nullable=True)
    message: Mapped[str] = mapped_column(Text)
    issued_by: Mapped[int] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=server_now)
    acknowledged_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    acknowledged_by: Mapped[int | None] = mapped_column(ForeignKey("users.id"), nullable=True)


class LedgerEntry(Base):
    """Append-only, hash-chained audit trail (Consent Ledger)."""
    __tablename__ = "audit_ledger"
    id: Mapped[int] = mapped_column(primary_key=True)
    event_type: Mapped[str] = mapped_column(String(48), index=True)
    actor_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    subject_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    details: Mapped[dict] = mapped_column(JSON, default=dict)
    prev_hash: Mapped[str] = mapped_column(String(64))
    entry_hash: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime, default=server_now)


class LedgerHead(Base):
    """Single row holding the hash of the newest ledger entry. Every append first updates this row, which
    holds its row lock until commit, so two concurrent appends can never link to the same previous entry."""
    __tablename__ = "ledger_head"
    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    entry_hash: Mapped[str] = mapped_column(String(64))
    seq: Mapped[int] = mapped_column(Integer, default=0)
