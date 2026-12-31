"""The policy system.

Tarnfield's has an API that can create and read records. It was not described as able to update or delete, so
the product never assumes it can: a corrected submission is a new record that names the one it replaces.

`StandInPolicySystem` keeps its records in a separate database file, as a separate system would, and logs
every call so the demo can show exactly when it was written to or read.
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Callable, Protocol

from ..db import Database, dumps

SCHEMA = """
CREATE TABLE IF NOT EXISTS records (id TEXT PRIMARY KEY, kind TEXT NOT NULL, insured TEXT, payload_json TEXT NOT NULL, created_by TEXT NOT NULL, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS calls (id INTEGER PRIMARY KEY AUTOINCREMENT, at TEXT NOT NULL, method TEXT NOT NULL, what TEXT NOT NULL, caller TEXT NOT NULL, ok INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS switches (name TEXT PRIMARY KEY, value TEXT NOT NULL);
"""

# Invented history, so that reading before writing has something to find.
EARLIER = [
    ("PS-204417", "Orrin Cold Storage LLC", "2025-11-18", {"insured": "Orrin Cold Storage LLC", "broker": "Orchard Risk", "decision": "decline", "decided": "2025-11-18", "note": "Ammonia refrigeration"}),
    ("PS-198850", "Ridgeway Foods, Inc.", "2024-01-09", {"insured": "Ridgeway Foods, Inc.", "broker": "Carrow Partners", "decision": "quote", "decided": "2024-01-09", "note": "Quoted, not taken up"}),
]


class PolicySystemDown(RuntimeError):
    pass


class PolicySystem(Protocol):
    label: str
    is_stand_in: bool

    def create(self, kind: str, payload: dict, caller: str) -> str: ...
    def read(self, record_id: str, caller: str) -> dict | None: ...
    def find(self, insured: str, caller: str) -> list[dict]: ...


class StandInPolicySystem:
    label = "Policy system (stand-in)"
    is_stand_in = True

    def __init__(self, path: Path, now: Callable[[], datetime]):
        self.db = Database.__new__(Database)
        _open(self.db, path)
        self._now = now
        with self.db.tx() as c:
            for rid, insured, day, payload in EARLIER:
                c.execute("INSERT OR IGNORE INTO records VALUES (?,?,?,?,?,?)", (rid, "decision", insured, dumps(payload), "history", f"{day}T17:00:00+00:00"))

    # --- the API the product uses

    def create(self, kind: str, payload: dict, caller: str) -> str:
        self._guard("POST /records", payload.get("insured") or "", caller)
        with self.db.tx() as c:
            n = c.execute("SELECT COUNT(*) FROM records").fetchone()[0]
            rid = f"PS-{300100 + n}"
            c.execute("INSERT INTO records VALUES (?,?,?,?,?,?)", (rid, kind, payload.get("insured"), dumps(payload), caller, self._now().isoformat(timespec="seconds")))
            self._log(c, "POST /records", f"{rid}, {kind}", caller, True)
        return rid

    def read(self, record_id: str, caller: str) -> dict | None:
        self._guard(f"GET /records/{record_id}", "", caller)
        row = self.db.one("SELECT * FROM records WHERE id = ?", record_id)
        with self.db.tx() as c:
            self._log(c, f"GET /records/{record_id}", "found" if row else "not found", caller, True)
        return _record(row) if row else None

    def find(self, insured: str, caller: str) -> list[dict]:
        from ..domain.fields import same_name

        self._guard("GET /records?insured=", insured, caller)
        rows = [r for r in self.db.all("SELECT * FROM records WHERE kind = 'decision' ORDER BY created_at DESC") if r["insured"] and same_name(r["insured"], insured)]
        with self.db.tx() as c:
            self._log(c, "GET /records?insured=", f"{insured}: {len(rows)} found", caller, True)
        return [_record(r) for r in rows]

    # --- controls on the stand-in itself, for demonstrating an outage

    @property
    def available(self) -> bool:
        row = self.db.one("SELECT value FROM switches WHERE name = 'available'")
        return row is None or row["value"] == "yes"

    def set_available(self, yes: bool) -> None:
        with self.db.tx() as c:
            c.execute("INSERT INTO switches VALUES ('available', ?) ON CONFLICT(name) DO UPDATE SET value = excluded.value", ("yes" if yes else "no",))

    def records(self) -> list[dict]:
        return [_record(r) for r in self.db.all("SELECT * FROM records ORDER BY created_at DESC, id DESC")]

    def calls(self) -> list[dict]:
        return self.db.all("SELECT * FROM calls ORDER BY id DESC LIMIT 200")

    def _guard(self, method: str, what: str, caller: str) -> None:
        if not self.available:
            with self.db.tx() as c:
                self._log(c, method, what or "no answer", caller, False)
            raise PolicySystemDown("The policy system is not answering.")

    def _log(self, c, method: str, what: str, caller: str, ok: bool) -> None:
        c.execute("INSERT INTO calls (at, method, what, caller, ok) VALUES (?,?,?,?,?)", (self._now().isoformat(timespec="seconds"), method, what, caller, int(ok)))


def _open(db: Database, path: Path) -> None:
    import threading

    db.path = str(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    db._local, db._write_lock = threading.local(), threading.RLock()
    with db.tx() as c:
        for statement in SCHEMA.split(";"):
            if statement.strip():
                c.execute(statement)


def _record(row: dict) -> dict:
    return {**{k: row[k] for k in ("id", "kind", "insured", "created_by", "created_at")}, "payload": json.loads(row["payload_json"])}
