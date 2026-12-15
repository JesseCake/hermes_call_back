"""Pending call-backs, one JSON file per Hermes agent (profile): ``<agent's home>/call_back/pending.json``.

Every change happens under a file lock, so the gateway delivering them and a tool call adding one
(possibly in another process, such as ``hermes chat``) never lose each other's changes.
"""

from __future__ import annotations

import contextlib
import fcntl
import json
import os
import time
import uuid
from pathlib import Path
from typing import Iterator, Optional

MAX_DELAY_S = 24 * 3600  # further ahead than this is a job for Hermes' cron scheduler
# A call-back this late (the gateway was down when it fell due) is dropped: a stale "call me back in
# a minute" ringing an hour later is worse than none.
STALE_S = 10 * 60


def pending_path(home: Path) -> Path:
    return Path(home) / "call_back" / "pending.json"


@contextlib.contextmanager
def _locked(home: Path) -> Iterator[list]:
    """The pending list, locked; written back when the block ends without an error."""
    path = pending_path(home)
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path.with_suffix(".lock"), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            entries = json.loads(path.read_text()) if path.exists() else []
            if not isinstance(entries, list):
                entries = []
        except (OSError, ValueError):
            entries = []
        before = json.dumps(entries, sort_keys=True)
        yield entries
        if json.dumps(entries, sort_keys=True) != before:
            tmp = path.with_suffix(f".{os.getpid()}.tmp")
            tmp.write_text(json.dumps(entries, indent=1, ensure_ascii=False))
            os.replace(tmp, path)


def add(home: Path, *, platform: str, chat_id: str, message: str, seconds: float,
        now: Optional[float] = None) -> dict:
    now = time.time() if now is None else now
    entry = {"id": uuid.uuid4().hex[:8], "platform": platform, "chat_id": chat_id, "message": message,
             "due": now + seconds, "created": now}
    with _locked(home) as entries:
        entries.append(entry)
    return entry


def for_chat(home: Path, platform: str, chat_id: str) -> list[dict]:
    with _locked(home) as entries:
        return sorted((dict(e) for e in entries if e.get("platform") == platform and e.get("chat_id") == chat_id),
                      key=lambda e: e["due"])


def cancel(home: Path, platform: str, chat_id: str, which: str = "next") -> list[dict]:
    """Remove this chat's call-backs: ``next`` (the soonest), ``latest`` (the last one set), ``all``,
    or one id. Returns what was removed."""
    with _locked(home) as entries:
        mine = [e for e in entries if e.get("platform") == platform and e.get("chat_id") == chat_id]
        if which == "all":
            gone = mine
        elif which == "next":
            gone = sorted(mine, key=lambda e: e["due"])[:1]
        elif which == "latest":
            gone = sorted(mine, key=lambda e: e["created"])[-1:]
        else:
            gone = [e for e in mine if e.get("id") == which]
        ids = {e["id"] for e in gone}
        entries[:] = [e for e in entries if e.get("id") not in ids]
        return gone


def take_due(home: Path, now: Optional[float] = None) -> list[dict]:
    """Remove and return every call-back that has fallen due (or is ready to retry)."""
    now = time.time() if now is None else now
    with _locked(home) as entries:
        due = [e for e in entries if e.get("retry_at", e["due"]) <= now]
        ids = {e["id"] for e in due}
        entries[:] = [e for e in entries if e["id"] not in ids]
        return due


def put_back(home: Path, entry: dict) -> None:
    with _locked(home) as entries:
        entries.append(entry)


def next_due(home: Path) -> Optional[float]:
    with _locked(home) as entries:
        return min((e.get("retry_at", e["due"]) for e in entries), default=None)
