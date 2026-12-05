"""Hospitals and their rooms, managed by administrators. Physicians open appointment slots in these rooms, so
a hospital or room with slots cannot be deleted. The functions do not commit; the router does."""
from sqlalchemy import exists, select
from sqlalchemy.orm import Session

from . import ledger
from .errors import NotFound, Refused
from .models import Hospital, Room, Slot, User


def _hospital(db: Session, hid: int) -> Hospital:
    h = db.get(Hospital, hid)
    if h is None:
        raise NotFound("Not found")
    return h


def create_hospital(db: Session, admin: User, name: str, city: str, address: str, rooms: list[str]) -> Hospital:
    h = Hospital(name=name.strip(), city=city.strip(), address=address.strip())
    h.rooms = [Room(name=r.strip()) for r in rooms if r.strip()]
    db.add(h)
    db.flush()
    ledger.append(db, "HOSPITAL_CREATED", admin.id, None, hospital_id=h.id)
    return h


def update_hospital(db: Session, admin: User, hid: int, name: str, city: str, address: str) -> Hospital:
    h = _hospital(db, hid)
    h.name, h.city, h.address = name.strip(), city.strip(), address.strip()
    ledger.append(db, "HOSPITAL_UPDATED", admin.id, None, hospital_id=h.id)
    return h


def delete_hospital(db: Session, admin: User, hid: int) -> None:
    h = _hospital(db, hid)
    if db.scalar(select(exists().where(Slot.room_id == Room.id, Room.hospital_id == hid))):
        raise Refused("This hospital has scheduled slots; remove them first")
    db.delete(h)
    ledger.append(db, "HOSPITAL_DELETED", admin.id, None, hospital_id=hid)


def add_room(db: Session, admin: User, hid: int, name: str) -> Hospital:
    h = _hospital(db, hid)
    room = Room(name=name.strip())
    h.rooms.append(room)
    db.flush()
    ledger.append(db, "ROOM_CREATED", admin.id, None, hospital_id=h.id, room_id=room.id)
    return h


def delete_room(db: Session, admin: User, rid: int) -> Hospital:
    r = db.get(Room, rid)
    if r is None:
        raise NotFound("Not found")
    if db.scalar(select(Slot.id).where(Slot.room_id == rid).limit(1)):
        raise Refused("This room has scheduled slots")
    h = r.hospital
    db.delete(r)
    ledger.append(db, "ROOM_DELETED", admin.id, None, hospital_id=h.id, room_id=rid)
    return h
