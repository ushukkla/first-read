"""The packet writer: a one-page summary for the underwriter and a draft message for the broker."""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from pydantic import Field as Describe

from ..domain.checks import Review, join
from ..domain.fields import FIELDS, STATES, clean, money
from .loop import Agent, Rejected, Strict, Tool

PROMPT = (Path(__file__).parent / "prompts" / "packet_writer.md").read_text()

NextStep = Literal["consider_quoting", "refer", "ask_broker", "check_first", "consider_declining"]

# A message to a broker must not commit Tarnfield to anything.
COMMITMENT = re.compile(r"\b(?:we (?:will|can|are able to|are happy to|would) (?:quote|offer|cover|insure|bind|approve)|is approved|has been approved|"
                        r"we(?:'ve| have) approved|you(?:'re| are) covered|cover is in place|bound\b|our (?:price|premium|quote) (?:is|will)|we(?:'ll| will) decline|has been declined)", re.I)
_NUMBER = re.compile(r"\$\s?\d(?:[\d,]*\d)?(?:\.\d+)?(?:\s?(?:million|thousand|m|k)\b)?|\b\d(?:[\d,]*\d)?(?:\.\d+)?\s?(?:%|percent|million)|\b\d{1,3}(?:,\d{3})+\b", re.I)


_COMPARED = re.compile(r"\b(above|exceed(?:s|ing)?|over|more than|greater than|below|under|within|less than)\b[^.;:$\d]{0,40}(\$\s?\d(?:[\d,]*\d)?(?:\.\d+)?(?:\s?(?:million|m)\b)?)", re.I)
_PARTLY = re.compile(r"\b(?:only|others?|except|rest|some|most|but)\b", re.I)      # a sentence that does not speak for everything it cites
_LINE_CODE = re.compile(r"\b[LCT]\d{1,2}\b")


class Question(Strict):
    item: str = Describe(description="The code of the open question this settles, such as missing.year_built")
    text: str = Describe(description="The question as the broker will read it")


class BrokerMessage(Strict):
    subject: str
    opening: str = Describe(description="Greet the contact by first name, then one sentence saying why we are writing")
    questions: list[Question]
    closing: str = Describe(description="One sentence. No sign-off and no name")


class Point(Strict):
    text: str = Describe(description="One short sentence")
    based_on: list[str] = Describe(description="Codes of the lines it rests on, such as L4 or C1")


class SubmitPacket(Strict):
    headline: str
    points: list[Point]
    next_step: NextStep
    why: str
    broker_message: BrokerMessage | None


@dataclass(frozen=True)
class Line:
    """One line of what the writer is given: the code it cites, and where a person can check it."""
    code: str
    text: str
    label: str
    evidence: dict | None = None
    clause_id: str | None = None


class PacketDraft:
    """`general` is text whose figures may be used anywhere, such as the clauses that apply. So may the authority `limits`."""

    def __init__(self, review: Review, contact_first_name: str, singles: list[tuple[str, dict]], general: str = "", limits: tuple[int, ...] = ()):
        self.review, self.contact = review, contact_first_name
        self.lines = {x.code: x for x in lines_of(review, singles)}
        self.brief = brief(review, list(self.lines.values()))
        insured = re.sub(r",?\s+(?:inc|llc|ltd|corp|corporation|company|co|lp|llp)\.?$", "", next((f["value"] for code, f in singles if code == "insured"), ""), flags=re.I)
        self._insured = re.compile(rf"\b{re.escape(insured)}\b", re.I) if insured else None
        self._general, self._limits = _numbers_in(general) | set(limits), set(limits)
        self._known = _numbers_in(self.brief) | self._general
        self._told: set[str] = set()
        self.result: dict | None = None
        self.rejected = 0

    def submit(self, a: SubmitPacket) -> str:
        problems = self._problems(a)
        if problems:
            self.rejected += 1
            repeated = [p for p in problems if p in self._told]
            self._told |= set(problems)
            again = " You have sent this before. Change what is named here, or leave that sentence out." if repeated else ""
            raise Rejected("Not submitted. " + " ".join(f"({i}) {p}" for i, p in enumerate(problems, start=1)) + again)
        packet = _each_text(a.model_dump(), self._without_codes)
        packet["points"] = [{"text": said["text"], "sources": [{"label": x.label, "evidence": x.evidence, "clause_id": x.clause_id} for x in self._cited(p)]}
                            for p, said in zip(a.points, packet["points"])]
        self.result = packet
        return "Submitted."

    def _without_codes(self, text: str) -> str:
        """Codes such as L2 mean nothing to a reader. One in brackets is dropped, a bare one becomes the name it stands for, and
        a next step is written as words."""
        in_file = " ".join(x.text for x in self.lines.values())          # "Unit C2" in an address is not a code
        names = {c: x.evidence["document"] if c[0] == "T" and x.evidence else x.label for c, x in self.lines.items() if _LINE_CODE.fullmatch(c) and not re.search(rf"\b{c}\b", in_file)}
        code = rf"\b(?:{'|'.join(names) or '(?!)'})\b"
        text = re.sub(rf"\s*[(\[]{code}(?:(?:,| and|, and) {code})*[)\]]", "", text)
        text = re.sub(code, lambda m: names[m[0]], text)
        text = re.sub(r"\b(?:consider_quoting|ask_broker|check_first|consider_declining)\b", lambda m: m[0].replace("_", " "), text).replace("next_step", "the next step")
        return re.sub(r"\[(\d{1,2}\.\d{1,2})\]", r"\1", text)

    def _cited(self, p: Point) -> list[Line]:
        return [self.lines[c] for c in dict.fromkeys(_code(c) for c in p.based_on) if c in self.lines]

    def _problems(self, a: SubmitPacket) -> list[str]:
        """Everything wrong with it at once, so the writer can fix it in one go."""
        out, n = [], len(a.points)
        if not 2 <= n <= 6:
            keep = self._strict("Not accepted") + self._strict("Refer")
            out.append(f"Give three to five points, not {n}." + (f" Leave out the {n - 5} that matter least" + (f", and keep what triggers {_clauses(keep)}." if keep else ".") if n > 6 else ""))
        totals = {self.review.tiv["sum"], self.review.tiv["highest"], *(s["value"] for s in self.review.tiv["stated"])}
        if not self.review.tiv["settled"] and any(v in totals for _, v in _numbers(a.headline)):
            out.append("The insured value is not settled, so the headline must not give a total. Say it is not settled instead.")
        out += self._state_problem("The headline", a.headline)
        for i, p in enumerate(a.points, start=1):
            out += self._point_problems(f"Point {i}", p)
        cited = {_code(c) for p in a.points for c in p.based_on}
        unseen = [c for o in ("Not accepted", "Refer") for c in self._strict(o) if c not in cited]
        if unseen:
            out.append(f"No point cites {_clauses(unseen)}. The underwriter has to find every exception in the summary, so say what triggers it and cite the clause.")
        out += self._step_problems(a.next_step) or self._message_problems(a)
        m = a.broker_message
        texts = [("The headline", a.headline), ("The reason", a.why)]
        if m:
            texts += [("The subject", m.subject), ("The opening", m.opening), ("The closing", m.closing), *[(f"Question {i}", q.text) for i, q in enumerate(m.questions, start=1)]]
        for where, text in texts:
            out += [_invented(where, token) for token, value in _numbers(text) if value not in self._known]
        for where, text in [*texts, *((f"Point {i}", p.text) for i, p in enumerate(a.points, start=1))]:
            out += self._limit_problem(where, text)
        return out

    def _limit_problem(self, where: str, text: str) -> list[str]:
        """A sentence that puts the insured value above or below an authority limit has to have it the right way round."""
        amount, out = self.review.authority["amount"], []
        for m in _COMPARED.finditer(text):
            limit = _numbers(m[2])[0][1]
            if not self.review.tiv["settled"] or limit not in self._limits:      # while figures disagree, a sentence may weigh one against the other
                continue
            says_above = m[1].lower() in ("above", "over", "more than", "greater than") or m[1].lower().startswith("exceed")
            if re.search(r"\b(?:not|never|no)\W+(?:\w+\W+){0,2}$", text[:m.start()], re.I):
                says_above = not says_above
            if says_above != (amount > limit):
                out.append(f"{where} says '{m[0]}', but the insured value is {money(amount)}.")
        return out

    def _point_problems(self, where: str, p: Point) -> list[str]:
        codes = [_code(c) for c in p.based_on]
        unknown = [c for c in codes if c not in self.lines]
        if unknown:
            return [f"{where} cites {', '.join(unknown)}, which is not a code. Use the codes in square brackets, such as {next(iter(self.lines))}. If none of those lines supports the point, leave the point out."]
        if not codes:
            return [f"{where} does not say what it rests on. Give the codes of the lines in based_on."]
        cited = " ".join(self.lines[c].text for c in codes)
        out, given = [], _numbers_in(cited) | self._general
        for token, value in _numbers(p.text):
            if value not in self._known:
                out.append(_invented(where, token))
            elif value not in given:
                holder = next(c for c, line in self.lines.items() if value in _numbers_in(line.text))
                out.append(f"{where} says '{token}', but the lines it cites do not. Add {holder} to its based_on.")
        named = self._named(p.text)
        out += [f"{where} names {e['name']} but does not cite L{e['no']}." for e in named if e["name"] not in cited]
        if not named and re.search(r"sprinkler", p.text, re.I) and not _PARTLY.search(p.text):
            out += self._sprinkler_problem(where, p.text, codes)
        return out + self._state_problem(where, p.text, codes)

    def _without_insured(self, text: str) -> str:
        """"Tolland Furniture" is not about the Tolland location, and "Ohio Valley Paper" is not about Ohio."""
        return self._insured.sub("", text) if self._insured else text

    def _named(self, text: str) -> list[dict]:
        text = self._without_insured(text)
        return [e for e in self.review.locations if re.search(rf"\b{re.escape(e['name'])}\b", text)]

    def _state_problem(self, where: str, text: str, codes: list[str] | None = None) -> list[str]:
        """States named in a sentence have to be those of the locations it is about. Without codes it is about all of them."""
        said = _states_in(self._without_insured(text))
        if not said or _PARTLY.search(text):
            return []
        about = self._named(text) or [e for e in self.review.locations if codes is None or f"L{e['no']}" in codes]
        there = {e["state"]["value"] for e in about if e.get("state") and e["state"]["value"]}
        if not there or said == there:
            return []
        return [f"{where} says {join(sorted(said))}, but the locations it is about are in {join(sorted(there))}. Name all of those states or none."]

    def _sprinkler_problem(self, where: str, text: str, codes: list[str]) -> list[str]:
        """A sentence about sprinklers that names no location covers all of those it cites, so it has to be true of each."""
        denies = bool(re.search(r"\b(?:no|not|none|lacks?|without|neither)\b|unsprinklered", text, re.I))
        wrong = [e["name"] for e in self.review.locations if f"L{e['no']}" in codes and "sprinklered" in e and e["sprinklered"]["value"] is denies]
        if not wrong:
            return []
        return [f"{where} is not true of {join(wrong)}, which {'has' if denies else 'does not have'} sprinklers throughout. Say which locations do and which do not." if len(wrong) == 1 else
                f"{where} is not true of {join(wrong)}, which {'have' if denies else 'do not have'} sprinklers throughout. Say which locations do and which do not."]

    def _strict(self, outcome: str) -> list[str]:
        return sorted({g["clause_id"] for g in self.review.guide if g["result"] == "applies" and g["outcome"] == outcome}, key=lambda c: [int(x) for x in c.split(".")])

    def _step_problems(self, step: str) -> list[str]:
        """The writer may be more careful than the facts require, never less, and it may not turn business down without a clause."""
        r, outside, refer = self.review, self._strict("Not accepted"), self._strict("Refer")
        asks = [i.key for i in r.items if i.ask]
        because = lambda why: [f"next_step cannot be {step}: {why}"]
        if step == "consider_declining":
            return [] if outside else because("no clause marked Not accepted applies.")
        if outside:
            return because(f"{_clauses(outside)}, marked Not accepted, applies." if len(outside) == 1 else f"{_clauses(outside)}, marked Not accepted, apply.")
        if step == "ask_broker":
            return [] if asks else because("there is no open question for the broker.")
        if asks and step != "check_first":
            return because(f"there are open questions for the broker: {', '.join(asks)}.")
        if step == "check_first":
            return []
        if step == "consider_quoting" and refer:
            return because(f"{_clauses(refer)}, marked Refer, {'applies' if len(refer) == 1 else 'apply'}.")
        if r.items:
            return because("something is listed for a person to check, so it is check_first.")
        above = r.authority["level"] != "underwriter"
        if step == "consider_quoting" and above:
            return because("the insured value is above $10,000,000.")
        if step == "refer" and not (above or refer):
            return because("no clause marked Refer applies and the insured value is within $10,000,000.")
        return []

    def _message_problems(self, a: SubmitPacket) -> list[str]:
        asks, m, out = [i.key for i in self.review.items if i.ask], a.broker_message, []
        if a.next_step != "ask_broker":
            return ["Give broker_message only when next_step is ask_broker. Otherwise null."] if m else []
        if m is None:
            return ["next_step is ask_broker, so broker_message is needed."]
        covered = {_code(q.item) for q in m.questions}
        unknown, missed = covered - set(asks), [k for k in asks if k not in covered]
        if unknown:
            out.append(f"There is no open question called {', '.join(sorted(unknown))}. The codes are: {', '.join(asks) or 'none'}.")
        if missed:
            out.append(f"The message leaves out {', '.join(missed)}. Ask everything in one message.")
        if len(m.opening.split()) < 6:
            out.append("The opening needs a sentence after the greeting that says why we are writing.")
        if len(m.closing.split()) < 3:
            out.append("Add one closing sentence.")
        promised = COMMITMENT.search(" ".join([m.subject, m.opening, m.closing, *[q.text for q in m.questions]]))
        if promised:
            out.append(f"The message must not commit us to anything. Remove '{promised[0]}'.")
        return out


def _each_text(value, change):
    """The same structure with `change` applied to every sentence in it. Codes given as codes are left alone."""
    if isinstance(value, dict):
        return {k: v if k in ("item", "based_on", "next_step") else _each_text(v, change) for k, v in value.items()}
    if isinstance(value, list):
        return [_each_text(v, change) for v in value]
    return change(value) if isinstance(value, str) else value


def _code(text: str) -> str:
    """The code on its own, from "L4", "[L4]" or "[L4] Location Erie"."""
    return text.strip().lstrip("[").split("]")[0].strip()


def _clauses(ids: list[str]) -> str:
    return f"clause{'s' if len(ids) > 1 else ''} {join(ids)}"


def _invented(where: str, token: str) -> str:
    return f"{where} says '{token}', which is not in the file. If you worked it out yourself, take it out. Code does the arithmetic."


def _states_in(text: str) -> set[str]:
    found = {c for c in re.findall(r"\b[A-Z]{2}\b", text) if c in STATES}
    for code, name in sorted(STATES.items(), key=lambda s: -len(s[1])):       # West Virginia before Virginia
        if re.search(rf"\b{name}\b", text):
            found.add(code)
            text = text.replace(name, "")
    return found


def _numbers(text: str) -> list[tuple[str, float]]:
    out = []
    for m in _NUMBER.finditer(clean(text)):
        token = m[0]
        digits = re.search(r"\d[\d,]*(?:\.\d+)?", token)[0].replace(",", "")
        scale = 1_000_000 if re.search(r"million|m\b", token, re.I) else 1_000 if re.search(r"thousand|k\b", token, re.I) else 1
        out.append((token, round(float(digits) * scale, 2)))
    return out


def _numbers_in(text: str) -> set[float]:
    plain = {round(float(n.replace(",", "")), 2) for n in re.findall(r"\d[\d,]*(?:\.\d+)?", text) if n.replace(",", "").replace(".", "")}
    return plain | {v for _, v in _numbers(text)}


def lines_of(r: Review, singles: list[tuple[str, dict]]) -> list[Line]:
    """Every established fact, open question and clause, each with a short code. `singles` are (code, fact) pairs."""
    out = [Line(code, f"{FIELDS[f['field']].label}: {f['display']}", FIELDS[f["field"]].label, f) for code, f in singles]
    for e in r.locations:
        parts = [f"{FIELDS[f].label.lower()} {e[f]['display']}" for f in ("address", "state", "occupancy", "building_value", "contents_value", "business_income_value",
                                                                         "year_built", "construction", "sprinklered", "stories") if f in e and e[f]["value"] is not None]
        at = next((e[f] for f in ("address", "city", "building_value") if f in e and e[f]["value"] is not None), None)
        out.append(Line(f"L{e['no']}", f"Location {e['name']}: " + ", ".join(parts), e["name"], at))
    for c in r.claims:
        fields = [c[f] for f in ("claim_date", "claim_cause", "claim_amount", "claim_status") if f in c]
        out.append(Line(f"C{c['no']}", "Claim: " + ", ".join(f["display"] for f in fields), f"Claim {c['no']}", fields[0] if fields else None))
    t = r.tiv
    if t["sum"] is not None:
        out.append(Line("sum", f"Sum of all locations: {money(t['sum'])}. The insured value is {'settled' if t['settled'] else 'NOT settled'}.", "Sum of locations"))
    for i, s in enumerate(t["stated"], start=1):
        text = f"Stated total: {s['display']} in {s['document']}" + (" (rounded)" if s["rounded"] else "") + ("" if s["agrees"] else f", differs from the sum by {money(abs(s['difference']))}")
        out.append(Line(f"T{i}", text + (f". {s['reason']}" if s.get("reason") else ""), f"Total in {s['document']}", s))
    for i in r.items:
        at = next((e for e in i.evidence if e.get("document_id") and e.get("place")), None)
        out.append(Line(i.key, f"{i.title}. {i.detail}" + (f" Suggested wording: {i.ask}" if i.ask else ""), i.title, at))
    for g in r.guide:
        if g["result"] == "applies" and g["clause_id"] not in {x.code for x in out}:
            out.append(Line(g["clause_id"], f"{g['title']} [{g['outcome']}]: {g['reason']}", f"Clause {g['clause_id']}", next(iter(g["evidence"]), None), g["clause_id"]))
    return out


def brief(r: Review, lines: list[Line]) -> str:
    """What the writer is given. It does not include the next step that code would choose."""
    asks, others, clauses = {i.key for i in r.items if i.ask}, {i.key for i in r.items if not i.ask}, {x.code for x in lines if x.clause_id}
    show = lambda wanted: [f"[{x.code}] {x.text}" for x in lines if wanted(x.code)]
    out = ["FACTS", *show(lambda c: c not in asks | others | clauses), *([] if r.claims else ["No claims are listed."])]
    out += ["", "OPEN QUESTIONS FOR THE BROKER", *(show(lambda c: c in asks) or ["none"])]
    if others:
        out += ["", "FOR A PERSON TO CHECK, not for the broker", *show(lambda c: c in others)]
    out += ["", "GUIDE CLAUSES THAT APPLY", *(show(lambda c: c in clauses) or ["none"])]
    return "\n".join(out)


def packet_agent(draft: PacketDraft) -> Agent:
    first = f"The broker's contact is {draft.contact}.\n\n{draft.brief}\n\nWrite the packet."
    return Agent("Packet writer", "packet", "First-read packet", PROMPT, first, [
        Tool("submit_packet", "Submit the summary, the next step and, if the broker must be asked something, the draft message. Rejected if it uses a figure that is not in the lines it cites, "
             "leaves out an open question, or commits the company to anything.", SubmitPacket, draft.submit, finishes=True)], max_turns=7)
