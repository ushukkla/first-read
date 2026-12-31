"""The first read: run the agents over a file, check their work, save what holds up.

Order of work: read each document -> check the guide -> review by code -> write the packet. A failure at any
point leaves an open item that blocks a quote, keeps whatever was verified, and hands the file to a person.
"""
from __future__ import annotations

import json
import logging
import threading
import time
import uuid
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from itertools import count
from pathlib import Path
from typing import Any

from .. import controls, store
from ..adapters.policy_system import PolicySystem, PolicySystemDown
from ..audit import SYSTEM, Actor, append
from ..clock import OFFICE_TZ, Clock, utcnow
from ..config import Settings
from ..db import Database, dumps, insert
from ..domain.checks import join, ref
from ..domain.guide import Guide
from .clients import LiveClient, ModelClient, ModelError, ReplayClient, load_recording
from .guide_checker import GuideCheck, guide_agent
from .loop import Agent, AgentFailed, ServiceFailed, run_agent
from .packet_writer import PacketDraft, packet_agent
from .reader import Reading, reader_agent
from .rules_only import check_guide_by_rules, compose, packet_by_rules, read_by_rules

log = logging.getLogger("firstread.agents")

READER = Actor("agent", "reader", "Reader")
GUIDE_CHECKER = Actor("agent", "guide_checker", "Guide checker")
PACKET_WRITER = Actor("agent", "packet_writer", "Packet writer")
MODE_LABELS = {"live": "Live agents", "replay": "Recorded run", "rules": "Rules only, no AI"}


class RunRefused(RuntimeError):
    pass


def _in_a_sentence(name: str) -> str:
    return {"Covering email": "the covering email", "Broker's reply": "the broker's reply"}.get(name, name)


def _by_reason(problems: list[tuple[str, str]]) -> list[str]:
    """One sentence for each cause, so an outage is reported once and not six times."""
    grouped: dict[str, list[str]] = {}
    for what, why in problems:
        grouped.setdefault(why, []).append(what)
    return [f"{why} Not finished: {join(what)}." for why, what in grouped.items()]


def _number_claims(c, submission_id: str, document_id: str, reading: Reading) -> None:
    """Every report counts its claims from 1. With two reports on a file, each claim still needs its own number, or one would hide another."""
    taken = {r[0] for r in c.execute("SELECT DISTINCT item_no FROM facts WHERE submission_id = ? AND document_id != ? AND item_kind = 'claim' AND id NOT IN "
                                     "(SELECT CAST(row_id AS INTEGER) FROM supersessions WHERE table_name = 'facts')", (submission_id, document_id))}
    claims = [f for f in reading.facts if f["item_kind"] == "claim"]
    own = {f["item_no"] for f in claims}
    free = (str(n) for n in count(1) if str(n) not in taken | own)
    new = {no: next(free) if no in taken else no for no in sorted(own)}
    for f in claims:
        f["item_no"] = new[f["item_no"]]


class StepRecorder:
    """Writes every model call and tool call as it happens, so a run can be watched."""

    def __init__(self, db: Database, clock: Clock, run_id: str):
        self.db, self.clock, self.run_id = db, clock, run_id

    def response(self, agent: Agent, turn: int, r) -> None:
        kept = [b for b in r.content if b.get("type") in ("tool_use", "text")]     # private model thinking is never stored
        with self.db.tx() as c:
            insert(c, "model_responses", run_id=self.run_id, conversation=agent.conversation, turn=turn, response_json=dumps(
                {"content": kept, "stop_reason": r.stop_reason, "input_tokens": r.input_tokens, "output_tokens": r.output_tokens, "ms": r.ms}))
            c.execute("UPDATE runs SET input_tokens = input_tokens + ?, output_tokens = output_tokens + ? WHERE id = ?", (r.input_tokens, r.output_tokens, self.run_id))

    def step(self, agent: str, subject: str, kind: str, name: str, input_: Any, output: str, ok: bool, ms: int, tokens=None) -> None:
        with self.db.tx() as c:
            insert(c, "run_steps", run_id=self.run_id, agent=agent, subject=subject, kind=kind, name=name, input_json=dumps(input_) if input_ is not None else None,
                   output_text=output[:4000], ok=int(ok), ms=ms, input_tokens=tokens[0] if tokens else None, output_tokens=tokens[1] if tokens else None,
                   at=self.clock.now().isoformat(timespec="milliseconds"))


class LiveRuns:
    """Counts the live runs started today, in a file of its own, so that resetting the demo does not clear the limit."""

    def __init__(self, path: Path, limit: int):
        self.path, self.limit, self._lock = path, limit, threading.Lock()

    def take(self) -> None:
        today = utcnow().astimezone(OFFICE_TZ).date().isoformat()
        with self._lock:
            used = json.loads(self.path.read_text()).get(today, 0) if self.path.exists() else 0
            if used >= self.limit:
                raise RunRefused(f"Today's limit of {self.limit} live runs has been reached.")
            part = self.path.with_suffix(".part")
            part.write_text(json.dumps({today: used + 1}))
            part.replace(self.path)


class FirstRead:
    def __init__(self, db: Database, clock: Clock, settings: Settings, guide: Guide, policy: PolicySystem, live_runs: LiveRuns, workers: int = 2):
        self.db, self.clock, self.settings, self.guide, self.policy, self.live_runs = db, clock, settings, guide, policy, live_runs
        self.pool = ThreadPoolExecutor(max_workers=workers, thread_name_prefix="first-read")
        self._lock = threading.Lock()
        with db.tx() as c:                      # a restart cannot leave a file stuck in "reading"
            for r in c.execute("SELECT id, submission_id FROM runs WHERE status = 'running'").fetchall():
                c.execute("UPDATE runs SET status = 'interrupted', error = 'The server restarted during this run.', finished_at = ? WHERE id = ?", (self._now(), r[0]))
                c.execute("UPDATE submissions SET status = 'with_assistant', version = version + 1 WHERE id = ? AND status = 'reading'", (r[1],))
                append(c, clock, SYSTEM, "run.interrupted", "The first read was interrupted by a restart", r[1], {"run": r[0]})

    def _now(self) -> str:
        return self.clock.now().isoformat(timespec="seconds")

    # --- choosing how to run

    def mode_for(self, submission_id: str, wanted: str | None = None) -> str:
        mode = wanted or self.settings.mode
        if mode != "auto":
            return mode
        if self.settings.live_available:
            return "live"
        return "replay" if self._recording(submission_id) else "rules"

    def _recording(self, submission_id: str) -> dict | None:
        """Saved responses for this file. A reply's recording adds to, and takes over from, the first one."""
        merged = None
        for m in self.db.all("SELECT internet_message_id FROM messages WHERE submission_id = ? AND direction = 'in' ORDER BY id", submission_id):
            r = load_recording(self.settings.recordings_dir, m["internet_message_id"])
            if r is None:
                return None
            merged = r if merged is None else {**r, "conversations": {**merged["conversations"], **r["conversations"]}}
        return merged

    def _client(self, mode: str, submission_id: str) -> ModelClient | None:
        if mode == "live":
            return LiveClient(self.settings)
        if mode == "replay":
            recording = self._recording(submission_id)
            if not recording:
                raise ModelError("There is no recorded run for this email.")
            return ReplayClient(recording)
        return None

    # --- starting

    def start(self, submission_id: str, started_by: Actor, kind: str = "first_read", mode: str | None = None, background: bool = True) -> str:
        """kind: first_read | reply (only new documents are read) | again (everything is read again)"""
        mode = self.mode_for(submission_id, mode)
        release = controls.current(self.db, self.settings, self.guide)
        if not release["approved"]:
            raise RunRefused(f"The agents are paused. Release {release['id']} has not been approved by the Chief Underwriting Officer and Compliance.")
        run_id = uuid.uuid4().hex[:12]
        try:
            client = self._client(mode, submission_id)
        except ModelError as e:
            raise RunRefused(str(e)) from None
        with self._lock, self.db.tx() as c:
            row = c.execute("SELECT status FROM submissions WHERE id = ?", (submission_id,)).fetchone()
            if row is None:
                raise KeyError(submission_id)
            if row[0] == "reading":
                raise RunRefused("The agents are already reading this file.")
            if row[0] in ("quoted", "declined"):
                raise RunRefused("This file has been decided. It can no longer be read again.")
            if mode == "live":
                self.live_runs.take()
            model = client.model if client else "none"
            insert(c, "runs", id=run_id, submission_id=submission_id, kind=kind, mode=mode, model=model, release_id=release["id"], guide_version=self.guide.version,
                   status="running", started_by=started_by.name, started_at=self._now())
            c.execute("UPDATE submissions SET status = 'reading', version = version + 1, updated_at = ? WHERE id = ?", (self._now(), submission_id))
            append(c, self.clock, started_by, "run.started", f"{MODE_LABELS[mode]} started" + (f", {model}" if client else ""), submission_id,
                   {"run": run_id, "kind": kind, "mode": mode, "model": model, "release": release["id"], "guide_version": self.guide.version})
        if background:
            self.pool.submit(self._safely, run_id, submission_id, kind, mode, client)
        else:
            self._safely(run_id, submission_id, kind, mode, client)
        return run_id

    def _safely(self, run_id: str, submission_id: str, kind: str, mode: str, client: ModelClient | None) -> None:
        try:
            problems = _by_reason(self._execute(run_id, submission_id, kind, mode, client))
        except Exception:                        # anything unexpected still ends with a person holding the file
            log.exception("run %s failed", run_id)
            problems = ["Something went wrong inside First Read. What was already checked has been kept."]
        status = "failed" if problems else "completed"
        with self.db.tx() as c:
            c.execute("UPDATE runs SET status = ?, error = ?, finished_at = ? WHERE id = ?", (status, " ".join(problems) or None, self._now(), run_id))
            c.execute("UPDATE submissions SET status = 'with_assistant', version = version + 1, updated_at = ? WHERE id = ?", (self._now(), submission_id))
            append(c, self.clock, SYSTEM, f"run.{status}", "First read finished" if not problems else "First read finished with problems", submission_id, {"run": run_id, "problems": problems})

    # --- the work

    def _execute(self, run_id: str, submission_id: str, kind: str, mode: str, client: ModelClient | None) -> list[tuple[str, str]]:
        recorder = StepRecorder(self.db, self.clock, run_id)
        problems: list[tuple[str, str]] = []            # what did not finish, and why
        file = store.load(self.db, submission_id, with_contents=True)
        done = {r["document_id"] for r in self.db.all("SELECT DISTINCT document_id FROM facts WHERE submission_id = ? AND field = 'document_type'", submission_id)}
        todo = [d for d in file.docs if d.readable and (kind != "reply" or d.id not in done)]

        down: list[str] = []                            # set once the model service fails, so nothing else waits for it

        def read(doc) -> tuple[str, str] | None:
            reading, failure = Reading(doc.filename, file.contents[doc.id], doc.is_email), None
            started = time.monotonic()
            if client is None:
                read_by_rules(reading)
                recorder.step("Reader", doc.filename, "check", "match_labels", None, f"{len(reading.facts)} value{'s' if len(reading.facts) != 1 else ''} matched by label. No AI model was used.", True, int((time.monotonic() - started) * 1000))
            else:
                sha = next(d["sha256"] for d in file.all_docs if d["id"] == doc.id)
                failure = self._run(reader_agent(reading, sha[:16]), client, recorder, down)
            failure = failure or " ".join(reading.unread) or None
            self._save_reading(submission_id, run_id, doc, reading, failure)
            return (_in_a_sentence(doc.filename), failure) if failure else None

        workers = 1 if client is None else max(1, self.settings.reader_workers)
        with ThreadPoolExecutor(max_workers=workers) as pool:
            problems += [p for p in pool.map(read, todo) if p]

        file = store.load(self.db, submission_id, with_contents=True)
        self._look_up_history(submission_id, file, recorder)
        problems += self._check_guide(submission_id, run_id, file, client, recorder, down, {d.id for d in todo} if kind == "reply" else None)
        problems += self._write_packet(submission_id, run_id, client, recorder, down)
        return problems

    @staticmethod
    def _run(agent: Agent, client: ModelClient, recorder: StepRecorder, down: list[str]) -> str | None:
        """Run one agent. Returns why it did not finish, or None."""
        if down:
            recorder.step(agent.name, agent.subject, "check", "not_started", None, "The model service had just failed.", False, 0)
            return down[0]
        try:
            run_agent(agent, client, recorder)
        except AgentFailed as e:
            if isinstance(e, ServiceFailed) and client.mode == "live":
                down.append(str(e))
            return str(e)
        return None

    def _save_reading(self, submission_id: str, run_id: str, doc, reading: Reading, failure: str | None) -> None:
        now = self._now()
        with self.db.tx() as c:
            old_facts = [r[0] for r in c.execute("SELECT id FROM facts WHERE document_id = ? AND run_id IS NOT NULL AND id NOT IN (SELECT CAST(row_id AS INTEGER) FROM supersessions WHERE table_name = 'facts')", (doc.id,))]
            old_notes = [r[0] for r in c.execute("SELECT id FROM notes WHERE document_id = ? AND run_id IS NOT NULL AND id NOT IN (SELECT CAST(row_id AS INTEGER) FROM supersessions WHERE table_name = 'notes')", (doc.id,))]
            _number_claims(c, submission_id, doc.id, reading)
            facts = [{k: f.get(k) for k in ("field", "item_kind", "item_no", "value", "display", "place", "quote", "basis", "reason")} for f in reading.facts]
            seq = append(c, self.clock, READER, "document.read", f"Read {doc.filename}: {len(reading.facts)} fact{'s' if len(reading.facts) != 1 else ''}" + (f", {reading.rejected} rejected by checks" if reading.rejected else "") + (". Did not finish" if failure else ""),
                         submission_id, {"run": run_id, "document_id": doc.id, "document": doc.filename, "type": reading.document_type, "facts": facts, "notes": reading.notes, "rejected": reading.rejected, "failure": failure})
            store.supersede(c, "facts", old_facts, f"read again in run {run_id}", seq)
            store.supersede(c, "notes", old_notes, f"read again in run {run_id}", seq)
            for f in reading.facts:
                store.add_fact(c, submission_id, f, seq, now, doc.id, run_id)
            store.add_fact(c, submission_id, {"field": "document_type", "value": reading.document_type or "other", "display": reading.document_type or "other"}, seq, now, doc.id, run_id)
            for n in reading.notes:
                store.add_note(c, submission_id, n, seq, now, doc.id, run_id)
            if failure:
                store.add_note(c, submission_id, {"kind": "read_failed", "key": f"unread.{doc.label}", "payload": {"document": doc.filename, "reason": failure}}, seq, now, doc.id, run_id)

    def _look_up_history(self, submission_id: str, file: store.File, recorder: StepRecorder) -> None:
        """Read the policy system before anyone writes to it: have we seen this insured before?"""
        name = file.one("insured_name")
        if not name:
            return
        started = time.monotonic()
        try:
            found, ok = self.policy.find(name.value, "First Read"), True
            text = f"{len(found)} earlier record{'s' if len(found) != 1 else ''} for {name.value}."
        except PolicySystemDown as e:
            found, ok, text = None, False, str(e)
        recorder.step("Policy lookup", name.value, "check", "find_earlier_records", {"insured": name.value}, text, ok, int((time.monotonic() - started) * 1000))
        with self.db.tx() as c:
            c.execute("UPDATE submissions SET earlier_records_json = ? WHERE id = ?", (dumps(found) if found is not None else None, submission_id))
            append(c, self.clock, SYSTEM, "policy.read", f"Looked for earlier records in the policy system: {text}", submission_id, {"insured": name.value, "records": [r["id"] for r in found or []], "ok": ok})

    def _check_guide(self, submission_id: str, run_id: str, file: store.File, client: ModelClient | None, recorder: StepRecorder, down: list[str], new_docs: set[str] | None) -> list[tuple[str, str]]:
        follow_up = client is not None and new_docs is not None and self._guide_is_settled(file)
        docs = {d.label: {"id": d.id, "filename": d.filename, "content": file.contents[d.id]} for d in file.docs if d.readable and (not follow_up or d.id in new_docs)}
        check, failure = GuideCheck(self.guide, docs, follow_up), None
        started = time.monotonic()
        if client is None:
            description = file.one("business_description")
            check_guide_by_rules(check, {**description.__dict__, "span": None} if description else None)
            recorder.step("Guide checker", "Appetite guide", "check", "word_list", None, f"{(n := sum(a['result'] == 'cannot_tell' for a in check.answers.values()))} clause{'s need' if n != 1 else ' needs'} a person. No AI model was used.", True, int((time.monotonic() - started) * 1000))
        else:
            name = file.one("insured_name")
            failure = self._run(guide_agent(check, name.value if name else None), client, recorder, down)
        # Earlier answers stand, whoever gave them, unless a new document adds something.
        before: dict[str, str] = {}
        for f in file.findings:
            before[f.clause_id] = "applies" if "applies" in (f.result, before.get(f.clause_id)) else f.result
        by_person = {f.clause_id for f in file.findings if f.source == "person"}
        news = lambda a: a["result"] == "applies" and any(e["document_id"] in (new_docs or ()) for e in a["evidence"])
        answers = [a for a in check.answers.values() if (check.adds_to(before.get(a["clause_id"]), a) if follow_up else a["clause_id"] not in by_person or news(a))]
        now, changed = self._now(), {a["clause_id"] for a in answers}
        applies = [a["clause_id"] for a in answers if a["result"] == "applies"]
        found = ("nothing changes" if follow_up and not answers else "no clause applies" if not applies
                 else f"clause {applies[0]} applies" if len(applies) == 1 else f"clauses {', '.join(applies)} apply")
        with self.db.tx() as c:
            seq = append(c, self.clock, GUIDE_CHECKER, "guide.checked",
                         (f"Checked the new documents against guide {self.guide.version}: " if follow_up else f"Checked guide {self.guide.version}: ") + found + (". Did not finish" if failure else ""), submission_id,
                         {"run": run_id, "guide_version": self.guide.version, "guide_sha256": self.guide.sha256, "new_documents_only": follow_up, "answers": answers, "rejected": check.rejected, "failure": failure})
            old = c.execute("SELECT id, clause_id FROM findings WHERE submission_id = ? AND source = 'agent' AND id NOT IN (SELECT CAST(row_id AS INTEGER) FROM supersessions WHERE table_name = 'findings')", (submission_id,)).fetchall()
            store.supersede(c, "findings", [r[0] for r in old if not follow_up or r[1] in changed], f"checked again in run {run_id}", seq)
            for a in answers:
                insert(c, "findings", submission_id=submission_id, clause_id=a["clause_id"], guide_version=self.guide.version, result=a["result"], reason=a["reason"],
                       evidence_json=dumps(a["evidence"]), source="agent", run_id=run_id, event_seq=seq, created_at=now)
            stale = [r[0] for r in c.execute("SELECT id FROM notes WHERE submission_id = ? AND kind IN ('not_agent_read', 'guide_unfinished') AND id NOT IN (SELECT CAST(row_id AS INTEGER) FROM supersessions WHERE table_name = 'notes')", (submission_id,))]
            store.supersede(c, "notes", stale, f"checked again in run {run_id}", seq)
            if client is None:
                store.add_note(c, submission_id, {"kind": "not_agent_read", "key": f"unsure.not_agent_read.{run_id}", "payload": {
                    "detail": "Labels and headings were matched by rules. Read the emails and documents yourself, then close this item."}}, seq, now, run_id=run_id)
            elif follow_up and failure:                 # the earlier answers still look complete, so say that the new papers were not covered
                store.add_note(c, submission_id, {"kind": "guide_unfinished", "key": f"unsure.guide_unfinished.{run_id}", "payload": {"detail": failure}}, seq, now, run_id=run_id)
        return [("the guide check", failure)] if failure else []

    def _guide_is_settled(self, file: store.File) -> bool:
        """Every clause was answered, the business was placed, and nothing that was quoted has since been replaced."""
        rules, current = self.guide.rules, {d.id for d in file.docs}
        placed = any(f.result == "applies" and self.guide.clauses[f.clause_id].section == rules["industry_section"] for f in file.findings)
        return placed and set(rules["judgement_clauses"]) <= {f.clause_id for f in file.findings} and all(e.get("document_id") in current for f in file.findings for e in f.evidence)

    def _write_packet(self, submission_id: str, run_id: str, client: ModelClient | None, recorder: StepRecorder, down: list[str]) -> list[tuple[str, str]]:
        file = store.load(self.db, submission_id, with_contents=True)
        review = store.review_of(file, self.guide, self.clock.today())
        first_name = file.row["contact_name"].split()[0]
        insured = file.one("insured_name")
        fallback = packet_by_rules(review, first_name, insured.value if insured else None)
        proposal, failure, author = fallback, None, "rules"
        recorder.step("Review by code", "Arithmetic, dates, authority", "check", "review", None, f"Insured value {review.tiv['state'].replace('_', ' ')}. {len(review.items)} open item{'s' if len(review.items) != 1 else ''}. Next step by the rules: {review.suggestion['label'].lower()}.", True, 0)
        if client is not None:
            singles = [(code, ref(f)) for code, name in (("insured", "insured_name"), ("business", "business_description"), ("cover", "coverage_requested"), ("start", "policy_start"),
                                                         ("revenue", "annual_revenue"), ("issued", "claims_issued")) if (f := file.one(name))]
            general = " ".join(g["text"] for g in review.guide if g["result"] == "applies")
            draft = PacketDraft(review, first_name, singles, general, tuple(self.guide.rules["authority"].values()))
            failure = self._run(packet_agent(draft), client, recorder, down)
            if failure is None:
                proposal, author = draft.result, "agent"
        agreed = proposal["next_step"] == review.suggestion["step"]
        packet = {**proposal, "author": author, "checks_step": review.suggestion["step"], "agreed_with_checks": agreed}
        if author == "agent" and not agreed and proposal["broker_message"] is None and review.suggestion["step"] == "ask_broker":
            packet["broker_message"] = fallback["broker_message"]
        now = self._now()
        actor = PACKET_WRITER if author == "agent" else SYSTEM
        with self.db.tx() as c:
            seq = append(c, self.clock, actor, "packet.written", f"Suggested next step: {review.suggestion['label'].lower()}" + ("" if agreed or author != "agent" else f". The agent had proposed '{proposal['next_step'].replace('_', ' ')}', and the checks changed it"),
                         submission_id, {"run": run_id, "packet": packet, "suggestion": review.suggestion, "open_items": [i.key for i in review.items], "authority": review.authority, "tiv": {k: review.tiv[k] for k in ("sum", "state", "highest")}})
            insert(c, "packets", submission_id=submission_id, run_id=run_id, proposal_json=dumps(packet), event_seq=seq, created_at=now)
            c.execute("UPDATE messages SET status = 'discarded' WHERE submission_id = ? AND direction = 'out' AND status = 'draft'", (submission_id,))
            message = packet["broker_message"]
            if review.suggestion["step"] == "ask_broker" and message:
                body = compose(message)
                insert(c, "messages", submission_id=submission_id, direction="out", status="draft", from_address="submissions@tarnfield.example", to_address=file.row["contact_email"],
                       subject=message["subject"], body=body, agent_subject=message["subject"], agent_body=body, covers_json=dumps([q["item"] for q in message["questions"]]),
                       drafted_by="Packet writer" if author == "agent" else "Template", at=now)
        return [("the summary, which uses a plain template instead", failure)] if failure else []

    # --- recordings

    def export_recording(self, run_id: str) -> dict:
        run = self.db.one("SELECT * FROM runs WHERE id = ?", run_id)
        conversations: dict[str, list] = defaultdict(list)
        for r in self.db.all("SELECT * FROM model_responses WHERE run_id = ? ORDER BY conversation, turn", run_id):
            conversations[r["conversation"]].append(json.loads(r["response_json"]))
        return {"model": run["model"], "recorded_at": run["started_at"], "release": run["release_id"], "guide_version": run["guide_version"], "conversations": dict(conversations)}
