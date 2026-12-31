"""Loading and saving a file (one submission and everything attached to it).

`load(id, up_to=seq)` rebuilds the file exactly as it stood after audit entry `seq`. The product, the
decision snapshot and the audit view all use this one function.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

from .clock import OFFICE_TZ
from .db import Database, dumps, insert
from .domain.checks import Doc, Fact, Finding, Note, Review, review
from .domain.guide import Guide


class Originals:
    """Attachments kept byte for byte, named by their SHA-256."""

    def __init__(self, folder: Path):
        self.folder = folder
        folder.mkdir(parents=True, exist_ok=True)

    def put(self, data: bytes) -> str:
        digest = hashlib.sha256(data).hexdigest()
        path = self.folder / digest
        if not path.exists():
            path.write_bytes(data)
        return digest

    def get(self, digest: str) -> bytes:
        data = (self.folder / digest).read_bytes()
        if hashlib.sha256(data).hexdigest() != digest:
            raise RuntimeError(f"Stored original {digest[:12]} has changed on disk.")
        return data


@dataclass
class File:
    row: dict
    docs: list[Doc]                         # current versions
    all_docs: list[dict]                    # every version, with metadata
    facts: list[Fact]
    findings: list[Finding]
    notes: list[Note]
    packet: dict | None
    contents: dict[str, dict] = field(default_factory=dict, repr=False)

    def one(self, name: str) -> Fact | None:
        """The current value of a single field. Broker answers and corrections win, then the application, then anything else."""
        have = [f for f in self.facts if f.field == name and f.item_kind is None and f.value is not None]
        rank = {"broker_confirmed": 3, "person": 2, "stated": 1, "inferred": 0}
        types = {d.id: d.type for d in self.docs}
        return max(have, key=lambda f: (rank[f.basis], types.get(f.document_id) == "application", f.seq), default=None)


ALWAYS = 1 << 60


def load(db: Database, submission_id: str, up_to: int | None = None, with_contents: bool = False) -> File:
    limit = ALWAYS if up_to is None else up_to
    row = db.one("SELECT * FROM submissions WHERE id = ?", submission_id)
    if row is None:
        raise KeyError(submission_id)
    gone = {(s["table_name"], s["row_id"]) for s in db.all("SELECT table_name, row_id FROM supersessions WHERE event_seq <= ?", limit)}
    live = lambda table, rows: [r for r in rows if (table, str(r["id"])) not in gone]

    doc_rows = db.all("SELECT d.*, m.direction, m.at AS message_at FROM documents d JOIN messages m ON m.id = d.message_id "
                      "WHERE d.submission_id = ? AND d.event_seq <= ? ORDER BY d.event_seq, d.label", submission_id, limit)
    replaced = {d["replaces_id"] for d in doc_rows if d["replaces_id"]}
    facts_raw = live("facts", db.all("SELECT * FROM facts WHERE submission_id = ? AND event_seq <= ? ORDER BY id", submission_id, limit))
    types = {f["document_id"]: json.loads(f["value_json"]) for f in facts_raw if f["field"] == "document_type"}
    names = {d["id"]: d["filename"] for d in doc_rows}
    note_rows = live("notes", db.all("SELECT * FROM notes WHERE submission_id = ? AND event_seq <= ? ORDER BY id", submission_id, limit))
    aside = {n["document_id"] for n in note_rows if n["kind"] == "set_aside"}         # kept, shown, and left out of everything below
    contents, docs, all_docs = {}, [], []
    for d in doc_rows:
        content = d.pop("content_json")
        d["replaced"], d["set_aside"] = d["id"] in replaced, d["id"] in aside
        d["type"] = types.get(d["id"])
        d["is_email"] = d["media_type"] == "message/rfc822"
        all_docs.append(d)
        if d["replaced"] or d["set_aside"]:
            continue
        docs.append(Doc(d["id"], d["label"], d["filename"], d["is_email"], bool(d["readable"]), d["problem"], d["problem_detail"], d["version"], d["type"], d["event_seq"], d["message_id"] != doc_rows[0]["message_id"]))
        if with_contents and content:
            contents[d["id"]] = json.loads(content)
    people = {u["actor_id"]: u["actor_name"] for u in db.all("SELECT DISTINCT actor_id, actor_name FROM events WHERE submission_id = ?", submission_id)}
    facts = [Fact(id=f["id"], field=f["field"], value=json.loads(f["value_json"]), display=f["display"], basis=f["basis"], item_kind=f["item_kind"], item_no=f["item_no"],
                  rounding=f["rounding"], document_id=f["document_id"], document=names.get(f["document_id"]), place=f["place"], quote=f["quote"],
                  boxes=json.loads(f["boxes_json"] or "[]"), actor=people.get(f["actor_id"]), reason=f["reason"], seq=f["event_seq"])
             for f in facts_raw if f["field"] != "document_type" and f["document_id"] not in aside]
    findings = [Finding(f["clause_id"], f["result"], f["reason"], json.loads(f["evidence_json"]), f["source"], people.get(f["actor_id"]))
                for f in live("findings", db.all("SELECT * FROM findings WHERE submission_id = ? AND event_seq <= ? ORDER BY id", submission_id, limit))]
    notes = [Note(n["kind"], n["key"], json.loads(n["payload_json"]), n["document_id"], people.get(n["actor_id"]))
             for n in note_rows if n["kind"] == "set_aside" or n["document_id"] not in aside]
    p = db.one("SELECT * FROM packets WHERE submission_id = ? AND event_seq <= ? ORDER BY id DESC LIMIT 1", submission_id, limit)
    packet = {**json.loads(p["proposal_json"]), "id": p["id"], "run_id": p["run_id"], "seq": p["event_seq"], "created_at": p["created_at"]} if p else None
    return File(row, docs, all_docs, facts, findings, notes, packet, contents)


def review_of(f: File, guide: Guide, today: date) -> Review:
    return review(f.docs, f.facts, f.findings, f.notes, guide, today)


def day_of(iso: str) -> date:
    return datetime.fromisoformat(iso).astimezone(OFFICE_TZ).date()


# ---------------------------------------------------------------- writing


def add_fact(c: sqlite3.Connection, submission_id: str, fact: dict, seq: int, at: str, document_id: str | None, run_id: str | None = None, actor_id: str | None = None) -> int:
    boxes = fact.get("boxes") or ([{"span": fact["span"]}] if fact.get("span") else [])
    return insert(c, "facts", submission_id=submission_id, field=fact["field"], item_kind=fact.get("item_kind"), item_no=fact.get("item_no"),
                  value_json=dumps(fact["value"]), display=fact["display"], rounding=fact.get("rounding", 1), document_id=document_id, place=fact.get("place"),
                  quote=fact.get("quote"), boxes_json=dumps(boxes), basis=fact.get("basis", "stated"), actor_id=actor_id, run_id=run_id, reason=fact.get("reason"),
                  event_seq=seq, created_at=at)


def add_note(c: sqlite3.Connection, submission_id: str, note: dict, seq: int, at: str, document_id: str | None = None, run_id: str | None = None, actor_id: str | None = None) -> int:
    return insert(c, "notes", submission_id=submission_id, kind=note["kind"], key=note["key"], payload_json=dumps(note["payload"]), document_id=document_id,
                  actor_id=actor_id, run_id=run_id, event_seq=seq, created_at=at)


def supersede(c: sqlite3.Connection, table: str, ids: list[int], reason: str, seq: int) -> None:
    c.executemany("INSERT OR IGNORE INTO supersessions (table_name, row_id, reason, event_seq) VALUES (?,?,?,?)", [(table, str(i), reason, seq) for i in ids])
