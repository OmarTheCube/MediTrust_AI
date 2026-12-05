"""Redis cache for physician search.

Search results are the same for every signed-in user, so one cached copy per set of filters serves everyone,
across every server process sharing the same Redis.

Keeping it correct: keys carry a generation number stored in Redis. Any committed write that could change a
search result (a physician's name, status or profile, a slot, a rating, a hospital or room) increments the
generation, so every older entry stops being read at once and expires on its own. The check runs on the
SQLAlchemy session, so every write path is covered, including bulk UPDATEs such as holding a slot for a
booking, without each endpoint having to remember it. Entries also expire after SEARCH_CACHE_SECONDS, because
a slot leaves search when its start time passes, which no write announces.

Redis is optional. With REDIS_URL empty the cache is off; if Redis stops answering, search reads the database
and the cache is skipped for a while, so a Redis outage never breaks search.
"""
import hashlib
import json
import logging
import threading
import time
from typing import Any, Callable

from sqlalchemy import event, inspect
from sqlalchemy.orm import Session

from .config import settings

log = logging.getLogger("meditrust.cache")

PREFIX = "meditrust:physician-search:"
GENERATION_KEY = PREFIX + "generation"
TIMEOUT_SECONDS = 0.5
# Tables whose rows appear in, or decide, physician search results.
SEARCH_TABLES = {"physician_profiles", "slots", "ratings", "hospitals", "rooms"}
# For users, only physicians matter, and only these columns (not, for example, login bookkeeping).
SEARCH_USER_COLUMNS = ("full_name", "status", "role")
_CHANGED = "physician_search_changed"

HIT, MISS, OFF, BYPASS = "HIT", "MISS", "OFF", "BYPASS"

_lock = threading.Lock()
_client = None
_client_url = None
_skip_until = 0.0


def _redis():
    """The Redis client, or None when the cache is off or Redis recently failed."""
    global _client, _client_url
    if not settings.redis_url or time.monotonic() < _skip_until:
        return None
    with _lock:
        if _client is None or _client_url != settings.redis_url:
            try:
                import redis
            except ImportError:
                _failed("the 'redis' package is not installed (pip install redis)")
                return None
            _client = redis.Redis.from_url(settings.redis_url, socket_connect_timeout=TIMEOUT_SECONDS,
                                           socket_timeout=TIMEOUT_SECONDS, decode_responses=True)
            _client_url = settings.redis_url
        return _client


def _failed(reason: Any) -> None:
    """Skip Redis for one cache lifetime: entries written before a missed invalidation have expired by then."""
    global _skip_until
    now = time.monotonic()
    if now >= _skip_until:
        log.warning("Redis unavailable (%s); physician search reads the database for %ss",
                    reason, settings.search_cache_seconds)
    _skip_until = now + max(settings.search_cache_seconds, 1)


def _key(generation: str, params: dict) -> str:
    digest = hashlib.sha256(json.dumps(params, sort_keys=True, default=str).encode("utf-8")).hexdigest()[:32]
    return f"{PREFIX}{generation}:{digest}"


def cached_search(params: dict, compute: Callable[[], list]) -> tuple[list, str]:
    """Search results for `params`, from Redis when possible. Returns (results, HIT | MISS | OFF | BYPASS)."""
    client = _redis()
    if client is None:
        return compute(), OFF if not settings.redis_url else BYPASS
    try:
        key = _key(client.get(GENERATION_KEY) or "0", params)
        raw = client.get(key)
    except Exception as exc:  # any Redis failure: fall back to the database
        _failed(exc)
        return compute(), BYPASS
    if raw is not None:
        return json.loads(raw), HIT
    results = compute()
    try:
        client.set(key, json.dumps(results), ex=max(settings.search_cache_seconds, 1))
    except Exception as exc:
        _failed(exc)
    return results, MISS


def invalidate() -> None:
    """Drop every cached search result (all processes)."""
    client = _redis()
    if client is None:
        return
    try:
        client.incr(GENERATION_KEY)
    except Exception as exc:
        _failed(exc)


def status() -> str:
    if not settings.redis_url:
        return "off"
    client = _redis()
    if client is None:
        return "redis unavailable (retrying soon)"
    try:
        client.ping()
        return "redis ok"
    except Exception as exc:
        _failed(exc)
        return f"redis unavailable: {exc}"


# ------------------------------------------------------------------ invalidation on commit
def _affects_search(obj, added_or_deleted: bool) -> bool:
    table = getattr(obj, "__tablename__", None)
    if table in SEARCH_TABLES:
        return True
    if table != "users":
        return False
    from .models import PHYSICIAN
    if added_or_deleted:
        return obj.role == PHYSICIAN
    state = inspect(obj)
    changed = any(state.attrs[name].history.has_changes() for name in SEARCH_USER_COLUMNS)
    was_physician = PHYSICIAN in (state.attrs.role.history.deleted or ())
    return changed and (obj.role == PHYSICIAN or was_physician)


@event.listens_for(Session, "before_flush")
def _note_changes(session, flush_context, instances):
    if session.info.get(_CHANGED):
        return
    if (any(_affects_search(o, True) for o in (*session.new, *session.deleted))
            or any(_affects_search(o, False) for o in session.dirty)):
        session.info[_CHANGED] = True


@event.listens_for(Session, "do_orm_execute")
def _note_bulk_changes(orm_execute_state):
    # Bulk statements such as update(Slot) bypass the unit of work, so before_flush never sees them.
    if orm_execute_state.is_update or orm_execute_state.is_delete or orm_execute_state.is_insert:
        table = getattr(orm_execute_state.statement, "table", None)
        if getattr(table, "name", None) in SEARCH_TABLES:
            orm_execute_state.session.info[_CHANGED] = True


@event.listens_for(Session, "after_commit")
def _invalidate_after_commit(session):
    if session.info.pop(_CHANGED, False):
        invalidate()


@event.listens_for(Session, "after_transaction_end")
def _forget_after_rollback(session, transaction):
    # Only the outermost transaction: rolling back a savepoint keeps the outer transaction's changes. After a
    # commit the flag is already gone (after_commit runs first); after a rollback nothing changed.
    if transaction.parent is None:
        session.info.pop(_CHANGED, None)
