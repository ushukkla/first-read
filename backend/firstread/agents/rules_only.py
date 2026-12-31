"""Reading without a model.

This is the fallback when no model is available, and the control group in the evaluation. It matches known
labels and column headings, nothing more. It cannot read a sentence, so it never clears the wording of a file:
every file it handles carries an open item that only a person can close. Less AI means more human work here,
never less checking.
"""
from __future__ import annotations

import re

from ..domain.checks import Review
from ..domain.fields import CannotRead, money
from ..ingestion.documents import grid_rows, page_lines
from ..ingestion.evidence import NotInDocument, locate_quote
from .guide_checker import GuideCheck
from .loop import Rejected
from .reader import HEADERS, TOTAL_WORDS, ColumnMap, FactInput, FinishDocument, MapTable, Reading, RecordFacts

LABELS = [
    ("insured_name", r"(?:legal name of insured|named insured|insured|applicant)"),
    ("business_description", r"(?:business description|what they do|nature of business|description of operations|operations)"),
    ("coverage_requested", r"(?:lines of cover|lines requested|coverage parts|coverages|coverage)"),
    ("policy_start", r"(?:proposed policy start|requested effective date|effective date|start date|inception)"),
    ("annual_revenue", r"(?:gross annual revenue|annual gross revenue|annual revenue|annual sales|gross receipts)"),
    ("stated_total", r"(?:total insured values?(?: \(all locations\))?|tiv)"),
    ("claims_issued", r"(?:report issued)"),
]
COLUMNS = {
    "location_no": r"^(?:loc|#|no\.?|site|store|hotel|premises|location|bldg #)$", "address": r"address|street|^site$", "city": r"^(?:city|town)$",
    "state": r"^(?:state|st)$", "occupancy": r"^(?:use|occupancy)$", "year_built": r"built|opened|\byoc\b", "construction": r"const",
    "sprinklered": r"sprinkler|\bas throughout", "stories": r"stories", "floor_area": r"sq ?ft",
    "claim_date": r"date of loss", "claim_cause": r"description", "claim_amount": r"^total$", "claim_status": r"^status$",
}


def read_by_rules(reading: Reading) -> None:
    for grid in reading.content["grids"]:
        _map_by_headings(reading, grid)
    for page in reading.content["pages"]:
        _read_labels(reading, page)
    kinds = {f["item_kind"] for f in reading.facts}
    names = {f["field"] for f in reading.facts}
    kind = ("covering_note" if reading.is_email else "schedule_of_values" if "location" in kinds else "claims_history" if "claims_issued" in names
            else "application" if "insured_name" in names else "other")
    for _ in range(12):                       # each refusal names one thing, so try again until it is satisfied
        try:
            reading.finish(FinishDocument(document_type=kind, rows_left_out=[]))
            return
        except Rejected:
            continue


def _map_by_headings(reading: Reading, grid: dict) -> None:
    rows = grid_rows(grid)
    for r, cells in rows.items():
        titles = {c: cell["t"] for c, cell in cells.items() if isinstance(cell["v"], str)}
        if len(titles) < 3:
            continue
        columns: dict[str, str] = {}
        is_claims = any(re.search(r"date of loss", t, re.I) for t in titles.values())
        patterns = [(f, p) for f, p in COLUMNS.items() if f.startswith("claim_") == is_claims]
        if not is_claims:
            patterns = [(f, p.pattern) for f, p in HEADERS.items()] + patterns
        for field, pattern in patterns:
            col = next((c for c, t in titles.items() if c not in columns.values() and re.search(pattern, t.strip(), re.I)), None)
            if col:
                columns[field] = col
        if not (is_claims or "building_value" in columns):
            continue
        body = []
        for r2 in (x for x in rows if x > r):
            label = next((c["t"] for c in rows[r2].values() if c["t"]), "")
            if TOTAL_WORDS.search(label) or len(rows[r2]) < 3:
                break
            body.append(r2)
        if not body:
            return
        args = MapTable(table=grid["id"], holds="claims" if is_claims else "locations", first_row=body[0], last_row=body[-1],
                        columns=[ColumnMap(field=f, column=c) for f, c in columns.items()])
        for _ in range(2):
            try:
                reading.map_table(args)
                break
            except Rejected:
                continue
        if grid["id"] not in reading.mapped:         # an older copy of a list that was already read, for example
            return
        total_row = next((x for x in rows if x > body[-1] and TOTAL_WORDS.search(next((c["t"] for c in rows[x].values() if c["t"]), ""))), None)
        if total_row and not is_claims:
            last = [c for c in rows[total_row] if isinstance(rows[total_row][c]["v"], (int, float)) or re.search(r"\d", rows[total_row][c]["t"])]
            if last:
                _try(reading, "stated_total", f"{grid['id']}!{last[-1]}{total_row}", rows[total_row][last[-1]]["t"], rows[total_row][last[-1]]["t"])
        for r0 in range(1, r):
            first = next((c["t"] for c in rows.get(r0, {}).values() if c["t"]), "")
            if re.search(r"\b(?:inc|llc|company|co)\b", first, re.I) and len(first) < 60:
                ref = next(iter(rows[r0]))
                if re.fullmatch(r"[\w .,&'-]+\b(?:inc|llc|company|co)\b\.?", first, re.I):
                    _try(reading, "insured_name", f"{grid['id']}!{ref}{r0}", first, first)
                break
        return


def _read_labels(reading: Reading, page: dict) -> None:
    lines, place = page_lines(page), f"p{page['no']}"
    done: set[str] = set()
    for i, line in enumerate(lines):
        for field, label in LABELS:
            if field in done:
                continue
            m = re.match(rf"^{label}\b:?\s*(.*)$", line, re.I)
            if not m or reading.is_email:
                continue
            following = lines[i + 1].strip() if i + 1 < len(lines) else ""
            if any(re.match(rf"^{other}\b", following, re.I) for _, other in LABELS):
                following = ""                       # the line was a section title, not a label
            value = m[1].strip() or following
            if value and value.lower() != "details" and _try(reading, field, place, value, value):
                done.add(field)
                break
        if m := re.match(r"^Period covered\s+(\S+) to (\S+)$", line):
            _try(reading, "claims_from", place, m[1], m[1])
            _try(reading, "claims_to", place, m[2], m[2])
        if m := re.search(r"Number of claims: (\d+)|(No claims) reported", line):
            _try(reading, "claims_count", place, m[0], m[1] or m[2])
        if reading.is_email and (m := re.search(r"(?:TIV|total insured value|insured value)[^$]{0,30}(\$[\d.,]*\d(?:\s?(?:million|M)\b)?)", line, re.I)):
            _try(reading, "stated_total", place, m[0], m[1])


def _try(reading: Reading, field: str, place: str, quote: str, value: str) -> bool:
    try:
        reading.record_facts(RecordFacts(facts=[FactInput(field=field, place=place, quote=quote, value_text=value, basis="stated", note=None)]))
        return True
    except (Rejected, NotInDocument, CannotRead):
        return False


def check_guide_by_rules(check: GuideCheck, description: dict | None) -> None:
    """Word list only. A hit means a person must look. The industry is a keyword guess, marked as such."""
    for clause_id in check.guide.rules["judgement_clauses"]:
        hits = check.word_hits(clause_id)
        evidence = []
        for label, sentence in hits[:2]:
            d = check.docs[label]
            for page in d["content"]["pages"]:
                try:
                    w = locate_quote(d["content"], page["no"], sentence)
                    evidence.append({"document_id": d["id"], "document": d["filename"], "place": w.place, "quote": w.text, "boxes": w.boxes,
                                     "span": list(w.span) if w.span else None})
                    break
                except NotInDocument:
                    continue
        check.answers[clause_id] = {"clause_id": clause_id, "evidence": evidence, "result": "cannot_tell" if hits else "not_mentioned",
                                    "reason": "A listed word appears here. No agent has read the sentence." if hits else "No listed word found. No agent has read the wording."}
    if description:
        found = [c for c in check.guide.search(description["value"], 10) if c.section == check.guide.rules["industry_section"]]
        if found:
            check.answers[found[0].id] = {"clause_id": found[0].id, "result": "applies", "reason": "Closest match by keywords. No agent has read the description.",
                                          "evidence": [{k: description.get(k) for k in ("document_id", "document", "place", "quote", "boxes", "span")}]}


def packet_by_rules(review: Review, contact: str, insured: str | None) -> dict:
    """Plain template text. Also used when the packet writer fails, so a file is never left without a summary."""
    n, t = len(review.locations), review.tiv
    states = sorted({e["state"]["value"] for e in review.locations if "state" in e and e["state"]["value"]})
    head = f"{insured or 'Insured not yet known'}: " + (f"{n} location{'s' if n != 1 else ''}" + (f" in {', '.join(states)}" if states else "") + (f", {money(t['sum'])} in total." if t["settled"] else ". The insured value is not settled.") if n else "no readable schedule of locations.")
    points = [{"text": f"Insured value: {t['state'].replace('_', ' ')}.", "sources": []}]
    points += [{"text": f"Guide clause {g['clause_id']} applies: {g['title'].lower()}.", "sources": [{"label": f"Clause {g['clause_id']}", "evidence": next(iter(g["evidence"]), None), "clause_id": g["clause_id"]}]}
               for g in review.guide if g["result"] == "applies" and g["outcome"] != "Accepted"][:3]
    claims = "No claims history on file." if any(i.key == "missing.claims_history" for i in review.items) else f"{len(review.claims)} claim{'s' if len(review.claims) != 1 else ''} listed."
    points.append({"text": claims, "sources": []})
    step = review.suggestion["step"]
    asks = [i for i in review.items if i.ask]
    message = None
    if step == "ask_broker":
        message = {"subject": f"{insured or 'Your submission'}: a few questions", "opening": f"Hello {contact}, thank you for sending this over. We need the following before an underwriter can look at it.",
                   "questions": [{"item": i.key, "text": i.ask} for i in asks], "closing": "One reply covering everything is ideal."}
    return {"headline": head, "points": points, "next_step": step, "why": review.suggestion["why"], "broker_message": message}


def compose(message: dict) -> str:
    """The email body, questions numbered. The approving person's name is added when it is sent."""
    questions = "\n\n".join(f"{i}. {q['text'].strip()}" for i, q in enumerate(message["questions"], start=1))
    return f"{message['opening'].strip()}\n\n{questions}\n\n{message['closing'].strip()}"


