"""The append-only event log.

Every change to a file goes through `append`, inside the same transaction as the change. Each entry
carries the hash of the one before it, so an edited, removed or reordered entry breaks the chain.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import dataclass

from .clock import Clock, utcnow
from .db import Database, dumps, insert

GENESIS = "0" * 64


@dataclass(frozen=True)
class Actor:
    kind: str            # person | agent | system
    id: str
    name: str
    role: str | None = None


SYSTEM = Actor("system", "system", "First Read")


def _digest(prev: str, body: dict) -> str:
    return hashlib.sha256((prev + dumps(body)).encode()).hexdigest()


def append(conn: sqlite3.Connection, clock: Clock, actor: Actor, type_: str, summary: str,
           submission_id: str | None = None, payload: dict | None = None) -> int:
    last = conn.execute("SELECT hash FROM events ORDER BY seq DESC LIMIT 1").fetchone()
    prev = last[0] if last else GENESIS
    body = {
        "submission_id": submission_id,
        "at": clock.now().isoformat(timespec="milliseconds"),
        "recorded_at": utcnow().isoformat(timespec="milliseconds"),
        "actor_kind": actor.kind, "actor_id": actor.id, "actor_name": actor.name, "actor_role": actor.role,
        "type": type_, "summary": summary, "payload_json": dumps(payload or {}),
    }
    return insert(conn, "events", **body, prev_hash=prev, hash=_digest(prev, body))


def verify_chain(db: Database) -> dict:
    """Recompute every hash. Returns the first entry that does not match, if any."""
    prev, count = GENESIS, 0
    for e in db.all("SELECT * FROM events ORDER BY seq"):
        body = {k: e[k] for k in ("submission_id", "at", "recorded_at", "actor_kind", "actor_id", "actor_name",
                                  "actor_role", "type", "summary", "payload_json")}
        if e["prev_hash"] != prev or e["hash"] != _digest(prev, body):
            return {"ok": False, "entries": count, "broken_at": e["seq"]}
        prev, count = e["hash"], count + 1
    return {"ok": True, "entries": count, "broken_at": None, "head": prev}


def events_for(db: Database, submission_id: str, up_to: int | None = None) -> list[dict]:
    rows = db.all("SELECT * FROM events WHERE submission_id = ? AND seq <= ? ORDER BY seq",
                  submission_id, up_to if up_to is not None else 1 << 60)
    for r in rows:
        r["payload"] = json.loads(r.pop("payload_json"))
    return rows
