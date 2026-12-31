"""The guide checker: which clauses of the appetite guide does this submission touch, and on what evidence?"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Literal

from pydantic import Field as Describe

from ..domain.checks import join
from ..domain.guide import Clause, Guide
from ..ingestion.documents import page_lines
from ..ingestion.evidence import NotInDocument, find_quote, locate_cell, parse_place
from .loop import Agent, Rejected, Strict, Tool

PROMPT = (Path(__file__).parent / "prompts" / "guide_checker.md").read_text()


class SearchGuide(Strict):
    query: str = Describe(description="A few words, such as 'machine shop paint booth'")


class OpenSections(Strict):
    sections: list[int] = Describe(description="Section numbers, such as [4, 5, 6]")


class Quote(Strict):
    document: str = Describe(description="Document label, such as D1")
    place: str = Describe(description="A page such as p1, or a cell such as Sheet1!E4")
    quote: str = Describe(description="The exact words copied from that place")


class Answer(Strict):
    clause_id: str = Describe(description="Such as 6.1")
    result: Literal["applies", "does_not_apply", "cannot_tell"]
    reason: str = Describe(description="One plain sentence")
    evidence: list[Quote] = Describe(description="At least one quote. For cannot_tell, the passage that leaves it open")


class RecordAnswers(Strict):
    answers: list[Answer] = Describe(description="Clauses the submission touches on")
    not_mentioned: list[str] = Describe(description="IDs of checklist clauses that nothing in the submission touches on")


def _bare(clause: str) -> str:
    """The checklist gives number and title, and "5.3 Combustible insulated panels" can only mean 5.3."""
    m = re.match(r"\W*(?:clause\s+)?(\d{1,2}\.\d{1,2})\b", clause, re.I)
    return m[1] if m else clause.strip()


class GuideCheck:
    def __init__(self, guide: Guide, docs: dict[str, dict], follow_up: bool = False):
        """docs: label -> {"id", "filename", "content"} for every readable document. On a follow-up, only the new ones."""
        self.guide, self.docs, self.follow_up = guide, docs, follow_up
        self.opened: set[str] = set()
        self.answers: dict[str, dict] = {}
        self.raised: set[str] = set()           # clauses the agent raised with a quote that was refused, not yet put right
        self.challenged: set[str] = set()       # clauses said to apply although the amount quoted is within the limit
        self.recorded = False
        self.rejected = 0

    def _show(self, clauses: list[Clause]) -> str:
        self.opened |= {c.id for c in clauses}
        return "\n".join(f"{c.id} {c.title} [{c.outcome}] {c.text}" for c in clauses)

    def search(self, a: SearchGuide) -> str:
        return self._show(self.guide.search(a.query)) or "No clause matches those words."

    def open_sections(self, a: OpenSections) -> str:
        found = [c for n in dict.fromkeys(a.sections) for c in self.guide.section(n)]
        if not found:
            raise Rejected("There are no such sections. Sections run from 1 to 10.")
        return self._show(found)

    def record(self, a: RecordAnswers) -> str:
        a = a.model_copy(update={"answers": [x.model_copy(update={"clause_id": _bare(x.clause_id)}) for x in a.answers], "not_mentioned": [_bare(c) for c in a.not_mentioned]})
        lines, bad, filler = [], 0, self._filler(a.answers)
        for clause_id, x, make in [*((x.clause_id, x, lambda x=x: self._check(x, filler)) for x in a.answers), *((c, None, lambda c=c: self._absent(c)) for c in a.not_mentioned)]:
            try:
                self.answers[clause_id] = make()
                self.raised.discard(clause_id)
                lines.append(f"{clause_id}: recorded as {self.answers[clause_id]['result']}")
                if clause_id in self._placed() and self.answers.pop(self.guide.rules["catch_all_clause"], None):
                    lines.append(f"{self.guide.rules['catch_all_clause']}: taken back, because {clause_id} fits")
            except (Rejected, NotInDocument, ValueError) as e:
                bad += 1
                self.rejected += 1
                lines.append(f"{clause_id}: REJECTED. {e}")
                if x and x.result == "applies" and self._answerable(clause_id) and not (clause_id == self.guide.rules["catch_all_clause"] and self._placed()):
                    self.raised.add(clause_id)
        self.recorded = True
        left = self.outstanding()
        if left:
            lines.append(left)
        if bad:
            rest = "The others were recorded. " if bad < len(lines) - bool(left) else ""
            raise Rejected("\n".join(lines) + f"\n{rest}Correct the rejected ones and send only those again.")
        return "\n".join(lines) or "Nothing was sent."

    def outstanding(self) -> str | None:
        """What still has to be answered, or None when the check is complete. Code decides when this agent is done."""
        rules, parts = self.guide.rules, []
        todo = [c for c in rules["judgement_clauses"] if c not in self.answers]
        placed = self.follow_up or self._placed() or self.answers.get(rules["catch_all_clause"], {}).get("result") == "applies"
        if self.follow_up:                      # earlier answers stand, so only what the new documents mention is left to answer
            todo = [c for c in todo if self.word_hits(c)]
            if not self.recorded:
                parts.append("Nothing is recorded yet.")
        if todo:
            parts.append(f"Still to answer: {', '.join(todo)}.")
        if self.raised:
            parts.append(f"You said {', '.join(sorted(self.raised))} applies, but that answer was refused. Put it right: applies with the exact words that show it, or does_not_apply with the passage, or not_mentioned if you were mistaken.")
        if not placed:
            parts.append("The business is not placed yet: record at least one clause from section 4 as applies, with a quote. Use 4.15 if none fits.")
        return " ".join(parts) or None

    def _placed(self) -> list[str]:
        """The industry clauses found to apply, without the one for everything else."""
        rules = self.guide.rules
        return [c for c, x in self.answers.items() if x["result"] == "applies" and self.guide.clauses[c].section == rules["industry_section"] and c != rules["catch_all_clause"]]

    def _answerable(self, clause_id: str) -> bool:
        clause, rules = self.guide.clauses.get(clause_id), self.guide.rules
        return clause is not None and (clause.section == rules["industry_section"] or clause.id in rules["judgement_clauses"])

    @staticmethod
    def _filler(answers: list[Answer]) -> set[str]:
        """Quotes given as the doubt behind more than two clauses. One passage rarely leaves three subjects open."""
        used: dict[str, set[str]] = {}
        for x in answers:
            if x.result == "cannot_tell":
                for q in x.evidence:
                    used.setdefault(" ".join(q.quote.split()).lower(), set()).add(x.clause_id)
        return {quote for quote, clauses in used.items() if len(clauses) > 2}

    def _clause(self, clause_id: str) -> Clause:
        clause = self.guide.clauses.get(clause_id)
        if clause is None:
            raise Rejected("There is no such clause.")
        if not self._answerable(clause_id):
            raise Rejected("Code checks this clause. Leave it out.")
        if clause.id not in self.opened:
            raise Rejected("Read this clause first, with open_sections or search_guide.")
        return clause

    def _absent(self, clause_id: str) -> dict:
        self._clause(clause_id)
        hits = self.word_hits(clause_id)
        if hits:
            label, sentence = hits[0]
            raise Rejected(f"The submission does mention it. {label} says: \"{sentence[:200]}\". Quote that in answers, as applies, does_not_apply or cannot_tell.")
        return {"clause_id": clause_id, "result": "not_mentioned", "reason": "Nothing in the documents mentions it.", "evidence": []}

    def _check(self, x: Answer, filler: set[str] = frozenset()) -> dict:
        self._clause(x.clause_id)
        if x.result == "applies" and x.clause_id == self.guide.rules["catch_all_clause"] and self._placed():
            raise Rejected(f"This clause is only for a business that fits no other clause in its section, and {join(self._placed())} was already recorded as applying. Leave it out.")
        if x.result == "cannot_tell" and any(" ".join(q.quote.split()).lower() in filler for q in x.evidence) and not self.word_hits(x.clause_id):
            raise Rejected("The same passage was given for several clauses and does not mention this one. If nothing mentions the subject, list the clause in not_mentioned.")
        if x.result == "does_not_apply" and not x.evidence:
            return self._absent(x.clause_id)          # no quote to give means it is not mentioned, if the word list agrees
        evidence = []
        for q in x.evidence:
            label = q.document.strip().upper()
            doc = self.docs.get(label)
            if doc is None:
                raise Rejected(f"There is no document {q.document}. Use one of {', '.join(self.docs)}.")
            kind, ref = parse_place(q.place)
            if kind == "page":
                label, where = find_quote({k: d["content"] for k, d in self.docs.items()}, label, int(ref), q.quote)
                doc = self.docs[label]
            else:
                where, cell = locate_cell(doc["content"], kind, ref)
                if cell is None:
                    raise Rejected(f"Cell {q.place} is blank.")
            evidence.append({"document_id": doc["id"], "document": doc["filename"], "place": where.place, "quote": where.text,
                             "boxes": where.boxes, "span": list(where.span) if where.span else None})
        if not evidence:
            hint = " If nothing mentions the subject, list the clause in not_mentioned." if x.result == "cannot_tell" else ""
            raise Rejected(f"'{x.result}' needs a quote from the submission.{hint}")
        if x.result == "does_not_apply":
            self._must_face_what_is_there(x.clause_id, evidence)
        self._compare_amounts(x, evidence)
        return {"clause_id": x.clause_id, "result": x.result, "reason": " ".join(x.reason.split())[:300], "evidence": evidence}

    def _must_face_what_is_there(self, clause_id: str, evidence: list[dict]) -> None:
        """Ruling a clause out with an unrelated quote would hide the passage that matters. Every document that mentions
        the subject has to be quoted where it does."""
        faced = {e["document_id"] for e in evidence if self.guide.word_hits(clause_id, e["quote"])}
        for label, sentence in self.word_hits(clause_id):
            if self.docs[label]["id"] not in faced:
                raise Rejected(f"The passage that matters is not quoted. {label} says: \"{sentence[:200]}\". Quote that, then say whether the clause applies.")

    def _compare_amounts(self, x: Answer, evidence: list[dict]) -> None:
        """Some clauses turn on an amount. Code compares it. An amount over the limit cannot be ruled out. One within the
        limit is questioned once, because several small amounts can add up to a large one, and then the agent is believed."""
        found = [n for e in evidence for n in self.guide.amounts_in(x.clause_id, e["quote"])]
        if not found:
            return
        rule = self.guide.rules["amounts"][x.clause_id]
        limit, over = f"{rule['above']} {rule['unit']}", [n for n in found if n > rule["above"]]
        if x.result == "does_not_apply" and over:
            raise Rejected(f"The passage says {over[0]:g} {rule['unit']} and the clause is about more than {limit}. Answer applies, or cannot_tell if that number is about something else.")
        if x.result == "applies" and not over and not rule.get("other_ways") and x.clause_id not in self.challenged:
            self.challenged.add(x.clause_id)
            raise Rejected(f"The passage says {max(found):g} {rule['unit']} and the clause is only about more than {limit}. If that is all there is, answer does_not_apply with the same quote. If something else shows it applies, send it again with that quote.")

    def adds_to(self, before: str | None, now: dict) -> bool:
        """On a follow-up, whether an answer about the new documents changes the earlier one. New papers can raise a clause
        or settle a doubt. They cannot quietly drop a clause that was found to apply. A person does that."""
        if before == "applies":
            return False
        if now["result"] == "does_not_apply":
            return before == "cannot_tell" and any(self.guide.word_hits(now["clause_id"], e["quote"]) for e in now["evidence"])
        return now["result"] == "applies" or now["result"] == "cannot_tell" and before != "cannot_tell"

    def word_hits(self, clause_id: str) -> list[tuple[str, str]]:
        out = []
        for label, d in self.docs.items():
            text = "\n".join("\n".join(page_lines(p)) for p in d["content"]["pages"])
            out += [(label, s) for s in self.guide.word_hits(clause_id, text)]
        return out


def guide_agent(check: GuideCheck, insured: str | None) -> Agent:
    guide = check.guide
    passages = []
    for label, d in check.docs.items():
        if d["content"]["kind"] == "xlsx":
            continue
        text = "\n".join(f"[page p{p['no']}]\n" + "\n".join(page_lines(p)) for p in d["content"]["pages"])
        passages.append(f"<document label=\"{label}\" name=\"{d['filename']}\">\n{text}\n</document>")
    checklist = "\n".join(f"- {c} {guide.clauses[c].title}" for c in guide.rules["judgement_clauses"])
    first = f"The submission is for {insured or 'an insured whose name is not yet known'}.\n\n" + "\n\n".join(passages) + f"\n\nChecklist, each needs an answer:\n{checklist}\n\n"
    first += "Also place the business in section 4."
    if check.follow_up:
        first = (f"This submission, for {insured or 'an insured whose name is not yet known'}, was checked before and those answers stand. These documents are new:\n\n" + "\n\n".join(passages) +
                 f"\n\nOpen sections 4, 5 and 6 and look for anything in the new documents that touches on one of these clauses:\n{checklist}\n\n"
                 "Record only the clauses the new documents say something about, each with the passage. Record a section 4 clause only if they change what the business is. "
                 "If they say nothing about any clause, which is common, call record_answers with two empty lists.")
    return Agent("Guide checker", "guide", "Appetite guide", PROMPT, first, [
        Tool("open_sections", "Read every clause in one or more sections of the appetite guide. Section 4 is industries, 5 is buildings, 6 is operations to look for.", OpenSections, check.open_sections),
        Tool("search_guide", "Find clauses of the appetite guide by words. Returns up to five clauses with their full text and what each leads to.", SearchGuide, check.search),
        Tool("record_answers", "Record which clauses apply to this submission, with a reason and quotes. Quotes are checked against the documents, and answers without support are rejected. "
             "Send as many as you can in one call.", RecordAnswers, check.record),
    ], max_turns=14, complete=lambda: check.outstanding() is None)
