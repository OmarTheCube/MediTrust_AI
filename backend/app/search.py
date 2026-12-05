"""Physician search: approved, active physicians as search cards, for the Find a doctor tab and the chatbot.

Design (see ARCHITECTURE.md):
  * Builder: `PhysicianQuery` assembles the database query one optional filter at a time (name, specialty,
    free time on a date, city), so each filter reads as one step instead of a nest of ifs.
  * Strategy: `SORTS` holds one ordering per `sort` value; a new ordering is one entry.
  * Proxy: `search()` puts the Redis cache (cache.py) in front of the database search. Callers cannot tell
    whether the answer came from Redis or from the database.
"""
from datetime import date, datetime, timedelta
from typing import Callable

from sqlalchemy import Select, and_, exists, func, select, tuple_
from sqlalchemy.orm import Session, selectinload

from . import cache
from .models import ACTIVE, PHYSICIAN, Hospital, PhysicianProfile, Rating, Room, Slot, User, server_now
from .serializers import physician_card, slot_out

SLOT_WITH_PLACE = selectinload(Slot.room).selectinload(Room.hospital)


class PhysicianQuery:
    """Builder for the search query. Every step is optional; empty values add no filter."""

    def __init__(self, now: datetime):
        self._now = now
        self._stmt = (select(User).join(PhysicianProfile, PhysicianProfile.user_id == User.id)
                      .where(User.role == PHYSICIAN, User.status == ACTIVE, PhysicianProfile.cert_status == "approved")
                      .options(selectinload(User.physician))
                      .order_by(User.id))   # PostgreSQL has no natural row order: ties must sort the same every time
        self._slot_filters: list = []

    def named(self, text: str | None) -> "PhysicianQuery":
        if text:
            self._stmt = self._stmt.where(User.full_name.ilike(f"%{text.strip()}%"))
        return self

    def in_specialty(self, specialty: str | None) -> "PhysicianQuery":
        if specialty:
            self._stmt = self._stmt.where(PhysicianProfile.specialty == specialty)
        return self

    def free_on(self, day: date | None) -> "PhysicianQuery":
        """Only physicians with a free slot on this day."""
        if day:
            start = datetime.combine(day, datetime.min.time())
            self._slot_filters += [Slot.start >= start, Slot.start < start + timedelta(days=1)]
        return self

    def in_city(self, city: str | None) -> "PhysicianQuery":
        """Only physicians with a free slot at a hospital in this city."""
        if city:
            self._slot_filters.append(Hospital.city == city)
        return self

    def build(self) -> Select:
        if not self._slot_filters:
            return self._stmt
        free_slot = and_(Slot.physician_id == User.id, Slot.state == "free", Slot.start > self._now,
                         *self._slot_filters)
        return self._stmt.where(exists(select(Slot.id).select_from(Slot).join(Room).join(Hospital).where(free_slot)))


# Sort strategies: a key function and its direction for each `sort` value. Unknown values keep the query order.
SORTS: dict[str, tuple[Callable[[dict], object], bool]] = {
    "rating": (lambda c: (c["rating"]["average"] or 0, c["rating"]["count"]), True),
    "name": (lambda c: c["full_name"], False),
    "soonest": (lambda c: c["next_free_slot"]["start"] if c["next_free_slot"] else "9999", False),
}


def _cards(db: Session, users: list[User], now: datetime) -> list[dict]:
    """Search cards with rating, next free slot and cities: one query each, instead of three per physician."""
    ids = [u.id for u in users]
    ratings = {pid: {"average": round(float(avg), 2) if avg else None, "count": int(n)}
               for pid, avg, n in db.execute(select(Rating.physician_id, func.avg(Rating.stars), func.count(Rating.id))
                                             .where(Rating.physician_id.in_(ids)).group_by(Rating.physician_id))}
    firsts = db.execute(select(Slot.physician_id, func.min(Slot.start)).where(
        Slot.physician_id.in_(ids), Slot.state == "free", Slot.start > now).group_by(Slot.physician_id)).all()
    next_slots = {s.physician_id: s for s in db.scalars(select(Slot).options(SLOT_WITH_PLACE).where(
        tuple_(Slot.physician_id, Slot.start).in_(firsts)))} if firsts else {}
    cities: dict[int, set[str]] = {}
    for pid, c in db.execute(select(Slot.physician_id, Hospital.city).join(Room, Room.id == Slot.room_id)
                             .join(Hospital).where(Slot.physician_id.in_(ids), Slot.start > now).distinct()):
        cities.setdefault(pid, set()).add(c)

    cards = []
    for u in users:
        card = physician_card(db, u, rating=ratings.get(u.id, {"average": None, "count": 0}))
        nxt = next_slots.get(u.id)
        card["next_free_slot"] = slot_out(nxt) if nxt else None
        card["cities"] = sorted(cities.get(u.id, ()))
        cards.append(card)
    return cards


def search_database(db: Session, q: str | None = None, specialty: str | None = None, city: str | None = None,
                    on_date: date | None = None, sort: str = "rating") -> list[dict]:
    """The search itself, straight from the database."""
    now = server_now()
    query = PhysicianQuery(now).named(q).in_specialty(specialty).free_on(on_date).in_city(city)
    users = list(db.scalars(query.build()))
    if not users:
        return []
    cards = _cards(db, users, now)
    if sort in SORTS:
        key, descending = SORTS[sort]
        cards.sort(key=key, reverse=descending)
    return cards


def search(db: Session, q: str | None = None, specialty: str | None = None, city: str | None = None,
           on_date: date | None = None, sort: str = "rating") -> tuple[list[dict], str]:
    """Search results and where they came from (cache.HIT, MISS, OFF or BYPASS)."""
    q = (q or "").strip() or None
    params = {"q": q, "specialty": specialty or None, "city": city or None,
              "date": on_date.isoformat() if on_date else None, "sort": sort}
    return cache.cached_search(params, lambda: search_database(db, q=q, specialty=specialty, city=city,
                                                               on_date=on_date, sort=sort))


def find_physicians(db: Session, **filters) -> list[dict]:
    """Search results only (the chatbot does not care where they came from)."""
    return search(db, **filters)[0]
