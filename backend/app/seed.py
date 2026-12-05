"""Seed the database.

  python -m app.seed --admin admin@meditrust.app Admin@12345   # create an administrator
  python -m app.seed --demo                                      # admin + hospitals + demo users + slots

Administrators cannot sign up through the app; they are inserted here (Chapter 3, Section 3.4.1).
"""
import argparse
from datetime import date, datetime, timedelta

from sqlalchemy import select

from . import ledger, schema
from .db import SessionLocal
from .models import (ACTIVE, ADMIN, CHILD, ELDER, PATIENT, PHYSICIAN, Certification, Hospital, PhysicianProfile,
                     Room, Slot, User, server_now)
from .security import hash_password

DEMO_PASSWORD = "Demo@12345"

HOSPITALS = [
    ("Cairo Medical Center", "Cairo", "12 Tahrir St, Downtown", ["Clinic 1", "Clinic 2", "Clinic 3"]),
    ("Alexandria General Hospital", "Alexandria", "45 Corniche Rd, Smouha", ["Room A", "Room B"]),
    ("Giza Specialized Clinics", "Giza", "8 Pyramids Rd, Haram", ["Suite 101", "Suite 102"]),
]
# (name, email, phone, specialty, national ID, years of experience, fee in EGP, index into HOSPITALS)
PHYSICIANS = [
    ("Dr. Mona Hassan", "mona.hassan@demo-meditrust.com", "+201000000101", "Hematology", "28507010112345", 12, 400, 0),
    ("Dr. Karim Adel", "karim.adel@demo-meditrust.com", "+201000000102", "Endocrinology", "28803152101236", 9, 350, 0),
    ("Dr. Sara Nabil", "sara.nabil@demo-meditrust.com", "+201000000103", "Cardiology", "29011200212348", 7, 500, 1),
    ("Dr. Omar Fathy", "omar.fathy@demo-meditrust.com", "+201000000104", "Internal Medicine", "28601250112341",
     15, 300, 2),
]


def _placeholder_phone(db) -> str:
    """Administrators sign in by email; the phone column is unique, so each gets its own placeholder."""
    n = 0
    while db.scalar(select(User.id).where(User.phone == f"+2000000{n:05d}")):
        n += 1
    return f"+2000000{n:05d}"


def create_admin(db, email: str, password: str, name: str = "System Administrator") -> User:
    u = db.scalar(select(User).where(User.email == email.lower()))
    if u:
        print(f"admin {email} already exists")
        return u
    u = User(full_name=name, email=email.lower(), phone=_placeholder_phone(db), password_hash=hash_password(password),
             role=ADMIN, status=ACTIVE, email_verified_at=server_now())
    db.add(u)
    db.flush()
    ledger.append(db, "ADMIN_INSERTED", None, u.id)
    print(f"created admin {email}")
    return u


def demo(db) -> None:
    create_admin(db, "admin@meditrust.app", "Admin@12345")
    if not db.scalar(select(Hospital.id).limit(1)):
        for name, city, addr, rooms in HOSPITALS:
            h = Hospital(name=name, city=city, address=addr)
            h.rooms = [Room(name=r) for r in rooms]
            db.add(h)
        db.flush()
    hospitals = list(db.scalars(select(Hospital).order_by(Hospital.id)))

    for name, email, phone, spec, nid, years, fee, h_idx in PHYSICIANS:
        if db.scalar(select(User.id).where(User.email == email)):
            continue
        u = User(full_name=name, email=email, phone=phone, password_hash=hash_password(DEMO_PASSWORD),
                 role=PHYSICIAN, status=ACTIVE, national_id=nid, email_verified_at=server_now())
        db.add(u)
        db.flush()
        db.add(PhysicianProfile(user_id=u.id, specialty=spec, years_experience=years, consultation_fee=fee,
                                cert_status="approved",
                                bio=f"{spec} consultant with {years} years of experience."))
        db.add(Certification(physician_id=u.id, title="Medical license (demo)", file_path="", filename="",
                             status="approved"))
        room = hospitals[h_idx].rooms[0]
        for d in range(1, 8):
            day = date.today() + timedelta(days=d)
            if day.weekday() == 4:  # Friday off
                continue
            t = datetime.combine(day, datetime.min.time()) + timedelta(hours=9)
            while t < datetime.combine(day, datetime.min.time()) + timedelta(hours=13):
                db.add(Slot(physician_id=u.id, room_id=room.id, start=t, end=t + timedelta(minutes=30)))
                t += timedelta(minutes=30)
        print(f"created physician {email} ({spec})")

    if not db.scalar(select(User.id).where(User.email == "patient@demo-meditrust.com")):
        # Not 29901011234567: the README demo registers a new patient with that specimen card.
        db.add(User(full_name="Laila Mostafa", email="patient@demo-meditrust.com", phone="+201000000201",
                    password_hash=hash_password(DEMO_PASSWORD), role=PATIENT, status=ACTIVE,
                    national_id="29505150101248", birth_date="1995-05-15", gender="female",
                    email_verified_at=server_now()))
        print("created patient patient@demo-meditrust.com")
    db.flush()
    laila = db.scalar(select(User.id).where(User.email == "patient@demo-meditrust.com"))
    if not db.scalar(select(User.id).where(User.email == "child@demo-meditrust.com")):
        # A child's account: no phone; national ID number from the birth certificate; Laila is the guardian
        # (her account acts for him from the Family tab).
        db.add(User(full_name="Youssef Mostafa", email="child@demo-meditrust.com", phone=None,
                    password_hash=hash_password(DEMO_PASSWORD), role=PATIENT, status=ACTIVE, account_type=CHILD,
                    national_id="31503140101235", birth_date="2015-03-14", gender="male",
                    guardian_email="patient@demo-meditrust.com", guardian_id=laila))
        print("created child patient child@demo-meditrust.com (guardian: patient@demo-meditrust.com)")
    if not db.scalar(select(User.id).where(User.email == "elder@demo-meditrust.com")):
        db.add(User(full_name="Mahmoud Mostafa", email="elder@demo-meditrust.com", phone=None,
                    password_hash=hash_password(DEMO_PASSWORD), role=PATIENT, status=ACTIVE, account_type=ELDER,
                    guardian_email="patient@demo-meditrust.com", guardian_id=laila))
        print("created elder patient elder@demo-meditrust.com (caregiver: patient@demo-meditrust.com)")
    db.commit()
    print(f"\nDemo password for every demo account: {DEMO_PASSWORD}  (admin: Admin@12345)")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--admin", nargs=2, metavar=("EMAIL", "PASSWORD"))
    ap.add_argument("--demo", action="store_true")
    args = ap.parse_args()
    schema.create()
    db = SessionLocal()
    try:
        if args.admin:
            create_admin(db, *args.admin)
            db.commit()
        if args.demo:
            demo(db)
        if not args.admin and not args.demo:
            ap.print_help()
    finally:
        db.close()


if __name__ == "__main__":
    main()
