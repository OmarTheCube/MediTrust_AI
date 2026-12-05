"""Redis cache for physician search: hits, and every change that must drop cached results (app/cache.py).

Uses an in-memory stand-in for Redis with the four commands the cache calls, so the tests never touch a real
Redis server.
"""
import logging
import uuid
from datetime import date, timedelta

import pytest
from fastapi.testclient import TestClient

from app import cache
from app.config import settings
from app.db import SessionLocal
from app.main import app
from app.models import ACTIVE, PhysicianProfile, Slot, User
from app.search import find_physicians
from app.security import create_token, hash_password

client = TestClient(app)


class FakeRedis:
    def __init__(self):
        self.data, self.expiry, self.calls = {}, {}, 0

    def get(self, key):
        self.calls += 1
        return self.data.get(key)

    def set(self, key, value, ex=None):
        self.calls += 1
        self.data[key], self.expiry[key] = value, ex

    def incr(self, key):
        self.calls += 1
        self.data[key] = str(int(self.data.get(key, "0")) + 1)
        return int(self.data[key])

    def ping(self):
        return True


class DeadRedis(FakeRedis):
    def get(self, key):
        self.calls += 1
        raise ConnectionError("connection refused")

    set = incr = ping = get


def _use(monkeypatch, fake):
    monkeypatch.setattr(settings, "redis_url", "redis://fake:6379/0")
    monkeypatch.setattr(cache, "_client", fake)
    monkeypatch.setattr(cache, "_client_url", "redis://fake:6379/0")
    monkeypatch.setattr(cache, "_skip_until", 0.0)
    return fake


@pytest.fixture
def redis(monkeypatch):
    return _use(monkeypatch, FakeRedis())


def _user(role, **extra):
    n = uuid.uuid4().hex[:8]
    with SessionLocal() as db:
        u = User(email=f"cache-{n}@meditrust-test.com", phone=f"+2017{int(n, 16) % 10**8:08d}",
                 password_hash=hash_password("Passw0rd!"), full_name=f"Cache {role} {n}", role=role,
                 status=ACTIVE, national_id=extra.pop("national_id", None), **extra)
        db.add(u)
        db.flush()
        if role == "physician":
            db.add(PhysicianProfile(user_id=u.id, specialty="Cardiology", cert_status="approved",
                                    consultation_fee=300))
        db.commit()
        db.refresh(u)
        return u, create_token(u)


def H(tok):
    return {"Authorization": f"Bearer {tok}"}


@pytest.fixture
def world():
    """A physician with two free slots tomorrow in a city of their own, a patient and an admin."""
    city = f"CacheCity{uuid.uuid4().hex[:6]}"
    admin, a_tok = _user("admin")
    doctor, d_tok = _user("physician")
    patient, p_tok = _user("patient")
    h = client.post("/admin/hospitals", headers=H(a_tok),
                    json={"name": "Cache Hospital", "city": city, "rooms": ["R1"]})
    assert h.status_code == 200, h.text
    room_id = h.json()["rooms"][0]["id"]
    r = client.post("/physicians/me/slots", headers=H(d_tok),
                    json={"room_id": room_id, "date": (date.today() + timedelta(days=1)).isoformat(),
                          "start_time": "09:00", "end_time": "10:00", "duration_minutes": 30})
    assert r.status_code == 200 and r.json()["created"] == 2, r.text
    return {"city": city, "doctor": doctor, "d_tok": d_tok, "patient": patient, "p_tok": p_tok,
            "a_tok": a_tok, "room_id": room_id, "slots": [s["id"] for s in r.json()["slots"]]}


def search(w, **params):
    r = client.get("/physicians", headers=H(w["p_tok"]), params={"city": w["city"], **params})
    assert r.status_code == 200, r.text
    return r.headers["X-Cache"], r.json()


def test_second_search_is_served_from_redis(redis, world):
    first_source, first = search(world)
    second_source, second = search(world)
    assert (first_source, second_source) == ("MISS", "HIT")
    assert first == second and [c["id"] for c in first] == [world["doctor"].id]
    assert set(redis.expiry.values()) == {settings.search_cache_seconds}
    # Different filters are cached separately.
    assert search(world, sort="name")[0] == "MISS"
    assert search(world, sort="name")[0] == "HIT"


def test_booking_a_slot_drops_cached_results(redis, world):
    search(world)
    assert search(world)[0] == "HIT"
    first_slot = search(world)[1][0]["next_free_slot"]["id"]
    r = client.post("/appointments", headers=H(world["p_tok"]), json={"slot_id": first_slot})
    assert r.status_code == 200, r.text
    source, cards = search(world)
    assert source == "MISS"                                   # the bulk UPDATE that holds the slot counted
    assert cards[0]["next_free_slot"]["id"] == world["slots"][1]


def test_profile_change_drops_cached_results(redis, world):
    search(world)
    r = client.put("/physicians/me/profile", headers=H(world["d_tok"]), json={"consultation_fee": 450})
    assert r.status_code == 200, r.text
    source, cards = search(world)
    assert source == "MISS" and cards[0]["consultation_fee"] == 450


def test_new_slots_drop_cached_results(redis, world):
    later = (date.today() + timedelta(days=3)).isoformat()
    assert search(world, date=later)[1] == []
    r = client.post("/physicians/me/slots", headers=H(world["d_tok"]),
                    json={"room_id": world["room_id"], "date": later, "start_time": "12:00", "end_time": "12:30",
                          "duration_minutes": 30})
    assert r.status_code == 200, r.text
    source, cards = search(world, date=later)
    assert source == "MISS" and [c["id"] for c in cards] == [world["doctor"].id]


def test_blocking_a_physician_removes_them_at_once(redis, world):
    search(world)
    r = client.post(f"/admin/users/{world['doctor'].id}/block", headers=H(world["a_tok"]))
    assert r.status_code == 200, r.text
    assert search(world) == ("MISS", [])


def test_unrelated_writes_keep_the_cache(redis, world):
    search(world)
    with SessionLocal() as db:                                # a patient renames themselves
        db.get(User, world["patient"].id).full_name = "Someone Else"
        db.commit()
    with SessionLocal() as db:                                # a physician change that is rolled back
        db.get(PhysicianProfile, world["doctor"].id).bio = "never saved"
        db.flush()
        db.rollback()
    assert search(world)[0] == "HIT"


def test_rolled_back_savepoint_keeps_the_outer_change(redis, world):
    search(world)
    with SessionLocal() as db:
        db.get(Slot, world["slots"][1]).state = "closed"
        db.flush()
        nested = db.begin_nested()
        nested.rollback()
        db.commit()
    source, cards = search(world)
    assert source == "MISS"
    assert cards[0]["next_free_slot"]["id"] == world["slots"][0]


def test_chatbot_search_uses_the_cache_too(redis, world):
    with SessionLocal() as db:
        find_physicians(db)
        calls = redis.calls
        cards = find_physicians(db)
    assert redis.calls == calls + 2                           # generation + entry: no database search
    assert any(c["id"] == world["doctor"].id for c in cards)


def test_search_works_when_redis_is_down(monkeypatch, world, caplog):
    dead = _use(monkeypatch, DeadRedis())
    with caplog.at_level(logging.WARNING, logger="meditrust.cache"):
        first = search(world)
        calls = dead.calls
        second = search(world)
    assert first[0] == second[0] == "BYPASS"
    assert [c["id"] for c in first[1]] == [world["doctor"].id] and first[1] == second[1]
    assert dead.calls == calls                                # Redis is left alone for a while after a failure
    assert len([r for r in caplog.records if "Redis unavailable" in r.getMessage()]) == 1
    assert "unavailable" in client.get("/health").json()["search_cache"]


def test_cache_off_without_redis_url(monkeypatch, world):
    monkeypatch.setattr(settings, "redis_url", "")
    assert search(world)[0] == "OFF"
    assert client.get("/health").json()["search_cache"] == "off"
