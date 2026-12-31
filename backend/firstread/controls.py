"""Change control for the agents.

Everything that shapes what the agents do (model, effort, prompts, tools, checking code, guide, coded rules), and
the gate that decides who may quote, is hashed into one release ID. Agents run only under a release that the Chief Underwriting Officer and
Compliance have both approved. Edit a prompt or switch the model, restart, and the ID changes, so agents stop
until two people have looked. Every run records the release it ran under.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

from .audit import Actor, append
from .clock import Clock
from .config import Settings
from .db import Database, dumps, insert
from .domain.authority import User
from .domain.guide import Guide

PACKAGE = Path(__file__).parent
CODE = ["agents/loop.py", "agents/reader.py", "agents/guide_checker.py", "agents/packet_writer.py", "agents/rules_only.py", "agents/orchestrator.py",
        "domain/checks.py", "domain/fields.py", "domain/guide.py", "domain/authority.py", "ingestion/documents.py", "ingestion/evidence.py", "workflow.py"]


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# Taken once, when the program starts, so the release describes what is running and not what is on disk.
_LOADED = {
    **{f"{name} instructions": _sha((PACKAGE / f"agents/prompts/{file}.md").read_bytes())[:12]
       for name, file in (("Reader", "reader"), ("Guide checker", "guide_checker"), ("Packet writer", "packet_writer"))},
    "Tools and checks": _sha(b"".join((PACKAGE / f).read_bytes() for f in CODE))[:12],
}


def components(settings: Settings, guide: Guide) -> dict:
    return {
        "Model": f"{settings.model} at {settings.effort} effort", **_LOADED,
        "Appetite guide": f"version {guide.version}, {guide.sha256[:12]}", "Coded guide rules": guide.rules_sha256[:12],
    }


def release_id(parts: dict) -> str:
    return "R-" + _sha(dumps(parts).encode())[:8].upper()


def current(db: Database, settings: Settings, guide: Guide) -> dict:
    parts = components(settings, guide)
    rid = release_id(parts)
    row = db.one("SELECT * FROM releases WHERE id = ?", rid)
    return {"id": rid, "components": parts, "proposed": row is not None, "approved": bool(row and row["cuo_approved_by"] and row["compliance_approved_by"]), **(
        {k: row[k] for k in ("note", "proposed_by", "proposed_at", "cuo_approved_by", "cuo_approved_at", "compliance_approved_by", "compliance_approved_at")} if row else {})}


def history(db: Database) -> list[dict]:
    return [{**r, "components": json.loads(r.pop("components_json"))} for r in db.all("SELECT * FROM releases ORDER BY proposed_at DESC")]


def propose(db: Database, clock: Clock, settings: Settings, guide: Guide, user: User, note: str) -> str:
    parts = components(settings, guide)
    rid = release_id(parts)
    with db.tx() as c:
        if c.execute("SELECT 1 FROM releases WHERE id = ?", (rid,)).fetchone() is None:
            insert(c, "releases", id=rid, components_json=dumps(parts), note=note, proposed_by=user.name, proposed_at=clock.now().isoformat(timespec="seconds"))
            append(c, clock, Actor("person", user.id, user.name, user.role), "release.proposed", f"Proposed agent release {rid}", payload={"release": rid, "components": parts, "note": note})
    return rid


def approve(db: Database, clock: Clock, rid: str, user: User) -> None:
    column = {"chief_underwriting_officer": "cuo", "compliance": "compliance"}.get(user.role)
    if column is None:
        raise PermissionError("Only the Chief Underwriting Officer and Compliance approve changes to the agents or the guide.")
    with db.tx() as c:
        row = c.execute("SELECT * FROM releases WHERE id = ?", (rid,)).fetchone()
        if row is None:
            raise KeyError(rid)
        if row[f"{column}_approved_by"]:
            return
        c.execute(f"UPDATE releases SET {column}_approved_by = ?, {column}_approved_at = ? WHERE id = ?", (user.name, clock.now().isoformat(timespec="seconds"), rid))
        append(c, clock, Actor("person", user.id, user.name, user.role), "release.approved", f"Approved agent release {rid}", payload={"release": rid})
