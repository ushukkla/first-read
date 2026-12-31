"""Shapes sent to the browser."""
from __future__ import annotations

import hashlib
import json
from datetime import date, datetime

from .. import store
from ..agents.orchestrator import MODE_LABELS
from ..app_state import App
from ..audit import events_for, verify_chain
from ..clock import working_days_between
from ..domain.authority import ROLE_NAMES, USERS, User
from ..domain.checks import OUTCOME_RANK, Review, days_until_stale
from ..domain.fields import FIELDS
from ..ingestion.documents import column_index, grid_rows, split_cell
from ..workflow import STATUS_WORDS

LANES = {"received": "reading", "reading": "reading", "with_assistant": "prepare", "waiting_on_broker": "broker", "with_underwriter": "decide", "referred": "decide", "quoted": "done", "declined": "done"}


def user_view(u: User) -> dict:
    return {"id": u.id, "name": u.name, "role": u.role, "role_name": ROLE_NAMES[u.role], "can_decide": u.can_decide, "can_prepare": u.can_prepare}


def queue_row(app: App, file: store.File, r: Review) -> dict:
    row, now = file.row, app.clock.now()
    insured, start = file.one("insured_name"), file.one("policy_start")
    owner = USERS.get(row["owner_id"] or "")
    flags = [{"clause_id": g["clause_id"], "title": g["title"], "outcome": g["outcome"]} for g in r.guide if g["result"] == "applies" and OUTCOME_RANK[g["outcome"]] >= 2]
    seen: set[str] = set()
    flags = [f for f in flags if not (f["clause_id"] in seen or seen.add(f["clause_id"]))]
    return {
        "id": row["id"], "insured": insured.value if insured else None, "subject": row["subject"], "broker": row["broker_firm"], "contact": row["contact_name"],
        "received_at": row["received_at"], "waiting_days": working_days_between(datetime.fromisoformat(row["received_at"]), now),
        "first_response_at": row["first_response_at"],
        "policy_start": {"value": start.value, "display": start.display, "days_away": (date.fromisoformat(start.value) - app.clock.today()).days} if start else None,
        "status": row["status"], "status_label": STATUS_WORDS[row["status"]], "lane": LANES[row["status"]], "owner": user_view(owner) if owner else None,
        "tiv": {"sum": r.tiv["sum"], "state": r.tiv["state"], "highest": r.tiv["highest"], "settled": r.tiv["settled"]},
        "items": [{"key": i.key, "kind": i.kind, "title": i.title} for i in r.items], "outcome": r.outcome, "flags": flags,
        "authority": r.authority, "suggestion": r.suggestion, "version": row["version"], "updated_at": row["updated_at"],
    }


def file_view(app: App, file: store.File, r: Review, user: User) -> dict:
    db, sid = app.db, file.row["id"]
    messages = [{k: m[k] for k in ("id", "direction", "status", "from_name", "from_address", "to_address", "subject", "body", "agent_body", "drafted_by", "approved_by", "at")} | {"covers": json.loads(m["covers_json"] or "[]")}
                for m in db.all("SELECT * FROM messages WHERE submission_id = ? AND status != 'discarded' ORDER BY id", sid)]
    runs = [run_view(x) for x in db.all("SELECT * FROM runs WHERE submission_id = ? ORDER BY started_at DESC, rowid DESC", sid)]
    decisions = [decision_view(d) for d in db.all("SELECT * FROM decisions WHERE submission_id = ? ORDER BY id", sid)]
    handover = db.one("SELECT actor_name, at, payload_json FROM events WHERE submission_id = ? AND type IN ('file.handed_over','file.sent_back') ORDER BY seq DESC LIMIT 1", sid)
    singles = {}
    for name, spec in FIELDS.items():
        if spec.item is None and (f := file.one(name)):
            singles[name] = _fact(f) | {"label": spec.label, "also": [_fact(x) for x in file.facts if x.field == name and x.id != f.id and x.item_kind is None and x.value is not None]}
    issued = min((x["issued"]["value"] for x in r.claims_reports if "issued" in x), default=None)
    changes = "('value.corrected','broker.confirmed','clause.answered','item.closed','document.set_aside','document.used_again')"      # what people did after the summary was written
    since = [f"{e['summary']} ({e['actor_name']})" for e in db.all(f"SELECT summary, actor_name FROM events WHERE submission_id = ? AND seq > ? AND type IN {changes} ORDER BY seq", sid, file.packet["seq"])] if file.packet else []
    reply_ready = file.row["status"] == "waiting_on_broker" and app.mailbox.reply_to(file.row["source_message_id"]) is not None
    return {
        **queue_row(app, file, r), "contact_email": file.row["contact_email"],
        "documents": [document_row(d) for d in file.all_docs], "singles": singles,
        "review": r.as_dict(), "packet": file.packet, "since_packet": since, "messages": messages, "runs": runs, "decisions": decisions,
        "handover": {"by": handover["actor_name"], "at": handover["at"], **json.loads(handover["payload_json"])} if handover else None,
        "referral": json.loads(file.row["referral_json"] or "null"), "earlier_records": json.loads(file.row["earlier_records_json"] or "null"),
        "policy_record_id": file.row["policy_record_id"], "policy_pending": app.desk.pending_policy(sid) is not None,
        "claims_fresh_for": days_until_stale(issued, app.clock.today(), app.guide.rules["claims_history_max_age_days"]) if issued else None,
        "reply_ready": reply_ready, "me": app.desk.permissions(user, file, r),
        "fields": {n: {"label": f.label, "type": f.type, "item": f.item} for n, f in FIELDS.items() if f.item != "claim"},
        "answerable_clauses": app.guide.rules["judgement_clauses"],
    }


def _fact(f) -> dict:
    return {"fact_id": f.id, "field": f.field, "value": f.value, "display": f.display, "basis": f.basis, "document_id": f.document_id, "document": f.document, "place": f.place, "quote": f.quote,
            "boxes": f.boxes, "actor": f.actor, "reason": f.reason}


def document_row(d: dict) -> dict:
    return {k: d[k] for k in ("id", "label", "filename", "version", "sha256", "size_bytes", "readable", "problem", "problem_detail", "replaced", "set_aside", "replaces_id", "type", "is_email", "created_at")}


def run_view(x: dict) -> dict:
    return {**x, "mode_label": MODE_LABELS[x["mode"]]}


def decision_view(d: dict) -> dict:
    actor, target = USERS.get(d["actor_id"]), USERS.get(d["refer_to"] or "")
    return {"id": d["id"], "decision": d["decision"], "by": actor.name if actor else d["actor_id"], "role": ROLE_NAMES.get(d["actor_role"], d["actor_role"]), "rationale": d["rationale"],
            "suggestion": d["suggestion"], "followed_suggestion": None if d["followed_suggestion"] is None else bool(d["followed_suggestion"]), "refer_to": target.name if target else None,
            "at": d["created_at"], "snapshot_hash": d["snapshot_hash"], "event_seq": d["event_seq"]}


def source_view(app: App, doc: dict) -> dict:
    """A document as the source viewer shows it."""
    content = json.loads(doc["content_json"]) if doc["content_json"] else None
    out = {**document_row({**doc, "replaced": False, "set_aside": False, "type": None, "is_email": doc["media_type"] == "message/rfc822"}), "kind": content["kind"] if content else "unreadable", "pages": [], "sheets": []}
    if not content:
        out["kind"] = "scan" if doc["problem"] == "no_text" else "unreadable"
        if out["kind"] == "scan":
            out["pages"] = [{"no": 1, "width": 612, "height": 792}]
        return out
    out["pages"] = [{"no": p["no"], "width": p.get("width"), "height": p.get("height"), "text": p.get("text")} for p in content["pages"]]
    if content["kind"] == "xlsx":
        for g in content["grids"]:
            rows = grid_rows(g)
            last = max(column_index(split_cell(ref)[0]) for ref in g["cells"])
            out["sheets"].append({"name": g["id"], "hidden": g["hidden"], "columns": last, "rows": [
                {"no": r, "cells": {c: {"t": cell["t"], "f": cell["f"], "n": isinstance(cell["v"], (int, float))} for c, cell in rows.get(r, {}).items()}} for r in range(1, max(rows) + 1)]})
    return out


def audit_view(app: App, sid: str) -> dict:
    """The answer to a random reviewer: what was known, what was suggested, who decided and why."""
    file = store.load(app.db, sid)
    decisions = []
    for d in app.db.all("SELECT * FROM decisions WHERE submission_id = ? ORDER BY id", sid):
        sealed = json.loads(d["snapshot_json"])
        then = store.load(app.db, sid, up_to=sealed["known_up_to"])
        rebuilt = store.review_of(then, app.guide, date.fromisoformat(sealed["as_of"])).as_dict()
        decisions.append(decision_view(d) | {
            "sealed": sealed, "rebuilt_matches": json.loads(json.dumps(rebuilt, default=str)) == sealed["review"], "same_guide": sealed["guide"]["sha256"] == app.guide.sha256,
            "seal_intact": hashlib.sha256(d["snapshot_json"].encode()).hexdigest() == d["snapshot_hash"]})
    r = app.desk.review(file)
    return {"file": queue_row(app, file, r), "documents": [document_row(d) for d in file.all_docs], "decisions": decisions, "events": events_for(app.db, sid), "chain": verify_chain(app.db),
            "runs": [run_view(x) for x in app.db.all("SELECT * FROM runs WHERE submission_id = ? ORDER BY started_at", sid)],
            "policy_records": [x for x in app.policy.records() if (x["payload"] or {}).get("first_read_file") == sid]}


