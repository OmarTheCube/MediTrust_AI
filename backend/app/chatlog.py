"""Append-only chat transcripts, kept on the server for the legal record.

    storage/chats/patient_<patient id>/
        assistant_<conversation id>.jsonl   one chatbot conversation
        physician_<physician id>.jsonl      everything the patient and that physician wrote to each other
        files/                              documents the patient sent to physicians

Every line is one JSON record. The first line of a file names the patient (and the physician). Each record
carries the hash of the line before it ("prev") and its own ("hash"), so an edited, removed or reordered
line breaks the chain: `python -m app.maintenance verify-chats` checks every file.

Records are only ever appended. Conversations between a patient and a physician (and the documents sent in
them) are permanent: nothing in the app deletes them. A patient may delete their own chatbot conversations;
the ledger then records that a deletion happened, without the content.
"""
import hashlib
import json
import os
import re
import threading
from pathlib import Path

from .config import settings
from .models import server_now

CHATS_DIR = "chats"
GENESIS = "0" * 64
CONVERSATION_ID = re.compile(r"^[0-9a-f]{32}$")

_locks: dict[Path, threading.Lock] = {}
_locks_guard = threading.Lock()


def patient_dir(patient_id: int) -> Path:
    return settings.storage_dir / CHATS_DIR / f"patient_{int(patient_id)}"


def files_folder(patient_id: int) -> str:
    """Folder for attachments, relative to the storage folder (for Upload.store)."""
    return f"{CHATS_DIR}/patient_{int(patient_id)}/files"


def assistant_path(patient_id: int, conversation_id: str) -> Path:
    if not CONVERSATION_ID.match(conversation_id):
        raise ValueError("bad conversation id")
    return patient_dir(patient_id) / f"assistant_{conversation_id}.jsonl"


def physician_path(patient_id: int, physician_id: int) -> Path:
    return patient_dir(patient_id) / f"physician_{int(physician_id)}.jsonl"


def _lock(path: Path) -> threading.Lock:
    with _locks_guard:
        return _locks.setdefault(path, threading.Lock())


def _digest(record: dict) -> str:
    body = json.dumps({k: v for k, v in record.items() if k != "hash"}, sort_keys=True, ensure_ascii=False,
                      separators=(",", ":"), default=str)
    return hashlib.sha256(body.encode("utf-8")).hexdigest()


def _last_hash(path: Path) -> str:
    last = b""
    with path.open("rb") as f:
        for line in f:
            if line.strip():
                last = line
    return json.loads(last)["hash"] if last else GENESIS


def append(path: Path, record: dict, header: dict | None = None) -> dict:
    """Append one record. When the file does not exist yet, [header] is written first."""
    with _lock(path):
        path.parent.mkdir(parents=True, exist_ok=True)
        lines = []
        prev = _last_hash(path) if path.is_file() else GENESIS
        if prev == GENESIS and header is not None:
            h = {"type": "conversation", "at": server_now().isoformat(), **header, "prev": prev}
            h["hash"] = _digest(h)
            lines.append(h)
            prev = h["hash"]
        rec = {"at": server_now().isoformat(), **record, "prev": prev}
        rec["hash"] = _digest(rec)
        lines.append(rec)
        with path.open("a", encoding="utf-8") as f:
            for line in lines:
                f.write(json.dumps(line, ensure_ascii=False, default=str) + "\n")
            f.flush()
            os.fsync(f.fileno())
        return rec


def read(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    with _lock(path):
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def delete_assistant(patient_id: int, conversation_id: str) -> bool:
    """Remove one chatbot transcript at the patient's request. True if there was one. Only chatbot
    conversations can be deleted; physician conversations are permanent."""
    if not CONVERSATION_ID.match(conversation_id):
        return False
    path = assistant_path(patient_id, conversation_id)
    with _lock(path):
        if path.is_file():
            path.unlink()
            return True
    return False


def assistant_conversations(patient_id: int) -> list[dict]:
    """The patient's saved chatbot conversations, newest first."""
    out = []
    for path in patient_dir(patient_id).glob("assistant_*.jsonl"):
        records = read(path)
        messages = [r for r in records if r.get("type") == "message"]
        first = next((r["text"] for r in messages if r["role"] == "user"), "")
        out.append({"id": path.stem.removeprefix("assistant_"),
                    "started_at": records[0]["at"] if records else None,
                    "last_at": records[-1]["at"] if records else None,
                    "messages": len(messages),
                    "title": first[:80] + ("..." if len(first) > 80 else "")})
    return sorted(out, key=lambda c: c["last_at"] or "", reverse=True)


def verify(path: Path) -> str | None:
    """None when the chain is intact, otherwise what is wrong and where."""
    prev = GENESIS
    for n, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
        if not line.strip():
            continue
        try:
            rec = json.loads(line)
        except json.JSONDecodeError:
            return f"line {n} is not valid JSON"
        if rec.get("prev") != prev:
            return f"line {n} does not follow line {n - 1}"
        if rec.get("hash") != _digest(rec):
            return f"line {n} was changed"
        prev = rec["hash"]
    return None


def verify_all() -> tuple[int, list[str]]:
    """Check every transcript. Returns (files checked, problems)."""
    root = settings.storage_dir / CHATS_DIR
    problems, count = [], 0
    for path in sorted(root.glob("patient_*/*.jsonl")) if root.is_dir() else []:
        count += 1
        problem = verify(path)
        if problem:
            problems.append(f"{path.relative_to(root).as_posix()}: {problem}")
    return count, problems
