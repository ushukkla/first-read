"""Deterministic review of a file: arithmetic, dates, completeness, conflicts, coded guide rules, authority.

Everything here is a pure function of the facts on file and today's date. No model is involved, so the
same file always gives the same answer, and that answer can be recomputed for any past moment.
"""
from __future__ import annotations

from collections import defaultdict
from dataclasses import asdict, dataclass, field
from datetime import date, timedelta
from typing import Any

from .authority import level_for
from .fields import FIELDS, VALUE_FIELDS, money, same_name, same_place, show_date
from .guide import OUTCOME_RANK, Guide


# ------------------------------------------------------------------ inputs


@dataclass
class Fact:
    id: int
    field: str
    value: Any
    display: str
    basis: str = "stated"           # stated | inferred | person | broker_confirmed
    item_kind: str | None = None
    item_no: str | None = None
    rounding: float = 1
    document_id: str | None = None
    document: str | None = None     # label shown to people, such as "Lakefront_SOV_2027.xlsx"
    place: str | None = None
    quote: str | None = None
    boxes: list | None = None
    actor: str | None = None
    reason: str | None = None
    seq: int = 0


@dataclass
class Doc:
    id: str
    label: str
    filename: str
    is_email: bool = False
    readable: bool = True
    problem: str | None = None
    problem_detail: str | None = None
    version: int = 1
    type: str | None = None
    seq: int = 0                    # when it arrived, as a place in the audit log
    from_reply: bool = False        # came after the first email


@dataclass
class Finding:
    clause_id: str
    result: str                     # applies | does_not_apply | not_mentioned | cannot_tell
    reason: str
    evidence: list = field(default_factory=list)
    source: str = "agent"           # agent | person | rule
    actor: str | None = None


@dataclass
class Note:
    kind: str                       # uncounted_row | unused_sheet | sheet_doubt | version_doubt | hidden_cells | scaled | column_doubt | read_failed | suspicious_text | not_agent_read | guide_unfinished | claims_unmapped | set_aside | cleared
    key: str
    payload: dict
    document_id: str | None = None
    actor: str | None = None


# ----------------------------------------------------------------- outputs


@dataclass
class OpenItem:
    key: str
    kind: str                       # missing | conflict | stale | unreadable | unsure | suspicious
    title: str
    detail: str
    ask: str | None = None          # the question for the broker, when the broker can settle it
    clearable: bool = False         # a person may close it with a reason
    evidence: list = field(default_factory=list)


@dataclass
class Review:
    as_of: str
    locations: list[dict]
    claims: list[dict]
    claims_reports: list[dict]      # each current claims report: when it was issued and what it covers
    tiv: dict
    essentials: list[dict]
    items: list[OpenItem]           # everything that blocks a quote
    notices: list[dict]             # worth knowing, blocks nothing
    guide: list[dict]
    outcome: str | None             # strictest guide outcome that applies
    authority: dict
    suggestion: dict

    def as_dict(self) -> dict:
        return asdict(self)


def ref(f: Fact) -> dict:
    return {"fact_id": f.id, "field": f.field, "item_no": f.item_no, "value": f.value, "display": f.display, "basis": f.basis, "document_id": f.document_id,
            "document": f.document, "place": f.place, "quote": f.quote, "boxes": f.boxes, "actor": f.actor, "reason": f.reason}


def join(names: list[str]) -> str:
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1] if names else ""


# --------------------------------------------------------------- locations


Rows = dict[str, dict[str, Fact]]            # number -> field -> fact
BY_PEOPLE = ("person", "broker_confirmed")
COMPARED = tuple(f.name for f in FIELDS.values() if f.item == "location" and f.essential and f.name != "address")


def _in_order(rows: Rows) -> Rows:
    return dict(sorted(rows.items(), key=lambda kv: (len(kv[0]), kv[0])))


@dataclass
class Locations:
    """One list of locations, and everything other documents say differently about them."""
    rows: Rows
    rivals: list[tuple[str, Fact, Fact]] = field(default_factory=list)      # location, the fact used, what another document says
    elsewhere: list[tuple[str, dict[str, Fact]]] = field(default_factory=list)   # locations that only another document lists
    numbers: dict[tuple[str | None, str], str] = field(default_factory=dict)     # (document, our number) -> the number that document uses


def locations_of(facts: list[Fact], docs: list[Doc]) -> Locations:
    """Several documents can list the locations. One list is used and the others are held against it: the one that agrees with
    most of the totals stated, then a schedule before anything else, then the fullest, then the newest. Nothing is
    overwritten: where two documents differ, that is a question, and where only one gives a value, it fills the gap. Only
    what a person recorded from the broker's reply settles a difference."""
    lists: dict[str | None, Rows] = {}
    for f in sorted((f for f in facts if f.item_kind == "location" and f.item_no is not None), key=lambda f: (f.basis == "person", f.seq, f.id)):
        lists.setdefault(f.document_id, {}).setdefault(f.item_no, {})[f.field] = f      # a person's correction is what the document says
    schedules, replies = {d.id for d in docs if d.type == "schedule_of_values"}, {d.id for d in docs if d.from_reply}
    totals = [f for f in facts if f.field == "stated_total" and _known(f)]

    def standing(doc: str | None) -> tuple:
        amounts = [r[v].value for r in lists[doc].values() for v in VALUE_FIELDS if _known(r.get(v))]
        agree = sum(_agrees(t, sum(amounts)) for t in totals) if amounts else 0
        return agree, doc in schedules and bool(amounts), len(amounts), max(f.seq for r in lists[doc].values() for f in r.values())
    main = max(lists, key=standing, default=None)
    out, others = Locations({no: dict(r) for no, r in lists.pop(main, {}).items()}), []
    for doc, rows in lists.items():
        taken: set[str] = set()
        for no, r in rows.items():
            at = _same_location(no, r, out.rows, taken)
            if at is None:
                out.elsewhere.append((_location_name(no, r), r))
            else:
                taken.add(at)
                out.numbers[doc, at] = no
                others += [(at, f) for f in r.values()]
    answer = lambda f: f.basis == "person" and f.document_id in replies
    for no, f in sorted(others, key=lambda x: (not answer(x[1]), x[1].seq)):            # the broker's answers first, then what is held against them
        used = out.rows[no].get(f.field)
        if not _known(f):
            continue
        if not _known(used) or answer(f) and f.seq > used.seq:
            out.rows[no][f.field] = f
        elif f.field in COMPARED and f.value != used.value and not (answer(used) and f.seq < used.seq):
            out.rivals.append((no, used, f))
    out.rows = _in_order(out.rows)
    return out


def _same_location(no: str, facts: dict[str, Fact], rows: Rows, taken: set[str]) -> str | None:
    """Which row is the same place: by street address, or by town and then number where a list gives no addresses."""
    if all(f.basis == "person" for f in facts.values()):         # a person chose the location by our number
        return no if no in rows else None
    at = lambda r: tuple(str(r[f].value) if _known(r.get(f)) else None for f in ("address", "city"))
    mine, free = at(facts), {n: at(r) for n, r in rows.items() if n not in taken}
    fits = [n for n, there in free.items() if same_place(mine, there)]
    if not fits:
        fits = [n for n, there in free.items() if not (mine[0] and there[0]) and mine[1] and there[1] and mine[1].lower() == there[1].lower()]
    if not fits:
        fits = [n for n, there in free.items() if n == no and (not any(mine) or not any(there))]
    return no if no in fits else fits[0] if fits else None


def _claims(facts: list[Fact]) -> Rows:
    """Every claim once. A newer report often repeats the claims of an older one."""
    rows: Rows = {}
    for f in sorted(facts, key=lambda f: (f.basis in BY_PEOPLE, f.seq, f.id)):
        if f.item_kind == "claim" and f.item_no is not None:
            rows.setdefault(f.item_no, {})[f.field] = f
    seen: dict[tuple, str | None] = {}
    for no, r in list(rows.items()):
        said = tuple(r[f].value if _known(r.get(f)) else None for f in ("claim_date", "claim_amount"))
        source = next(iter(r.values())).document_id
        if None not in said and seen.setdefault(said, source) != source:
            del rows[no]
    return _in_order(rows)


def _location_name(no: str, facts: dict[str, Fact]) -> str:
    for name in ("city", "address"):
        if name in facts and facts[name].value:
            return str(facts[name].value)
    return f"Location {no}"


def _known(f: Fact | None) -> bool:
    return f is not None and f.value is not None and f.basis != "inferred"


# --------------------------------------------------------------------- TIV


def _agrees(stated: Fact, total: float) -> bool:
    """To the dollar, or to the precision given if the stated figure is rounded."""
    return abs(stated.value - total) <= stated.rounding / 2 if stated.rounding > 1 else stated.value == total


def reconcile(listed: Locations, stated: list[Fact], uncounted: list[Note]) -> dict:
    """Add up every location, then hold the sum against every total anyone has stated."""
    locations = listed.rows
    rivals: dict[str, dict[str, Fact]] = defaultdict(dict)
    for no, used, other in listed.rivals:
        if other.field in VALUE_FIELDS and (other.field not in rivals[no] or other.value > rivals[no][other.field].value):
            rivals[no][other.field] = other
    rows, total, complete, row_conflict = [], 0, bool(locations), False
    names = {}
    for no, facts in locations.items():
        base = _location_name(no, facts)
        names[no] = base
    duplicated = {n for n in names.values() if list(names.values()).count(n) > 1}
    for no, facts in locations.items():
        name = f"{names[no]} ({no})" if names[no] in duplicated else names[no]
        values = {f: facts.get(f) for f in VALUE_FIELDS}
        known = [v.value for v in values.values() if _known(v)]
        row_sum = sum(known)
        row_complete = len(known) == len(VALUE_FIELDS)
        complete &= row_complete
        said = facts.get("location_total")
        differs = _known(said) and row_complete and said.value != row_sum
        row_conflict |= differs
        total += row_sum
        rows.append({"no": no, "name": name, "values": {k: (ref(v) if v else None) for k, v in values.items()}, "rivals": {k: ref(v) for k, v in rivals[no].items()},
                     "sum": row_sum, "complete": row_complete,
                     "stated_total": ref(said) if said else None, "differs": differs})

    confirmed = next((f for f in sorted(stated, key=lambda f: -f.seq) if f.basis == "broker_confirmed"), None)
    checks = []
    for f in sorted(stated, key=lambda f: f.seq):
        if f.value is None or f.basis in ("broker_confirmed", "inferred"):
            continue
        diff, rounded, agrees = f.value - total, f.rounding > 1, _agrees(f, total)
        settled = confirmed is not None and f.seq < confirmed.seq
        checks.append({**ref(f), "difference": diff, "rounded": rounded, "rounding": f.rounding, "agrees": agrees, "settled_by_broker": settled and not agrees})

    disagree = [c for c in checks if not c["agrees"] and not c["settled_by_broker"]]
    if not locations:
        state = "missing"
    elif not complete:
        state = "incomplete"
    elif uncounted or listed.elsewhere:
        state = "uncounted_rows"
    elif row_conflict or any(rivals.values()) or disagree or (confirmed and confirmed.value != total):
        state = "conflict"
    elif confirmed:
        state = "confirmed"
    elif not checks:
        state = "unchecked"
    else:
        state = "agrees"
    in_play = [total] + [c["value"] for c in disagree]
    if confirmed and confirmed.value != total:
        in_play.append(confirmed.value)
    more = sum(n.payload.get("amount", 0) for n in uncounted) + sum(_amount(r) for _, r in listed.elsewhere)
    more += sum(max(0, other.value - locations[no][f].value) for no, by_field in rivals.items() for f, other in by_field.items())
    if more:
        in_play.append(total + more)
    highest = max(in_play) if locations or checks else None
    return {"rows": rows, "sum": total if locations else None, "state": state, "settled": state in ("agrees", "confirmed"),
            "stated": checks, "confirmed": ref(confirmed) if confirmed else None, "highest": highest}


def _amount(row: dict[str, Fact]) -> float:
    """What a location is worth according to one document: its values, or the total given for it."""
    parts = [row[f].value for f in VALUE_FIELDS if _known(row.get(f))]
    return sum(parts) if parts else row["location_total"].value if _known(row.get("location_total")) else 0


# ------------------------------------------------------------------ review


def review(docs: list[Doc], facts: list[Fact], findings: list[Finding], notes: list[Note], guide: Guide, today: date) -> Review:
    rules = guide.rules
    cleared = {n.key: n for n in notes if n.kind == "cleared"}
    single: dict[str, list[Fact]] = defaultdict(list)
    for f in facts:
        if f.item_kind is None:
            single[f.field].append(f)
    listed, claims = locations_of(facts, docs), _claims(facts)
    locations = listed.rows
    listed.elsewhere = [(name, r) for name, r in listed.elsewhere if _elsewhere_key(name, r) not in cleared]
    uncounted = [n for n in notes if n.kind == "uncounted_row"]
    tiv = reconcile(listed, single["stated_total"], uncounted)
    items: list[OpenItem] = []
    notices: list[dict] = []

    # Documents nobody has read
    for d in docs:
        if not d.readable:
            fix = {"locked": "an unlocked copy", "no_text": "a digital copy instead of a scan"}.get(d.problem or "", "a new copy")
            items.append(OpenItem(f"unreadable.{d.label}", "unreadable", f"{d.filename} could not be read", d.problem_detail or "",
                                  ask=f"Please send {fix} of {d.filename}.", clearable=True,
                                  evidence=[{"document_id": d.id, "document": d.filename, "place": None}]))
    for n in notes:
        if n.kind == "read_failed":
            items.append(OpenItem(n.key, "unreadable", f"{n.payload['document']} was not fully read", n.payload["reason"], clearable=True,
                                  evidence=[{"document_id": n.document_id, "document": n.payload["document"], "place": None}]))
        elif n.kind == "suspicious_text":
            items.append(OpenItem(n.key, "suspicious", f"{n.payload['document']} contains instructions aimed at software",
                                  "The agents are built to ignore text like this. Read it yourself before relying on the document.",
                                  clearable=True, evidence=[{"document_id": n.document_id, **n.payload}]))
        elif n.kind == "column_doubt":
            items.append(OpenItem(n.key, "unsure", "Check which column is which", n.payload["detail"], clearable=True,
                                  evidence=[{"document_id": n.document_id, **n.payload}]))
        elif n.kind == "version_doubt":
            items.append(OpenItem(n.key, "unsure", "Check which list of locations is current", n.payload["text"], clearable=True, evidence=[{"document_id": n.document_id, **n.payload}]))
        elif n.kind == "sheet_doubt":
            items.append(OpenItem(n.key, "unsure", "Part of the schedule was not used", f"{n.payload['text']} Check that it holds no location or value that should count.", clearable=True, evidence=[{"document_id": n.document_id, **n.payload}]))
        elif n.kind == "claims_unmapped":
            items.append(OpenItem(n.key, "unsure", f"The list of claims in {n.payload['document']} was not read", "Read it yourself. If clause 7.2 or 7.3 applies, raise it.",
                                  clearable=True, evidence=[{"document_id": n.document_id, **n.payload}]))
        elif n.kind == "not_agent_read":
            items.append(OpenItem(n.key, "unsure", "No agent has read the wording of this file", n.payload["detail"], clearable=True))
        elif n.kind == "guide_unfinished":
            items.append(OpenItem(n.key, "unsure", "The new documents were not checked against the guide", f"{n.payload['detail']} Read the file again, or read the new documents yourself.", clearable=True))
        elif n.kind == "set_aside":
            notices.append({"key": n.key, "text": f"{n.actor} set aside {n.payload['document']}, so nothing in it counts. {n.payload['reason']}", "document_id": n.document_id, "document": n.payload["document"]})
        elif n.kind in ("unused_sheet", "hidden_cells", "scaled"):
            notices.append({"key": n.key, "text": n.payload["text"], "document_id": n.document_id, "document": n.payload["document"]})

    items += _missing_and_conflicting(single, locations)
    items += _tiv_items(tiv, uncounted)
    items += _between_documents(listed, docs)
    items += _claims_items(single, claims, rules, today)
    guide_rows, outcome, guide_items = _guide(findings, locations, claims, guide, today)
    items += guide_items

    items = [i for i in items if not (i.clearable and i.key in cleared)]
    _allow_for_unread(items)
    for c in tiv["stated"]:
        if c["rounded"] and c["agrees"]:
            notices.append({"key": f"rounded.{c['fact_id']}", "document_id": c["document_id"], "document": c["document"],
                            "text": f"{c['document']} gives a rounded total ({c['quote']}). It agrees to the precision given."})
    for n in cleared.values():
        notices.append({"key": f"cleared.{n.key}", "text": f"{n.actor} closed an item: {n.payload['title']}. {n.payload['reason']}", "document_id": None, "document": None})

    level = level_for(tiv["highest"], rules["authority"])
    authority = {"level": level, "amount": tiv["highest"], "provisional": not tiv["settled"]}
    return Review(
        as_of=today.isoformat(), locations=[{"no": k, "name": r["name"], **{f: ref(v) for f, v in locations[k].items()}} for k, r in zip(locations, tiv["rows"])],
        claims=[{"no": k, **{f: ref(v) for f, v in c.items()}} for k, c in claims.items()],
        claims_reports=[{f.removeprefix("claims_"): ref(v) for f, v in r.items()} for r in _claims_reports(single).values()],
        tiv=tiv, essentials=_essentials(single, locations, tiv, items, rules), items=items, notices=notices,
        guide=guide_rows, outcome=outcome, authority=authority, suggestion=_suggest(items, guide_rows, outcome, authority),
    )


def _allow_for_unread(items: list[OpenItem]) -> None:
    """Nothing is "missing" from a document nobody has read. Do not say so, and do not trouble the broker with it."""
    unread = [i.title.removesuffix(" was not fully read") for i in items if i.key.startswith("unread.")]
    closed_books = any(i.key.startswith("unreadable.") for i in items)
    for i in items:
        if i.kind != "missing" or i.evidence:
            continue
        if unread:
            i.ask, i.detail = None, f"Not found so far. Not fully read: {join([_doc(name) for name in unread])}."
        elif closed_books:
            i.detail = i.detail.replace("any document on this file", "any document that could be read")


def _names(tiv_rows_or_locations: dict[str, dict[str, Fact]], nos: list[str]) -> str:
    return join([_location_name(n, tiv_rows_or_locations[n]) for n in nos])


_ASK_MANY = {"state": "Which state is each of these in: {where}?", "sprinklered": "Which of these are protected by automatic sprinklers throughout: {where}?"}
_NOUN = {"building_value": "building value", "contents_value": "contents value", "business_income_value": "business income value", "state": "state", "year_built": "year built",
         "construction": "construction type", "sprinklered": "sprinkler protection"}
_ASK = {
    "insured_name": "What is the full legal name of the insured?",
    "business_description": "Please describe what the business does.",
    "coverage_requested": "Which lines of cover do you need: property, general liability or both?",
    "policy_start": "What policy start date do you need?",
    "annual_revenue": "What is the annual revenue? We need it for general liability.",
    "address": "What is the street address of {where}?", "state": "Which state is {where} in?",
    "building_value": "What is the building value for {where}?",
    "contents_value": "What is the contents value for {where}? If there are none, please say zero.",
    "business_income_value": "What is the business income value for {where}? If none is needed, please say zero.",
    "year_built": "What year was each building built? We are missing {where}.",
    "construction": "What is the construction type for {where}?",
    "sprinklered": "Is {where} protected by automatic sprinklers throughout?",
}


def _missing_and_conflicting(single: dict[str, list[Fact]], locations: dict[str, dict[str, Fact]]) -> list[OpenItem]:
    items = []
    needs_revenue = any("general_liability" in (f.value or []) for f in single["coverage_requested"])
    for name, spec in FIELDS.items():
        if spec.item is not None or name.startswith("claims_"):
            continue
        have = [f for f in single[name] if f.value is not None]
        if (spec.essential or (name == "annual_revenue" and needs_revenue)) and name != "stated_total":
            if not have:
                items.append(OpenItem(f"missing.{name}", "missing", f"{spec.label} is missing", "It is not in any document on this file.", ask=_ASK[name]))
            elif all(f.basis == "inferred" for f in have):
                items.append(OpenItem(f"missing.{name}", "missing", f"{spec.label} is not stated", f"The agent inferred '{have[0].display}', but no document says so.",
                                      ask=_ASK[name], evidence=[ref(have[0])]))
        if name != "stated_total":
            items += _conflict(name, spec.label, have)
    if not locations:
        items.append(OpenItem("missing.locations", "missing", "No locations or values", "No readable schedule of locations is on this file.",
                              ask="Please send a schedule of locations with building, contents and business income values for each."))
        return items
    for name, spec in FIELDS.items():
        if spec.item != "location" or not spec.essential:
            continue
        gaps = [no for no, facts in locations.items() if not _known(facts.get(name))]
        if not gaps:
            continue
        where = _names(locations, gaps)
        seen = [locations[no][name] for no in gaps if name in locations[no]]
        says = join(sorted({f"'{f.quote}'" for f in seen if f.quote}))
        detail = where + (f". The cell says {says}." if says else (". The cell is blank." if seen else "."))
        ask = _ASK_MANY.get(name, _ASK[name]) if len(gaps) > 1 else _ASK[name]
        items.append(OpenItem(f"missing.{name}", "missing", f"{spec.label} {'are' if name in ('contents_value', 'sprinklered') else 'is'} missing for {'every location' if len(gaps) == len(locations) and len(gaps) > 1 else _count(len(gaps), 'location')}",
                              detail, ask=ask.format(where=where), evidence=[ref(f) for f in seen]))
    return items


def _doc(name: str | None) -> str:
    """A document's name inside a sentence."""
    return {"Covering email": "the covering email", "Broker's reply": "the broker's reply"}.get(name or "", name or "a document")


def _count(n: int, noun: str) -> str:
    return f"{n} {noun}{'' if n == 1 else 's'}"


def _conflict(name: str, label: str, have: list[Fact]) -> list[OpenItem]:
    confirmed = [f for f in have if f.basis == "broker_confirmed"]
    since = max((f.seq for f in confirmed), default=-1)
    live = [f for f in have if f.basis not in ("inferred",) and f.seq >= since]
    if name == "business_description" or len(live) < 2:
        return []
    distinct: list[Fact] = []
    for f in live:
        same = same_name if name == "insured_name" else (lambda a, b: a == b)
        if not any(same(f.value, d.value) for d in distinct):
            distinct.append(f)
    if len(distinct) < 2:
        return []
    said = join([f"{_doc(f.document)} says {f.display}" for f in distinct])
    said = said[0].upper() + said[1:]
    replied = _replied([f.display for f in live if f.document == REPLY])
    return [OpenItem(f"conflict.{name}", "conflict", f"{label} differs between documents", f"{said}.{replied}",
                     ask=None if replied else f"{said}. Which is correct?", evidence=[ref(f) for f in distinct])]


REPLY = "Broker's reply"


def _replied(values: list[str]) -> str:
    """Once the broker has answered, a person records the answer. Asking the same thing again would waste everyone's time."""
    return f" The broker has replied and mentions {join(list(dict.fromkeys(values)))}. Read the reply, then record the answer." if values else ""


def _tiv_items(tiv: dict, uncounted: list[Note]) -> list[OpenItem]:
    items = []
    if uncounted:
        n = uncounted[0]
        amounts = join([f"{u.payload['text']} ({money(u.payload['amount']) if u.payload.get('amount') else 'no values given'})" for u in uncounted])
        items.append(OpenItem("tiv.uncounted_rows", "conflict", f"The schedule has {'values that are' if any(u.payload.get('amount') for u in uncounted) else 'a location that is'} not in the total",
                              f"{n.payload['document']}: {amounts}. The rest adds up to {money(tiv['sum'])}.",
                              ask=f"{n.payload['document']} lists {amounts} outside the total. Should it be insured, and what is the correct total insured value?",
                              evidence=[{"document_id": u.document_id, **u.payload} for u in uncounted]))
    for r in tiv["rows"]:
        if r["differs"]:
            items.append(OpenItem(f"tiv.row.{r['no']}", "conflict", f"{r['name']} does not add up",
                                  f"Its values add up to {money(r['sum'])}. The schedule says {r['stated_total']['display']}.",
                                  ask=f"For {r['name']}, the values add up to {money(r['sum'])} but the schedule says {r['stated_total']['display']}. Which is correct?",
                                  evidence=[r["stated_total"]]))
    if tiv["sum"] is None:
        return items
    bad = [c for c in tiv["stated"] if not c["agrees"] and not c["settled_by_broker"]]
    partial = tiv["state"] in ("incomplete", "uncounted_rows")
    if partial:                                 # a total can only be compared with part of the values if it is already too low
        bad = [c for c in bad if c["difference"] < -c.get("rounding", 1) / 2]
    if bad and (partial or tiv["state"] == "conflict"):
        by_value: dict[str, list[str]] = defaultdict(list)
        for c in bad:
            by_value[c["display"]].append(_doc(c["document"]))
        said = join([f"{join(docs)} {'say' if len(docs) > 1 else 'says'} {value}" for value, docs in by_value.items()])
        why = " ".join(dict.fromkeys(c["reason"] for c in bad if c["reason"]))
        replied = _replied([c["display"] for c in tiv["stated"] if c["document"] == REPLY])
        items.append(OpenItem("tiv.conflict", "conflict", "Insured values do not agree",
                              f"The locations add up to {money(tiv['sum'])}{' with some values still to come' if partial else ''}, but {said}. The gap is {money(abs(bad[0]['difference']))}. {why}".strip() + replied,
                              ask=None if replied else f"The locations on the schedule {'already ' if partial else ''}add up to {money(tiv['sum'])}, but {said}. {why + ' ' if why else ''}Which total insured value is correct?",
                              evidence=bad))
    elif tiv["confirmed"] and tiv["confirmed"]["value"] != tiv["sum"]:
        items.append(OpenItem("tiv.conflict", "conflict", "The broker's answer does not match the locations",
                              f"The broker confirmed {tiv['confirmed']['display']}. The locations add up to {money(tiv['sum'])}.",
                              ask=f"You confirmed {tiv['confirmed']['display']}, but the locations add up to {money(tiv['sum'])}. Which location values should change?",
                              evidence=[tiv["confirmed"]]))
    if not tiv["stated"] and not tiv["confirmed"]:
        items.append(OpenItem("missing.stated_total", "missing", "No stated total to check against",
                              f"The locations add up to {money(tiv['sum'])}, but no document states a total.",
                              ask=f"The locations add up to {money(tiv['sum'])}. Is that the correct total insured value?"))
    return items


def _elsewhere_key(name: str, row: dict[str, Fact]) -> str:
    return f"tiv.elsewhere.{next(iter(row.values())).document}.{name}"


def _between_documents(listed: Locations, docs: list[Doc]) -> list[OpenItem]:
    """Two documents that disagree about a location. Neither is picked."""
    items = []
    reply = max((d.seq for d in docs if d.from_reply), default=-1)
    for name in COMPARED:
        about: dict[str, list[Fact]] = {}
        for no, used, other in listed.rivals:
            if other.field == name:
                about.setdefault(no, [used]).append(other)
        if not about:
            continue
        said = " ".join(f"{_location_name(no, listed.rows[no])}: {join([f'{_doc(f.document)} says {f.display}' for f in given])}." for no, given in about.items())
        answered = all(f.seq < reply for given in about.values() for f in given)
        verb = "differ" if name in ("contents_value", "sprinklered") else "differs"
        items.append(OpenItem(f"conflict.{name}", "conflict", f"{FIELDS[name].label} {verb} between documents", said + (" The broker has replied. Read the reply, then enter what it says." if answered else ""),
                              ask=None if answered else f"We have different answers for the {_NOUN[name]}. {said} Which is correct?", evidence=[ref(f) for given in about.values() for f in given]))
    for name, row in listed.elsewhere:
        first, amount = next(iter(row.values())), _amount(row)
        also = f"{_doc(first.document)} also lists {name}{f' at {money(amount)}' if amount else ''}"
        items.append(OpenItem(_elsewhere_key(name, row), "conflict", "A location is missing from the schedule", f"{also[0].upper()}{also[1:]}. It is not in the sum.",
                              ask=f"{also[0].upper()}{also[1:]}, which is not on the schedule. Should it be insured, and at what values?", clearable=True, evidence=[ref(first)]))
    return items


def _claims_items(single: dict[str, list[Fact]], claims: Rows, rules: dict, today: date) -> list[OpenItem]:
    years, max_age = rules["claims_history_years"], rules["claims_history_max_age_days"]
    ask = f"Please send a claims history covering {years} years, issued by the insurer within the last {max_age} days."
    reports = _claims_reports(single)
    if not reports:
        return [OpenItem("missing.claims_history", "missing", "Claims history is missing", "No claims history report is on this file.", ask=ask)]

    # The guide's claims rules look at each claim, so one that is not listed would be missed
    listed_in = [next(iter(c.values())).document_id for c in claims.values()]
    counts = [f for f in single["claims_count"] if f.value is not None]
    listed = lambda f: listed_in.count(f.document_id) if len(reports) > 1 and f.document_id in reports else len(claims)
    items = _conflict("claims_count", FIELDS["claims_count"].label, counts) if len(reports) == 1 else []
    off = [f for f in counts if f.value != listed(f)]
    if off and not items:
        n = listed(off[0])
        items.append(OpenItem("unsure.claims_listed", "unsure", "The claims on file do not match the number stated",
                              f"{_doc(off[0].document)[0].upper()}{_doc(off[0].document)[1:]} gives {_count(int(off[0].value), 'claim')}. {n or 'None'} {'is' if n == 1 else 'are'} listed here. "
                              "Read the claims report. If clause 7.2 or 7.3 applies, raise it.", clearable=True, evidence=[ref(off[0])]))

    issued = [r["claims_issued"] for r in reports.values() if "claims_issued" in r]
    if len(issued) < len(reports):
        items.append(OpenItem("missing.claims_issued", "missing", "Claims history has no issue date", "The report does not say when it was issued.", ask=ask))
    age = lambda f: (today - date.fromisoformat(f.value)).days
    old, future = [f for f in issued if age(f) > max_age], [f for f in issued if age(f) < 0]
    if old:
        items.append(OpenItem("stale.claims_history", "stale", "Claims history is too old",
                              f"{join([f'Issued {f.display}, {age(f)} days ago' for f in old])}. The limit is {max_age}.", ask=ask, evidence=[ref(f) for f in old]))
    elif future:
        items.append(OpenItem("conflict.claims_issued", "conflict", "Claims history is dated in the future", f"Issued {future[0].display}.", ask=ask, evidence=[ref(future[0])]))

    periods = [(r["claims_from"], r["claims_to"]) for r in reports.values() if "claims_from" in r and "claims_to" in r]
    if len(periods) < len(reports):
        items.append(OpenItem("missing.claims_period", "missing", "Claims history does not say what period it covers", "Five years are needed.", ask=ask))
    else:
        first, last = _latest_stretch([(date.fromisoformat(a.value), date.fromisoformat(b.value)) for a, b in periods])
        if _years_after(first, years) > last:
            items.append(OpenItem("short.claims_history", "stale", f"Claims history covers less than {years} years",
                                  f"It covers {show_date(first)} to {show_date(last)}" + (" without a gap." if len(periods) > 1 else "."), ask=ask, evidence=[ref(f) for p in periods for f in p]))
    return items


def _claims_reports(single: dict[str, list[Fact]]) -> dict[str | None, dict[str, Fact]]:
    """Each claims report with its dates. Five years are often split between insurers, so each one counts for its own
    period. A report is dropped when a fresher one covers everything it covers."""
    reports: dict[str | None, dict[str, Fact]] = defaultdict(dict)
    for f in sorted((f for name in ("claims_issued", "claims_from", "claims_to") for f in single[name] if f.value is not None), key=lambda f: (f.basis in BY_PEOPLE, f.seq)):
        reports[f.document_id][f.field] = f

    def outdated(doc: str | None, r: dict[str, Fact]) -> bool:
        return len(r) == 3 and any(d != doc and len(o) == 3 and o["claims_issued"].value > r["claims_issued"].value and o["claims_from"].value <= r["claims_from"].value
                                   and o["claims_to"].value >= r["claims_to"].value for d, o in reports.items())
    return {doc: r for doc, r in reports.items() if not outdated(doc, r)}


def _latest_stretch(periods: list[tuple[date, date]]) -> tuple[date, date]:
    """The longest run without a gap that ends with the latest period."""
    periods = sorted(periods, key=lambda p: p[1], reverse=True)
    first, last = periods[0]
    for start, end in periods[1:]:
        if end + timedelta(days=1) >= first:
            first = min(first, start)
    return first, last


def _years_after(d: date, n: int) -> date:
    try:
        return d.replace(year=d.year + n)
    except ValueError:                      # February 29
        return d.replace(year=d.year + n, day=28)


# ------------------------------------------------------------------- guide


def _guide(findings: list[Finding], locations: dict, claims: dict, guide: Guide, today: date) -> tuple[list[dict], str | None, list[OpenItem]]:
    rules, rows, items = guide.rules, [], []

    def add(clause_id: str, result: str, reason: str, evidence: list, source: str, actor: str | None = None):
        c = guide.clauses[clause_id]
        rows.append({"clause_id": c.id, "title": c.title, "outcome": c.outcome, "text": c.text, "page": c.page, "result": result,
                     "reason": reason, "evidence": evidence, "source": source, "actor": actor})

    # Rules that are a number or a list
    by_state: dict[str, list[tuple[str, Fact]]] = defaultdict(list)
    for no, f in locations.items():
        if _known(f.get("state")):
            code = f["state"].value
            clause = "3.1" if code in rules["states"]["accepted"] else "3.2" if code in rules["states"]["refer"] else "3.3"
            by_state[clause].append((_location_name(no, f), f["state"]))
    for clause, places in sorted(by_state.items()):
        add(clause, "applies", f"{join([f'{n} ({f.value})' for n, f in places])}.", [ref(f) for _, f in places], "rule")
    for no, f in locations.items():
        name, value = _location_name(no, f), f.get("building_value")
        if _known(f.get("construction")) and f["construction"].value == "frame" and _known(value) and value.value > rules["frame_building_limit"]:
            add("5.2", "applies", f"{name} is frame, building value {value.display}.", [ref(f["construction"]), ref(value)], "rule")
        if _known(f.get("sprinklered")) and f["sprinklered"].value is False and _known(value) and value.value > rules["unsprinklered_building_limit"]:
            add("5.4", "applies", f"{name} is not fully sprinklered, building value {value.display}.", [ref(f["sprinklered"]), ref(value)], "rule")
        if _known(f.get("year_built")) and f["year_built"].value < rules["oldest_year_built"]:
            add("5.5", "applies", f"{name} was built in {f['year_built'].value}.", [ref(f["year_built"])], "rule")
    since = _years_after(today, -rules["claims_history_years"])
    recent = [c for c in claims.values() if not _known(c.get("claim_date")) or date.fromisoformat(c["claim_date"].value) >= since]
    if len(recent) >= rules["claims_count_to_refer"]:
        add("7.2", "applies", f"{len(recent)} claims in the last {rules['claims_history_years']} years.", [ref(c["claim_date"]) for c in recent if "claim_date" in c], "rule")
    large = [c["claim_amount"] for c in claims.values() if _known(c.get("claim_amount")) and c["claim_amount"].value > rules["large_claim_above"]]
    if large:
        add("7.3", "applies", f"{join([f.display for f in large])} on a single claim.", [ref(f) for f in large], "rule")

    # Rules that need judgement, answered by an agent or a person
    placed = False
    for f in findings:
        c = guide.clauses.get(f.clause_id)
        if c is None:
            continue
        placed |= c.section == rules["industry_section"] and f.result == "applies"
        add(f.clause_id, f.result, f.reason, f.evidence, f.source, f.actor)
        if f.result == "cannot_tell":
            items.append(OpenItem(f"unsure.guide.{c.id}", "unsure", f"Clause {c.id} needs a person: {c.title.lower()}", f.reason, evidence=f.evidence))
    hotel = rules["hotel"]
    if any(r["clause_id"] == hotel["accepted_clause"] and r["result"] == "applies" for r in rows):
        for no, f in locations.items():
            tall = _known(f.get("stories")) and f["stories"].value > hotel["max_stories"]
            dry = _known(f.get("sprinklered")) and f["sprinklered"].value is False
            if tall or dry:
                why = f"has {f['stories'].value} stories" if tall else "is not fully sprinklered"
                add(hotel["refer_clause"], "applies", f"{_location_name(no, f)} {why}.", [ref(f["stories"] if tall else f["sprinklered"])], "rule")

    answered = {f.clause_id for f in findings}
    unanswered = [cid for cid in rules["judgement_clauses"] if cid not in answered]
    if unanswered:
        items.append(OpenItem("unsure.guide.unchecked", "unsure", f"{_count(len(unanswered), 'guide clause')} not checked",
                              f"No one has answered clauses {join(unanswered)}."))
    if not placed:
        items.append(OpenItem("unsure.guide.industry", "unsure", "The business has not been placed in the guide",
                              "No industry clause in section 4 has been matched with evidence."))
    applied = [r["outcome"] for r in rows if r["result"] == "applies"]
    outcome = max(applied, key=OUTCOME_RANK.get, default=None)
    rows.sort(key=lambda r: (-(OUTCOME_RANK[r["outcome"]] if r["result"] == "applies" else 0), r["result"] == "not_mentioned",
                             [int(x) for x in r["clause_id"].split(".")]))
    return rows, outcome, items


# --------------------------------------------------------------- essentials


def _essentials(single: dict, locations: dict, tiv: dict, items: list[OpenItem], rules: dict) -> list[dict]:
    """The proposed essentials list (guide clause 8.1, an assumption) with where each one stands."""
    state = {i.key: i.kind for i in items}

    def status(*keys: str, have: bool) -> str:
        hit = next((state[k] for k in keys if k in state), None)
        return hit or ("ok" if have else "missing")

    rows = []
    for name in ("insured_name", "business_description", "coverage_requested", "policy_start"):
        rows.append({"label": FIELDS[name].label, "status": status(f"conflict.{name}", f"missing.{name}", have=bool(single[name]))})
    n = len(locations)
    for name in ("address", "state", *VALUE_FIELDS, "year_built", "construction", "sprinklered"):
        ok = sum(_known(f.get(name)) for f in locations.values())
        rows.append({"label": FIELDS[name].label, "status": status(f"conflict.{name}", have=bool(n) and ok == n), "count": f"{ok} of {n}" if n else None})
    rows.append({"label": "Stated total to check against", "status": status("tiv.conflict", "tiv.uncounted_rows", "missing.stated_total", have=bool(tiv["stated"] or tiv["confirmed"]))})
    rows.append({"label": f"Claims history, {rules['claims_history_years']} years",
                 "status": status("missing.claims_history", "short.claims_history", "missing.claims_period", have=bool(single["claims_from"]))})
    rows.append({"label": f"Claims history issued within {rules['claims_history_max_age_days']} days",
                 "status": status("missing.claims_history", "stale.claims_history", "missing.claims_issued", "conflict.claims_issued", have=bool(single["claims_issued"]))})
    if any("general_liability" in (f.value or []) for f in single["coverage_requested"]):
        rows.append({"label": "Annual revenue (for general liability)", "status": status("conflict.annual_revenue", "missing.annual_revenue", have=bool(single["annual_revenue"]))})
    return rows


# --------------------------------------------------------------- suggestion

SUGGESTIONS = {"consider_quoting": "Consider quoting", "refer": "Refer", "ask_broker": "Ask the broker first",
               "consider_declining": "Consider declining", "check_first": "Needs a person's check first"}


def _suggest(items: list[OpenItem], guide_rows: list[dict], outcome: str | None, authority: dict) -> dict:
    """The most permissive next step the facts allow. An agent may be more cautious than this, never less."""
    applied = [r for r in guide_rows if r["result"] == "applies" and r["outcome"] == outcome]
    clauses = f"clause{'s' if len(applied) != 1 else ''} " + join([f"{r['clause_id']} ({r['title'].lower()})" for r in applied])
    asks = [i for i in items if i.ask]
    if outcome == "Not accepted":
        step, why = "consider_declining", f"Outside the guide: {clauses}. Missing items are not being chased (clause 8.3)."
    elif any(i.key.startswith("unread.") for i in items):
        step, why = "check_first", "The first read did not finish. Read the file again, or read the documents yourself."
    elif asks:
        step, why = "ask_broker", f"{_count(len(asks), 'question')} for the broker before anyone can decide."
    elif any(i.kind == "conflict" for i in items):
        step, why = "check_first", "The broker has replied. Read the reply and record the answer first."
    elif items:
        step, why = "check_first", f"{_count(len(items), 'item')} needs a person to look at it." if len(items) == 1 else f"{len(items)} items need a person to look at them."
    elif outcome == "Refer":
        step, why = "refer", f"Guide exception: {clauses}. Exceptions are always referred (clause 1.3)."
    elif authority["level"] not in (None, "underwriter"):
        step, why = "refer", f"Fits the guide. {money(authority['amount'])} is above an underwriter's authority."
    else:
        step, why = "consider_quoting", "Fits the guide, complete, and within an underwriter's authority."
    return {"step": step, "label": SUGGESTIONS[step], "why": why}


def days_until_stale(issued: str, today: date, max_age: int) -> int:
    return (date.fromisoformat(issued) + timedelta(days=max_age) - today).days
