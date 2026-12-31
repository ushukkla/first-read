"""What people can do to a file, and the rules on the server that decide whether they may.

The screens ask `permissions` which buttons to show, but nothing relies on that: every command checks again.
No agent can call anything in this module.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict

from . import store
from .adapters.mailbox import ADDRESS, Mailbox
from .adapters.policy_system import PolicySystem, PolicySystemDown
from .agents.orchestrator import FirstRead, RunRefused
from .audit import SYSTEM, Actor, append
from .clock import Clock
from .db import Database, dumps, insert
from .domain.authority import LEVELS, USERS, User, at_least, limit_of, outranks
from .domain.checks import SUGGESTIONS, Review, locations_of
from .domain.fields import FIELDS, CannotRead, money, read_value
from .domain.guide import Guide
from .ingestion.documents import Unreadable, page_lines, parse_document, text_content
from .ingestion.email_parser import parse_email
from .ingestion.evidence import NotInDocument, aimed_at_software, locate_cell, locate_quote, parse_place, within

OPEN = ("with_assistant", "waiting_on_broker", "with_underwriter", "referred")
MIN_RATIONALE = 20
CHANGED = "Someone changed this file after you opened it. Reload to see the latest."


class Refused(Exception):
    def __init__(self, message: str, code: str = "refused"):
        super().__init__(message)
        self.code = code


def person(user: User) -> Actor:
    return Actor("person", user.id, user.name, user.role)


def quote_blockers(review: Review, user: User, referral: dict | None, limits: dict[str, int]) -> list[dict]:
    """Every reason this person may not quote this file right now. An empty list is the only way to a quote."""
    out = [{"key": i.key, "why": f"{i.title}. {i.detail}".strip()} for i in review.items]
    if review.outcome in ("Refer", "Not accepted"):
        ids = sorted({g["clause_id"] for g in review.guide if g["result"] == "applies" and g["outcome"] == review.outcome})
        if not (referral and referral["to"] == user.id and referral["by"] != user.id):
            out.append({"key": "exception", "why": f"Guide exception, clause{'s' if len(ids) != 1 else ''} {', '.join(ids)}. It can only be quoted by someone it has been referred to."})
    amount, limit = review.authority["amount"], limit_of(user.role, limits)
    if amount is None:
        out.append({"key": "no_value", "why": "There is no insured value to measure authority against."})
    elif amount > limit:
        out.append({"key": "authority", "why": f"{money(amount)} is above your authority of {money(limit)}."})
    return out


def suggestion_for(review: Review, user: User, limits: dict[str, int]) -> dict:
    """The suggestion as it stands for one person. "Refer" because of the amount alone means it needs someone with more
    authority. For a person who has it, that step is done, and quoting is not a departure from the first read."""
    amount = review.authority["amount"]
    if review.suggestion["step"] == "refer" and review.outcome != "Refer" and amount is not None and amount <= limit_of(user.role, limits):
        return {"step": "consider_quoting", "label": SUGGESTIONS["consider_quoting"], "why": f"Fits the guide and is complete. {money(amount)} is within a {user.role_name.lower()}'s authority."}
    return review.suggestion


def referral_targets(review: Review, user: User) -> list[User]:
    """People who could finish the file. An exception needs someone above the person referring it."""
    exception = review.outcome in ("Refer", "Not accepted")
    return [u for u in USERS.values() if u.can_decide and u.id != user.id and at_least(u.role, review.authority["level"]) and outranks(u.role, user.role if exception or u.role == user.role else "assistant")]


class Desk:
    def __init__(self, db: Database, clock: Clock, guide: Guide, originals: store.Originals, mailbox: Mailbox, policy: PolicySystem, first_read: FirstRead):
        self.db, self.clock, self.guide, self.originals, self.mailbox, self.policy, self.first_read = db, clock, guide, originals, mailbox, policy, first_read

    @property
    def limits(self) -> dict[str, int]:
        return self.guide.rules["authority"]

    def _now(self) -> str:
        return self.clock.now().isoformat(timespec="seconds")

    def review(self, file: store.File) -> Review:
        return store.review_of(file, self.guide, self.clock.today())

    # ------------------------------------------------------------ receiving

    def receive(self, raw: bytes, actor: Actor = SYSTEM) -> tuple[str, str]:
        """Take in one email. Returns the file ID and what it was: new, reply or duplicate."""
        mail = parse_email(raw)
        seen = self.db.one("SELECT submission_id FROM messages WHERE internet_message_id = ?", mail.message_id)
        if seen:
            return seen["submission_id"], "duplicate"
        parent = self.db.one("SELECT submission_id FROM messages WHERE internet_message_id = ?", mail.in_reply_to) if mail.in_reply_to else None
        if parent:
            decided = self.db.one("SELECT status FROM submissions WHERE id = ?", parent["submission_id"])["status"] in ("quoted", "declined")
            if decided:
                raise Refused("That file has already been decided. The reply was not added to it.")
        parsed = [(a, *_try_parse(a.filename, a.data)) for a in mail.attachments]
        with self.db.tx() as c:
            if parent:
                sid = parent["submission_id"]
                c.execute("UPDATE submissions SET version = version + 1, updated_at = ? WHERE id = ?", (self._now(), sid))
            else:
                n = c.execute("SELECT COUNT(*) FROM submissions").fetchone()[0]
                sid = f"TF-{1001 + n}"
                insert(c, "submissions", id=sid, source_message_id=mail.message_id, subject=mail.subject, broker_firm=mail.firm, contact_name=mail.from_name,
                       contact_email=mail.from_address, received_at=mail.sent_at.isoformat(timespec="seconds"), status="received", updated_at=self._now())
            mid = insert(c, "messages", submission_id=sid, direction="in", status="received", from_name=mail.from_name, from_address=mail.from_address, to_address=ADDRESS,
                         subject=mail.subject, body=mail.body, internet_message_id=mail.message_id, in_reply_to=mail.in_reply_to, at=mail.sent_at.isoformat(timespec="seconds"))
            append(c, self.clock, actor, "email.received", f"{'Reply' if parent else 'Submission'} received from {mail.from_name}, {mail.firm}", sid,
                   {"message_id": mail.message_id, "subject": mail.subject, "sent_at": mail.sent_at.isoformat(), "attachments": [a.filename for a in mail.attachments]})
            title = "Broker's reply" if parent else "Covering email"
            self._add_document(c, sid, mid, title, "message/rfc822", mail.body.encode(), text_content(f"Subject: {mail.subject}\n\n{mail.body}"), None, replaces=False)
            for a, content, problem in parsed:
                self._add_document(c, sid, mid, a.filename, a.media_type, a.data, content, problem, replaces=bool(parent))
        return sid, "reply" if parent else "new"

    def _add_document(self, c, sid: str, message_id: int, filename: str, media_type: str, data: bytes, content: dict | None, problem: Unreadable | None, replaces: bool) -> None:
        sha = self.originals.put(data)
        n = c.execute("SELECT COUNT(*) FROM documents WHERE submission_id = ?", (sid,)).fetchone()[0]
        label, doc_id = f"D{n + 1}", f"{sid}-D{n + 1}"
        old = c.execute("SELECT id, version, label FROM documents WHERE submission_id = ? AND lower(filename) = lower(?) AND media_type != 'message/rfc822' ORDER BY version DESC LIMIT 1", (sid, filename)).fetchone() if replaces else None
        version = old["version"] + 1 if old else 1
        state = f"could not be read: {problem.detail}" if problem else "readable"
        seq = append(c, self.clock, SYSTEM, "document.received", f"{filename}, version {version}, {state}", sid,
                     {"document_id": doc_id, "filename": filename, "version": version, "replaces": old["id"] if old else None, "sha256": sha, "size_bytes": len(data), "problem": problem.problem if problem else None})
        insert(c, "documents", id=doc_id, submission_id=sid, label=label, message_id=message_id, filename=filename, media_type=media_type, sha256=sha, size_bytes=len(data), version=version,
               replaces_id=old["id"] if old else None, readable=int(problem is None), problem=problem.problem if problem else None, problem_detail=problem.detail if problem else None,
               content_json=dumps(content) if content else None, event_seq=seq, created_at=self._now())
        if old:
            for table in ("facts", "notes"):
                ids = [r[0] for r in c.execute(f"SELECT id FROM {table} WHERE document_id = ?", (old["id"],))]
                store.supersede(c, table, ids, f"{filename} was replaced by version {version}", seq)
        for page in (content or {}).get("pages", []):
            for sentence in re.split(r"(?<=[.!?])\s+|\n", "\n".join(page_lines(page))):
                if aimed_at_software(sentence):
                    where = locate_quote(content, page["no"], sentence.strip())
                    store.add_note(c, sid, {"kind": "suspicious_text", "key": f"suspicious.{label}", "payload": {"document": filename, "place": where.place, "quote": where.text, "boxes": where.boxes or ([{"span": list(where.span)}] if where.span else [])}}, seq, self._now(), doc_id)
                    return

    def deliver(self, key: str, actor: Actor, background: bool = True) -> str:
        waiting = next((w for w in self.mailbox.waiting(self._delivered()) if w.key == key), None)
        if waiting is None:
            raise Refused("That email is not waiting in the inbox.")
        return self.accept(waiting.raw, actor, background)

    def deliver_reply(self, sid: str, actor: Actor, background: bool = True) -> str:
        row = self._row(sid)
        if row["status"] != "waiting_on_broker":
            raise Refused("This file is not waiting on the broker.")
        reply = self.mailbox.reply_to(row["source_message_id"])
        if reply is None:
            raise Refused("There is no synthetic reply prepared for this file.")
        return self.accept(reply.raw, actor, background)

    def accept(self, raw: bytes, actor: Actor, background: bool = True, mode: str | None = None) -> str:
        """Receive an email and start the first read. If the agents cannot start, the file still reaches a person."""
        sid, kind = self.receive(raw)
        if kind == "duplicate":
            return sid
        try:
            self.first_read.start(sid, actor, "reply" if kind == "reply" else "first_read", mode, background)
        except RunRefused as e:
            with self.db.tx() as c:
                c.execute("UPDATE submissions SET status = 'with_assistant', version = version + 1 WHERE id = ?", (sid,))
                append(c, self.clock, SYSTEM, "run.refused", f"The agents did not start. {e}", sid, {"reason": str(e)})
        return sid

    def _delivered(self) -> set[str]:
        return {r["internet_message_id"] for r in self.db.all("SELECT internet_message_id FROM messages WHERE direction = 'in'")}

    # --------------------------------------------------------------- guards

    def _row(self, sid: str) -> dict:
        row = self.db.one("SELECT * FROM submissions WHERE id = ?", sid)
        if row is None:
            raise Refused("There is no such file.", "not_found")
        return row

    def _open(self, user: User, sid: str, version: int | None, statuses: tuple[str, ...] = OPEN, preparing: bool = True) -> tuple[store.File, Review]:
        """Checks that apply to every command: role, status, nobody else changed it, and it is yours to work on."""
        if preparing and not user.can_prepare:
            raise Refused(f"{user.role_name} can look at files but not change them.", "forbidden")
        row = self._row(sid)
        if row["status"] == "reading":
            raise Refused("The agents are reading this file. Try again when they finish.")
        if row["status"] not in statuses:
            raise Refused(f"This cannot be done while the file is {STATUS_WORDS[row['status']]}.")
        if version is not None and version != row["version"]:
            raise Refused(CHANGED, "stale")
        holder = USERS.get(row["owner_id"] or "")
        if holder and holder.id != user.id:
            raise Refused(f"{holder.name} is working on this file. Take it over first if you need to.", "not_yours")
        file = store.load(self.db, sid, with_contents=True)
        return file, self.review(file)

    def _touch(self, c, sid: str, seen: int, user: User | None = None, **changes) -> None:
        """Bump the version. Working on a file nobody holds also takes it. `seen` is the version the checks were made on:
        if another request got in since, the write fails and the whole transaction is undone."""
        sets = ["version = version + 1", "updated_at = ?"]
        args: list = [self._now()]
        if user is not None and "owner_id" not in changes:
            sets.append("owner_id = COALESCE(owner_id, ?)")
            args.append(user.id)
        for k, v in changes.items():
            sets.append(f"{k} = ?")
            args.append(v)
        if c.execute(f"UPDATE submissions SET {', '.join(sets)} WHERE id = ? AND version = ?", (*args, sid, seen)).rowcount != 1:
            raise Refused(CHANGED, "stale")

    # ------------------------------------------------------------ preparing

    def take(self, user: User, sid: str) -> None:
        row = self._row(sid)
        if row["status"] not in OPEN:
            raise Refused(f"This file is {STATUS_WORDS[row['status']]}.")
        for_deciders = row["status"] in ("with_underwriter", "referred")
        if for_deciders and not user.can_decide or not for_deciders and not user.can_prepare:
            raise Refused(f"This file is with the {'underwriters' if for_deciders else 'assistants'}.", "forbidden")
        referral = json.loads(row["referral_json"] or "null")
        if row["status"] == "referred" and referral and not (user.id == referral["to"] or outranks(user.role, referral["by_role"])):
            raise Refused("This file was referred to someone with higher authority.", "forbidden")
        with self.db.tx() as c:
            before = USERS.get(row["owner_id"] or "")
            changes = {"owner_id": user.id}
            if row["status"] == "referred" and referral and user.id != referral["by"]:
                changes["referral_json"] = dumps({**referral, "to": user.id})
            self._touch(c, sid, row["version"], **changes)
            append(c, self.clock, person(user), "file.taken", f"Took the file{f' over from {before.name}' if before and before.id != user.id else ''}", sid, {"from": before.id if before else None})

    def correct(self, user: User, sid: str, version: int, field: str, item_no: str | None, value_text: str, document_id: str, place: str, reason: str) -> None:
        """Change a value that was read wrongly or missed. The person must point at where the document says so."""
        file, _ = self._open(user, sid, version)
        spec, reason = FIELDS.get(field), _reason(reason)
        if spec is None:
            raise Refused("There is no such field.")
        if (spec.item is None) != (item_no is None):
            raise Refused(f"{spec.label} {'belongs to a location' if spec.item else 'does not belong to a location'}.")
        doc = self._current(file, document_id)
        try:
            reading = read_value(spec.type, value_text)
        except CannotRead as e:
            raise Refused(f"That is not a usable {spec.label.lower()}: {e}.") from None
        if spec.item == "location":                 # the document may count its locations differently
            item_no = locations_of(file.facts, file.docs).numbers.get((document_id, item_no), item_no)
        where_place, quote, boxes, by_eye = place.strip() or "p1", value_text.strip(), [], False
        content = file.contents.get(document_id)
        if content is None:
            by_eye = True
            reason += " (Read by eye. The document could not be checked by code.)"
        else:
            where_place, quote, boxes = self._find_value(content, spec, place, value_text, reading)
        same = [f for f in file.facts if f.field == field and f.item_no == item_no and f.document_id == document_id]     # other documents still say what they say
        now = self._now()
        with self.db.tx() as c:
            label = spec.label if item_no is None else f"{spec.label}, location {item_no}"
            seq = append(c, self.clock, person(user), "value.corrected", f"{label}: {same[-1].display if same else 'not recorded'} changed to {reading.display}", sid,
                         {"field": field, "item_no": item_no, "before": [{"value": f.value, "document": f.document, "place": f.place} for f in same], "after": reading.value,
                          "document": doc["filename"], "document_id": document_id, "place": where_place, "quote": quote, "reason": reason, "read_by_eye": by_eye})
            store.supersede(c, "facts", [f.id for f in same], f"corrected by {user.name}", seq)
            store.add_fact(c, sid, {"field": field, "item_kind": spec.item, "item_no": item_no, "value": reading.value, "display": reading.display, "rounding": reading.rounding, "place": where_place,
                                    "quote": quote, "boxes": boxes, "basis": "person", "reason": reason}, seq, now, document_id, actor_id=user.id)
            self._touch(c, sid, file.row["version"], user)

    def _find_value(self, content: dict, spec, place: str, value_text: str, reading) -> tuple[str, str, list]:
        try:
            kind, ref = parse_place(place)
            if kind == "page":
                w = locate_quote(content, int(ref), value_text)
                return w.place, w.text, w.boxes or [{"span": list(w.span)}]
            w, cell = locate_cell(content, kind, ref)
            says = read_value(spec.type, cell["v"] if cell else None)
            if says.value != reading.value and not (spec.type == "money" and says.value * 1000 == reading.value):
                raise Refused(f"{w.place} says {says.display}, not {reading.display}. If the document itself is wrong, ask the broker and record the answer.")
            return w.place, w.text, w.boxes
        except NotInDocument as e:
            raise Refused(f"{e} Enter it the way the document shows it. If the document itself is wrong, ask the broker.") from None
        except CannotRead:
            raise Refused(f"{place} does not hold a usable {spec.label.lower()}. If the document leaves it out, ask the broker.") from None

    def confirm_answer(self, user: User, sid: str, version: int, field: str, value_text: str, document_id: str, quote: str) -> None:
        """Record which figure the broker says is right. Needs the broker's own words, from a reply on this file."""
        file, review = self._open(user, sid, version)
        spec = FIELDS.get(field)
        if spec is None or spec.item is not None:
            raise Refused("Only a single value, such as the total, is settled this way. For a location, correct the value and point to the broker's reply.")
        doc = next((d for d in file.all_docs if d["id"] == document_id), None)
        original = self.db.one("SELECT id FROM messages WHERE submission_id = ? AND direction = 'in' ORDER BY id LIMIT 1", sid)["id"]
        if doc is None or doc["message_id"] == original or document_id not in file.contents:
            raise Refused("The answer has to come from the broker's reply, not from the documents that disagree.")
        try:
            page = file.contents[document_id]["pages"][0]["no"] if file.contents[document_id]["pages"] else 0
            w = locate_quote(file.contents[document_id], page, quote)
            reading = read_value(spec.type, within(w.text, value_text))
        except (NotInDocument, CannotRead) as e:
            raise Refused(str(e)) from None
        now = self._now()
        with self.db.tx() as c:
            seq = append(c, self.clock, person(user), "broker.confirmed", f"Recorded the broker's answer: {spec.label.lower()} is {reading.display}", sid,
                         {"field": field, "value": reading.value, "document": doc["filename"], "document_id": document_id, "quote": w.text})
            old = [f.id for f in file.facts if f.field == field and f.basis == "broker_confirmed"]
            store.supersede(c, "facts", old, "a later answer was recorded", seq)
            store.add_fact(c, sid, {"field": field, "value": reading.value, "display": reading.display, "rounding": 1, "place": w.place, "quote": w.text, "boxes": w.boxes or [{"span": list(w.span)}],
                                    "basis": "broker_confirmed", "reason": f"Broker's answer, recorded by {user.name}"}, seq, now, document_id, actor_id=user.id)
            self._touch(c, sid, file.row["version"], user)

    def answer_clause(self, user: User, sid: str, version: int, clause_id: str, result: str, reason: str) -> None:
        file, _ = self._open(user, sid, version)
        clause, reason = self.guide.clauses.get(clause_id), _reason(reason)
        rules = self.guide.rules
        if clause is None:
            raise Refused("There is no such clause.")
        if result not in ("applies", "does_not_apply"):
            raise Refused("Say whether the clause applies or does not apply.")
        before = next((f for f in reversed(file.findings) if f.clause_id == clause_id), None)
        if clause_id not in rules["judgement_clauses"] and clause.section != rules["industry_section"]:      # one that code checks
            if clause.outcome not in ("Refer", "Not accepted"):
                raise Refused("That clause is not one a person answers here.")
            if result == "does_not_apply" and before is None:
                raise Refused("Code checks this clause. A person can raise it, but not set it aside. If a value was read wrongly, correct the value.")
        if before and before.result == "applies" and result == "does_not_apply" and clause.outcome in ("Refer", "Not accepted") and not user.can_decide:
            raise Refused("Only an underwriter can set aside a clause that was found to apply.", "forbidden")
        with self.db.tx() as c:
            seq = append(c, self.clock, person(user), "clause.answered", f"Clause {clause_id} ({clause.title.lower()}): {result.replace('_', ' ')}", sid,
                         {"clause_id": clause_id, "before": before.result if before else None, "after": result, "reason": reason, "guide_version": self.guide.version})
            ids = [r[0] for r in c.execute("SELECT id FROM findings WHERE submission_id = ? AND clause_id = ?", (sid, clause_id))]
            store.supersede(c, "findings", ids, f"answered by {user.name}", seq)
            insert(c, "findings", submission_id=sid, clause_id=clause_id, guide_version=self.guide.version, result=result, reason=reason, evidence_json=dumps(before.evidence if before else []), source="person",
                   actor_id=user.id, event_seq=seq, created_at=self._now())
            self._touch(c, sid, file.row["version"], user)

    def close_item(self, user: User, sid: str, version: int, key: str, reason: str) -> None:
        """Close something only a person can judge, such as 'I have read the scan myself'."""
        file, review = self._open(user, sid, version)
        reason = _reason(reason)
        item = next((i for i in review.items if i.key == key), None)
        if item is None:
            raise Refused("That item is no longer open.")
        if not item.clearable:
            raise Refused("This one cannot be closed by hand. It closes when the file is corrected or the broker answers.")
        with self.db.tx() as c:
            seq = append(c, self.clock, person(user), "item.closed", f"Closed: {item.title}", sid, {"key": key, "title": item.title, "reason": reason})
            store.add_note(c, sid, {"kind": "cleared", "key": key, "payload": {"title": item.title, "reason": reason}}, seq, self._now(), actor_id=user.id)
            self._touch(c, sid, file.row["version"], user)

    def set_aside(self, user: User, sid: str, version: int, document_id: str, reason: str) -> None:
        """Leave out a document the broker has corrected or disowned, such as last year's schedule. It is kept and can be used again.
        Not before the broker has replied: choosing between two documents is the broker's part."""
        file, _ = self._open(user, sid, version)
        doc, reason = self._current(file, document_id), _reason(reason)
        if doc["is_email"]:
            raise Refused("An email from the broker cannot be set aside.")
        if not any(d.from_reply for d in file.docs):
            raise Refused("Ask the broker first. A document can be set aside once the broker has replied.")
        with self.db.tx() as c:
            seq = append(c, self.clock, person(user), "document.set_aside", f"Set aside {doc['filename']}", sid, {"document_id": document_id, "document": doc["filename"], "reason": reason})
            store.add_note(c, sid, {"kind": "set_aside", "key": f"aside.{document_id}", "payload": {"document": doc["filename"], "reason": reason}}, seq, self._now(), document_id, actor_id=user.id)
            self._touch(c, sid, file.row["version"], user)

    def use_again(self, user: User, sid: str, version: int, document_id: str) -> None:
        file, _ = self._open(user, sid, version)
        note = self.db.one("SELECT id FROM notes WHERE submission_id = ? AND kind = 'set_aside' AND document_id = ? AND CAST(id AS TEXT) NOT IN "
                           "(SELECT row_id FROM supersessions WHERE table_name = 'notes') ORDER BY id DESC", sid, document_id)
        doc = next((d for d in file.all_docs if d["id"] == document_id), None)
        if note is None or doc is None:
            raise Refused("That document is not set aside.")
        with self.db.tx() as c:
            seq = append(c, self.clock, person(user), "document.used_again", f"Using {doc['filename']} again", sid, {"document_id": document_id, "document": doc["filename"]})
            store.supersede(c, "notes", [note["id"]], f"used again by {user.name}", seq)
            self._touch(c, sid, file.row["version"], user)

    @staticmethod
    def _current(file: store.File, document_id: str) -> dict:
        doc = next((d for d in file.all_docs if d["id"] == document_id), None)
        if doc is None or doc["replaced"] or doc["set_aside"]:
            raise Refused("Choose a current document from this file.")
        return doc

    # ------------------------------------------------------- asking the broker

    def draft(self, sid: str) -> dict | None:
        return self.db.one("SELECT * FROM messages WHERE submission_id = ? AND direction = 'out' AND status = 'draft' ORDER BY id DESC LIMIT 1", sid)

    def save_draft(self, user: User, sid: str, version: int, subject: str, body: str) -> None:
        file, _ = self._open(user, sid, version)
        d = self.draft(sid)
        subject, body = subject.strip(), body.strip()
        if not subject or len(body) < 20:
            raise Refused("The message needs a subject and some text.")
        with self.db.tx() as c:
            if d:
                c.execute("UPDATE messages SET subject = ?, body = ? WHERE id = ?", (subject, body, d["id"]))
            else:
                row = self._row(sid)
                insert(c, "messages", submission_id=sid, direction="out", status="draft", from_address=ADDRESS, to_address=row["contact_email"], subject=subject, body=body, covers_json="[]", drafted_by=user.name, at=self._now())
            append(c, self.clock, person(user), "draft.edited", "Edited the message to the broker", sid, {"subject": subject, "body": body})
            self._touch(c, sid, file.row["version"], user)

    def send_question(self, user: User, sid: str, version: int, subject: str, body: str) -> None:
        """Approve and send. The person who presses this signs the message. In this demo nothing leaves."""
        self._open(user, sid, version)
        if self._differs(sid, subject, body):
            self.save_draft(user, sid, version, subject, body)
        d, row = self.draft(sid), self._row(sid)
        if d is None:
            raise Refused("There is no message to send.")
        signed = f"{d['body']}\n\nThank you,\n{user.name}\nTarnfield Commercial Insurance"
        how = self.mailbox.send(row["contact_email"], d["subject"], signed)
        edited = bool(d["agent_body"]) and (d["body"] != d["agent_body"] or d["subject"] != d["agent_subject"])
        with self.db.tx() as c:
            c.execute("UPDATE messages SET status = 'sent_simulated', approved_by = ?, body = ?, at = ? WHERE id = ?", (user.name, signed, self._now(), d["id"]))
            append(c, self.clock, person(user), "message.approved", f"Approved a message to {row['contact_name']}{', after editing it' if edited else ''}. Sending is simulated", sid,
                   {"to": row["contact_email"], "subject": d["subject"], "body": signed, "drafted_by": d["drafted_by"], "edited": edited, "covers": json.loads(d["covers_json"] or "[]"), "delivery": how})
            self._touch(c, sid, row["version"], user, status="waiting_on_broker", first_response_at=row["first_response_at"] or self._now())

    def _differs(self, sid: str, subject: str, body: str) -> bool:
        d = self.draft(sid)
        return d is None or d["subject"] != subject.strip() or d["body"] != body.strip()

    # ------------------------------------------------------------ handoffs

    def hand_over(self, user: User, sid: str, version: int, to: str, note: str) -> None:
        file, review = self._open(user, sid, version, ("with_assistant", "waiting_on_broker"))
        target = USERS.get(to)
        if target is None or not target.can_decide:
            raise Refused("Choose an underwriter.")
        if review.items and review.outcome != "Not accepted" and len(note.strip()) < 10:
            raise Refused(f"{len(review.items)} item{'s are' if len(review.items) != 1 else ' is'} still open, so this file cannot be quoted yet. Say why it should go to an underwriter now.")
        with self.db.tx() as c:
            append(c, self.clock, person(user), "file.handed_over", f"Handed over to {target.name}, {target.role_name.lower()}", sid,
                   {"to": to, "note": note.strip(), "open_items": [i.key for i in review.items], "outcome": review.outcome})
            self._touch(c, sid, file.row["version"], status="with_underwriter", owner_id=to, referral_json=None)
        self._policy_create(sid, "submission", self._policy_details(file, review, user), user)

    def send_back(self, user: User, sid: str, version: int, note: str) -> None:
        file, _ = self._open(user, sid, version, ("with_underwriter", "referred"))
        note = _reason(note)
        with self.db.tx() as c:
            append(c, self.clock, person(user), "file.sent_back", "Sent back to the assistants", sid, {"note": note})
            self._touch(c, sid, file.row["version"], status="with_assistant", owner_id=None, referral_json=None)

    # ------------------------------------------------------------ deciding

    def decide(self, user: User, sid: str, version: int, decision: str, rationale: str, refer_to: str | None = None) -> None:
        if not user.can_decide:
            raise Refused("Only an underwriter can quote, decline or refer.", "forbidden")
        file, review = self._open(user, sid, version, ("with_underwriter", "referred"))
        if file.row["owner_id"] != user.id:
            raise Refused("Take the file before deciding on it.", "not_yours")
        rationale = " ".join(rationale.split())
        if len(rationale) < MIN_RATIONALE:
            raise Refused(f"Say why, in at least {MIN_RATIONALE} characters. An auditor will read this.")
        written = [file.packet["why"], file.packet["headline"], *(p["text"] for p in file.packet["points"])] if file.packet else []
        if rationale.lower().rstrip(".") in {t.lower().rstrip(".") for t in written}:
            raise Refused("That is the agent's wording. Give your own reason.")
        referral = json.loads(file.row["referral_json"] or "null")
        target = None
        if decision == "quote":
            blockers = quote_blockers(review, user, referral, self.limits)
            if blockers:
                raise Refused("This file cannot be quoted yet. " + " ".join(b["why"] for b in blockers), "blocked")
        elif decision == "refer":
            target = next((u for u in referral_targets(review, user) if u.id == refer_to), None)
            if target is None:
                raise Refused("Choose someone with enough authority for this file.")
        elif decision != "decline":
            raise Refused("Choose quote, decline or refer.")

        suggestion = suggestion_for(review, user, self.limits)
        followed = None if referral else {"consider_quoting": "quote", "refer": "refer", "consider_declining": "decline"}.get(suggestion["step"]) == decision
        opened = self.db.all("SELECT DISTINCT document_id, place FROM views WHERE submission_id = ? AND user_id = ?", sid, user.id)
        seq_before = self.db.one("SELECT MAX(seq) AS n FROM events")["n"]
        snapshot = self.snapshot(sid, file, review, seq_before) | {"sources_opened": opened, "suggestion": suggestion}
        text = dumps(snapshot)
        digest = hashlib.sha256(text.encode()).hexdigest()
        now = self._now()
        with self.db.tx() as c:
            word = {"quote": "Quote", "decline": "Decline", "refer": f"Refer to {target.name}" if target else ""}[decision]
            seq = append(c, self.clock, person(user), "decision.made", f"Decision: {word}", sid,
                         {"decision": decision, "rationale": rationale, "refer_to": target.id if target else None, "suggestion": suggestion, "followed_suggestion": followed, "authority": review.authority,
                          "limit": None if user.role == LEVELS[-1] else limit_of(user.role, self.limits), "sources_opened": len(opened), "snapshot_sha256": digest, "known_up_to": seq_before})
            insert(c, "decisions", submission_id=sid, decision=decision, actor_id=user.id, actor_role=user.role, rationale=rationale, suggestion=suggestion["step"],
                   followed_suggestion=None if followed is None else int(followed), refer_to=target.id if target else None, snapshot_json=text, snapshot_hash=digest, event_seq=seq, created_at=now)
            if decision == "refer":
                self._touch(c, sid, file.row["version"], status="referred", owner_id=target.id, referral_json=dumps({"by": user.id, "by_name": user.name, "by_role": user.role, "to": target.id, "reason": rationale, "at": now}))
            else:
                self._touch(c, sid, file.row["version"], status={"quote": "quoted", "decline": "declined"}[decision], first_response_at=file.row["first_response_at"] or now)
        if decision != "refer":
            details = self._policy_details(file, review, user) | {"decision": decision, "decided_by": user.name, "decided": now, "rationale": rationale, "snapshot_sha256": digest}
            self._policy_create(sid, "decision", details, user)

    def snapshot(self, sid: str, file: store.File, review: Review, known_up_to: int) -> dict:
        """Everything on the file at this moment, sealed with the decision."""
        run = self.db.one("SELECT id, mode, model, release_id, guide_version, started_at FROM runs WHERE submission_id = ? ORDER BY started_at DESC, rowid DESC LIMIT 1", sid)
        return {
            "file": {k: file.row[k] for k in ("id", "subject", "broker_firm", "contact_name", "received_at", "first_response_at")}, "known_up_to": known_up_to, "as_of": review.as_of,
            "documents": [{k: d[k] for k in ("id", "label", "filename", "version", "sha256", "readable", "problem_detail", "replaced", "set_aside", "type")} for d in file.all_docs],
            "facts": [asdict(f) for f in file.facts], "review": review.as_dict(), "packet": file.packet, "last_run": run,
            "guide": {"version": self.guide.version, "sha256": self.guide.sha256, "rules_sha256": self.guide.rules_sha256},
        }

    # ------------------------------------------------------- policy system

    def _policy_details(self, file: store.File, review: Review, user: User) -> dict:
        single = lambda n: (f.value if (f := file.one(n)) else None)
        return {"insured": single("insured_name"), "broker": file.row["broker_firm"], "business": single("business_description"), "policy_start": single("policy_start"), "cover": single("coverage_requested"),
                "total_insured_value": review.tiv["sum"], "insured_value_settled": review.tiv["settled"], "claims_listed": len(review.claims), "locations": len(review.locations),
                "first_read_file": file.row["id"], "replaces": file.row["policy_record_id"], "confirmed_by": user.name}

    def _policy_create(self, sid: str, kind: str, payload: dict, user: User) -> None:
        """Runs after the change is saved here. If the policy system is down, the file says so and can try again."""
        try:
            rid = self.policy.create(kind, payload, user.name)
        except PolicySystemDown as e:
            with self.db.tx() as c:
                append(c, self.clock, SYSTEM, "policy.failed", f"Could not create the {kind} record. {e}", sid, {"kind": kind, "payload": payload})
            return
        with self.db.tx() as c:
            c.execute("UPDATE submissions SET policy_record_id = ? WHERE id = ?", (rid, sid))
            append(c, self.clock, SYSTEM, "policy.created", f"Created {kind} record {rid} in the policy system", sid, {"record": rid, "kind": kind, "payload": payload})

    def pending_policy(self, sid: str) -> dict | None:
        """The last record that failed to save, if nothing has saved since."""
        last = self.db.one("SELECT type, payload_json FROM events WHERE submission_id = ? AND type IN ('policy.failed','policy.created') ORDER BY seq DESC LIMIT 1", sid)
        return json.loads(last["payload_json"]) if last and last["type"] == "policy.failed" else None

    def retry_policy(self, user: User, sid: str) -> None:
        pending = self.pending_policy(sid)
        if pending is None:
            raise Refused("There is nothing waiting to be saved to the policy system.")
        self._policy_create(sid, pending["kind"], pending["payload"], user)
        if self.pending_policy(sid):
            raise Refused("The policy system is still not answering. Nothing was lost. Try again later.", "unavailable")

    # ------------------------------------------------------------- reading

    def record_view(self, user: User, sid: str, document_id: str, place: str | None) -> None:
        with self.db.tx() as c:
            insert(c, "views", submission_id=sid, user_id=user.id, document_id=document_id, place=place, at=self._now())

    def permissions(self, user: User, file: store.File, review: Review) -> dict:
        """What this person can do now, and why not where they cannot. Drives the buttons."""
        row, status = file.row, file.row["status"]
        referral = json.loads(row["referral_json"] or "null")
        mine, held = row["owner_id"] == user.id, bool(row["owner_id"])
        deciding = status in ("with_underwriter", "referred")
        can_work = user.can_prepare and status in OPEN and (mine or not held) and (not deciding or user.can_decide)
        targets = referral_targets(review, user) if user.can_decide else []
        return {
            "take": status in OPEN and not mine and (user.can_decide if deciding else user.can_prepare),
            "work": can_work,
            "send_question": can_work and status in ("with_assistant", "with_underwriter", "referred"),
            "read_again": can_work,
            "hand_over": can_work and not deciding,
            "send_back": deciding and mine,
            "decide": deciding and mine and user.can_decide,
            "quote_blockers": quote_blockers(review, user, referral, self.limits) if user.can_decide else [],
            "refer_to": [{"id": u.id, "name": u.name, "role": u.role_name} for u in targets],
            "limit": None if user.role == LEVELS[-1] or not user.can_decide else limit_of(user.role, self.limits),
            "suggestion": suggestion_for(review, user, self.limits) if user.can_decide else review.suggestion,
        }


STATUS_WORDS = {"received": "waiting to be read", "reading": "being read", "with_assistant": "with the assistants", "waiting_on_broker": "waiting on the broker",
                "with_underwriter": "with an underwriter", "referred": "referred", "quoted": "quoted", "declined": "declined"}


def _reason(text: str) -> str:
    text = " ".join((text or "").split())
    if len(text) < 5:
        raise Refused("Give a short reason. It goes on the record.")
    return text


def _try_parse(filename: str, data: bytes) -> tuple[dict | None, Unreadable | None]:
    try:
        return parse_document(filename, data), None
    except Unreadable as e:
        return None, e


