"""SQLite storage.

Tables that make up the record (events, documents, facts, findings, packets, decisions) are
insert-only: triggers refuse UPDATE and DELETE. A correction is a new row plus a row in
`supersessions`, so the state at any earlier moment can always be rebuilt.
"""
from __future__ import annotations

import json
import sqlite3
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterator

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);

CREATE TABLE IF NOT EXISTS submissions (
  id TEXT PRIMARY KEY,
  source_message_id TEXT NOT NULL UNIQUE,
  subject TEXT NOT NULL,
  broker_firm TEXT NOT NULL,
  contact_name TEXT NOT NULL,
  contact_email TEXT NOT NULL,
  received_at TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN
    ('received','reading','with_assistant','waiting_on_broker','with_underwriter','referred','quoted','declined')),
  owner_id TEXT,
  first_response_at TEXT,
  referral_json TEXT,
  policy_record_id TEXT,
  earlier_records_json TEXT,
  version INTEGER NOT NULL DEFAULT 1,
  updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS messages (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  submission_id TEXT NOT NULL REFERENCES submissions(id),
  direction TEXT NOT NULL CHECK (direction IN ('in','out')),
  status TEXT NOT NULL CHECK (status IN ('received','draft','sent_simulated','discarded')),
  from_name TEXT, from_address TEXT, to_address TEXT,
  subject TEXT NOT NULL, body TEXT NOT NULL,
  internet_message_id TEXT UNIQUE, in_reply_to TEXT,
  agent_subject TEXT, agent_body TEXT, covers_json TEXT,
  drafted_by TEXT, approved_by TEXT, at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS documents (
  id TEXT PRIMARY KEY,
  submission_id TEXT NOT NULL REFERENCES submissions(id),
  label TEXT NOT NULL,
  message_id INTEGER NOT NULL REFERENCES messages(id),
  filename TEXT NOT NULL,
  media_type TEXT NOT NULL,
  sha256 TEXT NOT NULL,
  size_bytes INTEGER NOT NULL,
  version INTEGER NOT NULL,
  replaces_id TEXT,
  readable INTEGER NOT NULL,
  problem TEXT, problem_detail TEXT,
  content_json TEXT,
  event_seq INTEGER NOT NULL,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS facts (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  submission_id TEXT NOT NULL REFERENCES submissions(id),
  field TEXT NOT NULL,
  item_kind TEXT, item_no TEXT,
  value_json TEXT, display TEXT NOT NULL,
  rounding REAL NOT NULL DEFAULT 1,
  document_id TEXT, place TEXT, quote TEXT, boxes_json TEXT,
  basis TEXT NOT NULL CHECK (basis IN ('stated','inferred','person','broker_confirmed')),
  actor_id TEXT, run_id TEXT, reason TEXT,
  event_seq INTEGER NOT NULL,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS findings (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  submission_id TEXT NOT NULL REFERENCES submissions(id),
  clause_id TEXT NOT NULL,
  guide_version TEXT NOT NULL,
  result TEXT NOT NULL CHECK (result IN ('applies','does_not_apply','not_mentioned','cannot_tell')),
  reason TEXT NOT NULL,
  evidence_json TEXT NOT NULL,
  source TEXT NOT NULL CHECK (source IN ('agent','person')),
  actor_id TEXT, run_id TEXT,
  event_seq INTEGER NOT NULL,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS notes (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  submission_id TEXT NOT NULL REFERENCES submissions(id),
  kind TEXT NOT NULL,          -- something the reading step wants a person to see, or a person's clearance
  key TEXT NOT NULL,
  payload_json TEXT NOT NULL,
  document_id TEXT, actor_id TEXT, run_id TEXT,
  event_seq INTEGER NOT NULL,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS supersessions (
  table_name TEXT NOT NULL, row_id TEXT NOT NULL,
  reason TEXT NOT NULL, event_seq INTEGER NOT NULL,
  PRIMARY KEY (table_name, row_id)
);

CREATE TABLE IF NOT EXISTS packets (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  submission_id TEXT NOT NULL REFERENCES submissions(id),
  run_id TEXT NOT NULL,
  proposal_json TEXT NOT NULL,
  event_seq INTEGER NOT NULL,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS decisions (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  submission_id TEXT NOT NULL REFERENCES submissions(id),
  decision TEXT NOT NULL CHECK (decision IN ('quote','decline','refer')),
  actor_id TEXT NOT NULL, actor_role TEXT NOT NULL,
  rationale TEXT NOT NULL,
  suggestion TEXT, followed_suggestion INTEGER,
  refer_to TEXT,
  snapshot_json TEXT NOT NULL, snapshot_hash TEXT NOT NULL,
  event_seq INTEGER NOT NULL,
  created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS runs (
  id TEXT PRIMARY KEY,
  submission_id TEXT NOT NULL REFERENCES submissions(id),
  kind TEXT NOT NULL,
  mode TEXT NOT NULL, model TEXT NOT NULL,
  release_id TEXT NOT NULL, guide_version TEXT NOT NULL,
  status TEXT NOT NULL CHECK (status IN ('running','completed','failed','interrupted')),
  error TEXT,
  started_by TEXT NOT NULL,
  started_at TEXT NOT NULL, finished_at TEXT,
  input_tokens INTEGER NOT NULL DEFAULT 0, output_tokens INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS run_steps (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  run_id TEXT NOT NULL REFERENCES runs(id),
  agent TEXT NOT NULL, subject TEXT,
  kind TEXT NOT NULL CHECK (kind IN ('model','tool','check')),
  name TEXT NOT NULL,
  input_json TEXT, output_text TEXT,
  ok INTEGER NOT NULL, ms INTEGER NOT NULL,
  input_tokens INTEGER, output_tokens INTEGER,
  at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS model_responses (   -- raw responses, so a live run can be exported and replayed
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  run_id TEXT NOT NULL, conversation TEXT NOT NULL, turn INTEGER NOT NULL, response_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS views (              -- which sources a person opened before deciding
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  submission_id TEXT NOT NULL, user_id TEXT NOT NULL, document_id TEXT, place TEXT, at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS releases (
  id TEXT PRIMARY KEY,                          -- fingerprint of everything that shapes agent behaviour
  components_json TEXT NOT NULL,
  note TEXT NOT NULL,
  proposed_by TEXT NOT NULL, proposed_at TEXT NOT NULL,
  cuo_approved_by TEXT, cuo_approved_at TEXT,
  compliance_approved_by TEXT, compliance_approved_at TEXT
);

CREATE TABLE IF NOT EXISTS events (
  seq INTEGER PRIMARY KEY AUTOINCREMENT,
  submission_id TEXT,
  at TEXT NOT NULL, recorded_at TEXT NOT NULL,
  actor_kind TEXT NOT NULL CHECK (actor_kind IN ('person','agent','system')),
  actor_id TEXT NOT NULL, actor_name TEXT NOT NULL, actor_role TEXT,
  type TEXT NOT NULL, summary TEXT NOT NULL, payload_json TEXT NOT NULL,
  prev_hash TEXT NOT NULL, hash TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS ix_events_sub ON events(submission_id, seq);
CREATE INDEX IF NOT EXISTS ix_facts_sub ON facts(submission_id);
CREATE INDEX IF NOT EXISTS ix_steps_run ON run_steps(run_id);
"""

INSERT_ONLY = ("events", "documents", "facts", "findings", "notes", "supersessions", "packets", "decisions")


def dumps(value: Any) -> str:
    """Canonical JSON: the same content always gives the same bytes, so it can be hashed."""
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, default=str)


class Database:
    """One writer at a time, any number of readers. Enough for a team of 25 on one server."""

    def __init__(self, path: Path | str):
        self.path = str(path)
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self._local = threading.local()
        self._write_lock = threading.RLock()
        with self.tx() as c:
            c.executescript(SCHEMA)
            for table in INSERT_ONLY:
                for op in ("UPDATE", "DELETE"):
                    c.execute(
                        f"CREATE TRIGGER IF NOT EXISTS {table}_no_{op.lower()} BEFORE {op} ON {table} "
                        f"BEGIN SELECT RAISE(ABORT, '{table} is append-only'); END"
                    )

    def _conn(self) -> sqlite3.Connection:
        conn = getattr(self._local, "conn", None)
        if conn is None:
            conn = sqlite3.connect(self.path, timeout=30, isolation_level=None)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA journal_mode=WAL")
            conn.execute("PRAGMA foreign_keys=ON")
            self._local.conn = conn
        return conn

    @contextmanager
    def tx(self) -> Iterator[sqlite3.Connection]:
        """A write transaction. Nested calls on the same thread join the outer transaction."""
        with self._write_lock:
            conn = self._conn()
            if conn.in_transaction:
                yield conn
                return
            conn.execute("BEGIN IMMEDIATE")
            try:
                yield conn
            except BaseException:
                conn.rollback()
                raise
            else:
                if conn.in_transaction:
                    conn.commit()

    def all(self, sql: str, *args) -> list[dict]:
        return [dict(r) for r in self._conn().execute(sql, args)]

    def one(self, sql: str, *args) -> dict | None:
        row = self._conn().execute(sql, args).fetchone()
        return dict(row) if row else None

    def close(self) -> None:
        conn = getattr(self._local, "conn", None)
        if conn is not None:
            conn.close()
            self._local.conn = None


def insert(conn: sqlite3.Connection, table: str, **values) -> int:
    cols = ", ".join(values)
    marks = ", ".join("?" for _ in values)
    return conn.execute(f"INSERT INTO {table} ({cols}) VALUES ({marks})", tuple(values.values())).lastrowid
