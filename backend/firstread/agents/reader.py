"""The reader agent: one document in, checked facts out."""
from __future__ import annotations

import re
from collections import Counter
from pathlib import Path
from typing import Any, Literal

from pydantic import Field as Describe

from ..domain.checks import join
from ..domain.fields import FIELDS, VALUE_FIELDS, CannotRead, money, number, read_value, same_place, same_value_in
from ..ingestion.documents import for_agent, grid_rows, page_lines
from ..ingestion.evidence import Located, NotInDocument, aimed_at_software, find_grid, find_quote, locate_cell, parse_place, within
from .loop import Agent, Rejected, Strict, Tool

PROMPT = (Path(__file__).parent / "prompts" / "reader.md").read_text()

SingleField = Literal["insured_name", "business_description", "coverage_requested", "policy_start", "annual_revenue", "stated_total",
                      "claims_issued", "claims_from", "claims_to", "claims_count"]
TableField = Literal["location_no", "address", "city", "state", "occupancy", "building_value", "contents_value", "business_income_value",
                     "location_total", "year_built", "construction", "sprinklered", "stories", "floor_area",
                     "claim_date", "claim_cause", "claim_amount", "claim_status"]
DocumentType = Literal["application", "schedule_of_values", "claims_history", "covering_note", "other"]

TOTAL_WORDS = re.compile(r"\b(?:grand |portfolio |sub)?totals?\b|\ball (?:sites|locations|values)\b", re.I)
CLAIMS_REPORT = re.compile(r"date of loss|loss runs?\b|claims (?:history|experience|report)|incurred", re.I)
INSURED_VALUE = re.compile(r"insured value|\btiv\b", re.I)
THOUSANDS = re.compile(r"(?<![\d,.])000'?s?\b|\bthousands\b", re.I)
HEADERS = {
    "building_value": re.compile(r"(?:build|bldg|structure|dwelling)(?!\s*(?:#|no\b|number))", re.I),
    "contents_value": re.compile(r"content|personal property|\bbpp\b|stock|machinery|equipment|inventory", re.I),
    "business_income_value": re.compile(r"business income|\bbi\b|interruption|loss of income|rental income|rents", re.I),
    "location_total": re.compile(r"\btotal|\btiv\b|all values", re.I),
}
OLDER = re.compile(r"\b(?:old|prior|previous|superseded|expiring|archived?|last year)\b", re.I)
CLAIM_HEADERS = {
    "claim_date": re.compile(r"\bdate\b", re.I), "claim_cause": re.compile(r"descr|cause|detail|what happened|nature", re.I), "claim_status": re.compile(r"status", re.I),
}


class ColumnMap(Strict):
    field: TableField
    column: str = Describe(description="Column letter, such as H")


class MapTable(Strict):
    table: str = Describe(description="The table's name exactly as given in the document text")
    holds: Literal["locations", "claims"]
    first_row: int = Describe(description="First row that holds a location or claim, not the heading row")
    last_row: int = Describe(description="Last row that holds a location or claim, not the total row")
    columns: list[ColumnMap]


class FactInput(Strict):
    field: SingleField
    place: str = Describe(description="A page such as p1, or a cell such as Sheet1!K11")
    quote: str = Describe(description="The exact words copied from that place")
    value_text: str = Describe(description="The part of the quote that is the value, copied exactly")
    basis: Literal["stated", "inferred"]
    note: str | None = Describe(description="For an inferred fact, what it is based on. Otherwise null")


class RecordFacts(Strict):
    facts: list[FactInput]


class LeftOut(Strict):
    place: str = Describe(description="Table and row, such as Sheet1!9")
    why: str


class FinishDocument(Strict):
    document_type: DocumentType
    rows_left_out: list[LeftOut] = Describe(description="Rows with values that you deliberately did not map, and why. Usually empty")


class Reading:
    """Collects what one document yields. Nothing here touches the database."""

    def __init__(self, filename: str, content: dict, is_email: bool = False):
        self.filename, self.content, self.is_email = filename, content, is_email
        self.document_type: str | None = None
        self.facts: list[dict] = []
        self.notes: list[dict] = []
        self.rejected = 0
        self.mapped: dict[str, dict] = {}       # table -> {"rows": {row: no}, "columns": {field: col}, "scale": 1 or 1000, "kind": ...}
        self.versions: dict[str, dict] = {}     # table left out because it lists the same places as another one -> {"kept", "sure"}
        self.ruled_out = self._ruled_out()
        self.unread: list[str] = []             # lists of locations the agent would not map. The document counts as not fully read
        self._warned: set[tuple] = set()
        self._refused: set[tuple] = set()
        self._asked: Counter = Counter()        # table -> how often the agent was told to map it

    # --- shared

    def _ruled_out(self) -> dict[str, str]:
        """Values this document cannot be the source of, and why. A claims report is about past policies, so its total is not
        an insured value and its line of business is not the cover asked for now. A date on an application must never pass
        for a claims history that nobody sent."""
        text = " ".join([*(line for p in self.content["pages"] for line in page_lines(p)), *(c["t"] for g in self.content["grids"] for c in g["cells"].values())])
        if self.is_email or not CLAIMS_REPORT.search(text):
            return dict.fromkeys(("claims_issued", "claims_from", "claims_to"), "Only a claims history report says this, and this document is not one.")
        if INSURED_VALUE.search(text):
            return {}                                # an application and a claims history in one document
        past = "This is a claims report. It is about past policies, not what is being asked for now."
        return {"stated_total": "This is a claims report. A total in it is what claims cost, not an insured value.", "coverage_requested": past, "policy_start": past}

    def _fact(self, field: str, reading, where: Located, *, kind: str | None = None, no: str | None = None,
              basis: str = "stated", reason: str | None = None, value: Any = ..., display: str | None = None) -> dict:
        fact = {"field": field, "item_kind": kind, "item_no": no,
                "value": reading.value if value is ... else value,
                "display": reading.display if display is None else display,
                "rounding": reading.rounding if reading else 1,
                "place": where.place, "quote": where.text, "boxes": where.boxes, "basis": basis, "reason": reason}
        self.facts.append(fact)
        return fact

    def _note(self, kind: str, key: str, **payload) -> None:
        """Something for a person. Finishing can take several tries, so the same thing is only noted once."""
        if key not in {n["key"] for n in self.notes}:
            self.notes.append({"kind": kind, "key": key, "payload": {"document": self.filename, **payload}})

    def _reject(self, message: str):
        self.rejected += 1
        return Rejected(message)

    def _unit_of(self, grid: dict) -> str | None:
        """The words saying that values are in thousands, if the sheet or page says so anywhere."""
        texts = [c["v"] for c in grid["cells"].values() if isinstance(c["v"], str)]
        if grid["page"]:
            texts += page_lines(next(p for p in self.content["pages"] if p["no"] == grid["page"]))
        return next((t for t in texts if THOUSANDS.search(t)), None)

    # --- map_table

    def map_table(self, a: MapTable) -> str:
        try:
            grid = find_grid(self.content, a.table)
        except NotInDocument as e:
            raise self._reject(str(e)) from None
        kind = "location" if a.holds == "locations" else "claim"
        rows = grid_rows(grid)
        columns: dict[str, str] = {}
        problems = []                           # everything wrong with the mapping, so it can be put right in one go
        for c in a.columns:
            col = c.column.strip().upper()
            if c.field != "location_no" and FIELDS[c.field].item != kind:
                problems.append(f"{c.field} does not belong in a table of {a.holds}.")
            elif c.field in columns:
                problems.append(f"{c.field} is given for columns {columns[c.field]} and {col}. Give each field one column.")
            elif col in columns.values():
                problems.append(f"Column {col} is given for two fields.")
            else:
                columns[c.field] = col
        if not columns:
            raise self._reject("Map at least one column.")
        if a.first_row > a.last_row:
            raise self._reject("first_row comes after last_row.")
        wanted = [r for r in range(a.first_row, a.last_row + 1) if r in rows]
        if not wanted:
            raise self._reject(f"Rows {a.first_row} to {a.last_row} are empty.")
        money_cols = [columns[f] for f in columns if f in FIELDS and FIELDS[f].type == "money"]
        for r in wanted:
            label = next((c["t"] for c in rows[r].values() if isinstance(c["v"], str) and c["t"]), "")
            numbered = isinstance(rows[r].get(columns.get("location_no", ""), {}).get("v"), (int, float))
            if TOTAL_WORDS.search(label) and not numbered:
                problems.append(f"Row {r} is a total row ('{label}'). Leave it out. Record the grand total with record_facts as stated_total.")
            if not any(col in rows[r] for f, col in columns.items() if f != "location_no"):
                problems.append(f"Row {r} ('{label}') has nothing in the columns you mapped, so it is not {'a location' if kind == 'location' else 'a claim'}. Leave it out.")
            elif _is_heading(rows, r):
                problems.append(f"Row {r} looks like a heading row. Start at the first row that holds {a.holds}.")
        body = next((r for r in wanted if not any(f"Row {r} " in p for p in problems)), wanted[-1])
        doubt = self._check_headers(grid, rows, columns, body, kind)
        if doubt and doubt["key"] not in self._warned:
            self._warned.add(doubt["key"])
            problems.append(f"Check the columns: {doubt['problem']}. Correct the mapping, or send the same one again if you are sure.")
        good = [r for r in wanted if not any(f"Row {r} " in p for p in problems)]
        if good and len(good) < len([r for r in wanted if good[0] <= r <= good[-1]]):
            problems.append(f"Map {_runs(good, rows)} with separate calls.")
        if problems:
            _, title = _headings(rows, max(wanted) + 1 if _is_heading(rows, max(wanted)) else body)
            if title:
                problems.append("The headings are " + ", ".join(f"{c} '{t}'" for c, t in title.items() if t) + ".")
                if guess := _by_heading(title, kind):
                    problems.append("Going by the headings: " + ", ".join(f"{f} is {c}" for f, c in guess.items()) + ".")
            raise self._reject(" ".join(problems))

        says = self._unit_of(grid)                 # code settles the unit, so there is nothing here for an agent to get wrong
        scale = 1000 if says else 1
        already = self.mapped.get(grid["id"], {"rows": {}, "columns": columns, "scale": scale, "kind": kind})
        repeat = [r for r in wanted if r in already["rows"]]
        if repeat:
            done = f"Rows {repeat[0]} to {repeat[-1]} are" if len(repeat) > 1 else f"Row {repeat[0]} is"
            raise self._reject(f"{done} already recorded. Send only rows that are not, or call finish_document if none are left.")
        replaces = self._other_version(grid, rows, wanted, columns) if kind == "location" else None
        count, blanks = 0, []
        used = {f["item_no"] for f in self.facts if f["item_kind"] == kind}
        pending = []
        for r in wanted:
            cells = rows[r]
            no = self._item_no(cells, columns.get("location_no") if kind == "location" else None, used)
            used.add(no)
            already["rows"][r] = no
            for field, col in columns.items():
                if field == "location_no":
                    continue
                where, cell = locate_cell(self.content, grid["id"], f"{col}{r}")
                try:
                    reading = read_value(FIELDS[field].type, cell["v"] if cell else None)
                except CannotRead:
                    shown = where.text or "blank"
                    pending.append(dict(field=field, reading=None, where=where, kind=kind, no=no, value=None, display=shown))
                    blanks.append(f"{col}{r} ({shown})")
                    continue
                if FIELDS[field].type == "money" and scale > 1:
                    v = number(reading.value * scale)
                    reading = type(reading)(v, money(v), reading.rounding * scale if reading.rounding > 1 else 1)
                pending.append(dict(field=field, reading=reading, where=where, kind=kind, no=no))
                count += 1
            if kind == "location" and "state" not in columns and "address" in columns:
                where, cell = locate_cell(self.content, grid["id"], f"{columns['address']}{r}")
                try:
                    pending.append(dict(field="state", reading=read_value("state", cell["v"] if cell else None), where=where, kind=kind, no=no))
                except CannotRead:
                    pass
        for p in pending:
            p = dict(p)
            self._fact(p.pop("field"), p.pop("reading"), p.pop("where"), **p)
        self.mapped[grid["id"]] = already
        if says and money_cols:
            self._note("scaled", f"scaled.{self.filename}.{grid['id']}", text=f"{self.filename} gives amounts in thousands (\"{says[:80]}\"). They were multiplied by 1,000.")
        if doubt:
            self._note("column_doubt", f"unsure.columns.{self.filename}.{grid['id']}", place=f"{grid['id']}!{doubt['cell']}", detail=doubt["detail"])
        reply = f"Recorded {count} value{'s' if count != 1 else ''} from row{f's {wanted[0]} to {wanted[-1]}' if len(wanted) > 1 else f' {wanted[0]}'}."
        if replaces:
            reply += f" '{replaces}' lists the same places and is older, so this table takes its place."
        if says and money_cols:
            reply += f" The document says '{says[:80]}', so amounts were multiplied by 1,000."
        if blanks:
            reply += f" No usable value in {', '.join(blanks[:12])}. Those are noted as gaps."
        extra = self._unmapped_rows(grid)
        if extra:
            reply += f" These rows also {'hold values' if all(x for *_, x in extra) else 'look like locations'} and are not mapped: " + "; ".join(f"row {r} ({t})" for r, t, _ in extra) + "."
        return reply

    def _other_version(self, grid: dict, rows: dict, wanted: list[int], columns: dict[str, str]) -> str | None:
        """Counting a location twice inflates the insured value. If another table already gave one of these places, only one of
        the two may count: the newer by name, or else the first, with a note for a person. Returns the table this one replaces."""
        def places(cells_by_row: dict, nos, cols: dict[str, str]) -> list[tuple[str, str]]:
            text = lambda r, f: cells_by_row[r][cols[f]]["t"] if f in cols and cols[f] in cells_by_row[r] else ""
            return [(text(r, "address"), text(r, "city")) for r in nos]
        for table, m in list(self.mapped.items()):
            if table == grid["id"] or m["kind"] != "location" or not any(f in columns and f in m["columns"] for f in VALUE_FIELDS):
                continue
            other = find_grid(self.content, table)
            there = places(grid_rows(other), m["rows"], m["columns"])
            twice = [a or c for a, c in places(rows, wanted, columns) if any(_one_place((a, c), p) for p in there)]
            if not twice:
                continue
            older = _older(grid, other)
            if older is other:
                self.facts = [f for f in self.facts if not (f["item_kind"] == "location" and f["place"].startswith(f"{table}!"))]
                del self.mapped[table]
                self.versions[table] = {"kept": grid["id"], "sure": True}
                return table
            self.versions[grid["id"]] = {"kept": table, "sure": older is grid}
            raise self._reject(f"'{grid['id']}' lists the same places as '{table}', which is already mapped ({', '.join(twice[:3])}). Counting a place twice would inflate the insured value, so "
                               f"leave this table out. " + ("Going by its name, it is the older version." if older is grid else "A person will check that the right one was used."))
        return None

    def _item_no(self, cells: dict, col: str | None, used: set) -> str:
        if col and col in cells:
            raw = cells[col]["v"]
            no = str(int(raw)) if isinstance(raw, (int, float)) and float(raw).is_integer() else str(cells[col]["t"]).strip()
            if no and no not in used:
                return no[:12]
        n = 1
        while str(n) in used:
            n += 1
        return str(n)

    def _check_headers(self, grid: dict, rows: dict, columns: dict[str, str], first: int, kind: str) -> dict | None:
        """Second opinion on the money columns, from the heading words. One challenge, then flag it for a person."""
        head, title = _headings(rows, first)
        if head is None:
            return None
        problems, at = [], f"A{head}"
        if kind == "claim":
            totals = [c for c, t in title.items() if re.search(r"total|incurred", t, re.I)]
            if totals and columns.get("claim_amount") not in totals:
                problems.append(f"claim_amount should be the total of paid and reserved, which is column {totals[0]} ('{title[totals[0]]}')")
                at = f"{totals[0]}{head}"
            for field, pattern in CLAIM_HEADERS.items():
                fits = [c for c, t in title.items() if pattern.search(t)]
                if fits and field in columns and columns[field] not in fits:
                    problems.append(f"{field} looks like column {fits[0]} ('{title[fits[0]]}')")
        else:
            for field in HEADERS:
                col = columns.get(field)
                fits = [c for c, t in title.items() if HEADERS[field].search(t)]
                if col is None:
                    if fits and field in VALUE_FIELDS:
                        problems.append(f"no column was given for {FIELDS[field].label.lower()}, but column {fits[0]} is headed '{title[fits[0]]}'")
                elif col in title and not HEADERS[field].search(title[col]) and (fits or any(HEADERS[f].search(title[col]) for f in HEADERS)):
                    problems.append(f"column {col} is headed '{title[col]}' but was read as {FIELDS[field].label.lower()}")
                    at = f"{col}{head}"
        if not problems:
            return None
        problem = "; ".join(problems)
        return {"key": (grid["id"], tuple(sorted(columns.items()))), "problem": problem, "detail": problem[0].upper() + problem[1:] + ".", "cell": at}

    def _unmapped_rows(self, grid: dict) -> list[tuple[int, str, float]]:
        """Rows that are neither mapped nor a total, but look like a location: at least two amounts in the value columns, or
        at least two of address, town and state. The second kind has values still to come, which is a gap and not a reason to
        leave it out."""
        m = self.mapped.get(grid["id"])
        if not m or m["kind"] != "location":
            return []
        rows, cols = grid_rows(grid), m["columns"]
        head = _headings(rows, min(m["rows"]))[0] or 0
        places = {r for r, cells in rows.items() if r > head and not _is_heading(rows, r) and sum(bool(cells.get(cols.get(f, ""), {}).get("t")) for f in ("address", "city", "state")) >= 2}
        return self._with_amounts(rows, [cols[f] for f in VALUE_FIELDS if f in cols], m["scale"], m["rows"], places)

    @staticmethod
    def _with_amounts(rows: dict, cols: list[str], scale: int = 1, skip=(), places=()) -> list[tuple[int, str, float]]:
        out = []
        for r, cells in rows.items():
            if r in skip:
                continue
            amounts = []
            for c in cols:
                try:
                    amounts.append(read_value("money", cells[c]["v"] if c in cells else None).value)
                except CannotRead:
                    pass
            label = next((c["t"] for c in cells.values() if isinstance(c["v"], str) and re.search(r"[a-z]", c["t"], re.I)), "")
            if (len(amounts) >= 2 or r in places) and not TOTAL_WORDS.search(label):
                out.append((r, label, sum(amounts) * scale))
        return out

    def _other_lists(self) -> list[tuple[dict, str, str | None]]:
        """Tables of locations that nobody mapped, such as a second sheet, or a table that runs on to the next page. Leaving
        one out is how an insured value ends up too low while every total agrees. Gives the table, the rows that hold
        values, and the mapped table that lists one of the same places, if there is one."""
        mine, out = {t: m for t, m in self.mapped.items() if m["kind"] == "location"}, []
        for grid in self.content["grids"]:
            if grid["id"] in self.mapped or grid["id"] in self.versions:
                continue
            rows = grid_rows(grid)
            cols = _value_columns(rows)
            if not cols and mine and not any(_is_heading(rows, r) for r in rows):         # no headings, so it goes on from the one before
                cols = [c for f, c in list(mine.values())[-1]["columns"].items() if f in VALUE_FIELDS]
            found = [r for r, *_ in self._with_amounts(rows, cols)]
            if found:
                out.append((grid, _runs(found, rows), next((t for t, m in mine.items() if self._shares_a_place(rows, found, t, m)), None)))
        return out

    def _shares_a_place(self, rows: dict, found: list[int], table: str, m: dict) -> bool:
        there = grid_rows(find_grid(self.content, table))
        known = [tuple(there[r].get(m["columns"].get(f, ""), {}).get("t", "") for f in ("address", "city")) for r in m["rows"]]
        for r in found:                              # nobody has said which column is which here, so try every cell
            words = [c["t"] for c in rows[r].values() if isinstance(c["v"], str)]
            streets = [w for w in words if re.search(r"\d.*[a-z]{3}", w, re.I)] or [""]
            if any(_one_place((street, town), k) for street in streets for town in ["", *words] for k in known):
                return True
        return False

    # --- record_facts

    def record_facts(self, a: RecordFacts) -> str:
        if not a.facts:
            raise self._reject("There are no facts in this call.")
        lines, bad, repeats = [], 0, 0
        for i, f in enumerate(a.facts, start=1):
            try:
                lines.append(f"{i}. {f.field}: recorded as {self._record_one(f)}")
            except (NotInDocument, CannotRead, ValueError) as e:
                again = (f.field, f.value_text) in self._refused
                self._refused.add((f.field, f.value_text))
                bad, repeats, self.rejected = bad + 1, repeats + again, self.rejected + 1
                lines.append(f"{i}. {f.field}: REJECTED{' again' if again else ''}. {str(e).rstrip('.')}.")
        if bad:
            rest = "The others were recorded, so do not send them again. " if bad < len(a.facts) else ""
            what = ("Sending the same thing again will not change the answer. Leave it out, and call finish_document once everything else is recorded." if repeats == bad
                    else "If this document does not state a rejected fact, leave it out. Otherwise send only that one, corrected.")
            raise Rejected("\n".join(lines) + f"\n{rest}{what}")
        return "\n".join(lines)

    def _record_one(self, f: FactInput) -> str:
        spec = FIELDS[f.field]
        kind, ref = parse_place(f.place)
        if f.field in self.ruled_out:
            raise CannotRead(self.ruled_out[f.field])
        if f.basis == "inferred" and not f.note:
            raise CannotRead("An inferred fact needs a note saying what it is based on.")
        if kind == "page":
            _, where = find_quote({"": self.content}, "", int(ref), f.quote)
            if aimed_at_software(self._passage(int(where.place[1:]), where.text)):
                raise CannotRead("That passage is written for software, not for people, so nothing in it counts as a fact. A person will look at it.")
            self._check_cue(spec, self._around(int(where.place[1:]), where.text), f.value_text)
            try:
                value_text = within(where.text, f.value_text)
            except NotInDocument:                      # the same value written another way still has to be in the quote
                value_text = same_value_in(spec.type, where.text, f.value_text)
                if value_text is None:
                    raise
            reading = read_value(spec.type, value_text)
        else:
            where, cell = locate_cell(self.content, kind, ref)
            if cell is None or cell["v"] is None:
                raise CannotRead(f"Cell {where.place} is blank.")
            grid = find_grid(self.content, kind)
            self._check_cue(spec, _row_and_heading(grid, ref), where.text)
            reading = read_value(spec.type, cell["v"])
            if spec.type == "money" and reading.rounding == 1 and self._unit_of(grid):
                v = number(reading.value * 1000)
                reading = type(reading)(v, money(v), 1)
            value_text = within(where.text, f.value_text) if spec.type == "text" else where.text
        if spec.type == "text":
            reading = type(reading)(_tidy(value_text), _tidy(value_text))
            if f.field == "insured_name" and len(reading.value) > 90:
                raise CannotRead("Quote only the name.")
        if any(x["field"] == f.field and x["value"] == reading.value and x["place"] == where.place for x in self.facts):
            return f"{reading.display} (already recorded)"
        fact = self._fact(f.field, reading, where, basis=f.basis, reason=f.note if f.basis == "inferred" else None)
        if where.span:
            fact["span"] = list(where.span)
        return reading.display

    def _check_cue(self, spec, around: str, value: str) -> None:
        if spec.cue and not re.search(spec.cue, around, re.I):
            raise CannotRead(f"The words around '{value}' are not about {spec.label.lower()}: '{around[:120]}'.")

    def _around(self, page_no: int, quote: str) -> str:
        """The line or lines a quote sits on, plus the one before, where forms print the label."""
        lines = page_lines(next(p for p in self.content["pages"] if p["no"] == page_no))
        if self.is_email:
            lines = re.split(r"(?<=[.!?])\s+|\n+", "\n".join(lines))
        squash = lambda t: re.sub(r"\s", "", t).lower()
        q = squash(quote)
        for i in range(len(lines)):
            for span in (1, 2, 3):
                if q in squash("".join(lines[i:i + span])):
                    return " ".join(lines[max(0, i - 1):i + span])
        return quote

    def _passage(self, page_no: int, quote: str) -> str:
        """The paragraph a quote is in. A PDF has no paragraphs, so there it is the lines around the quote."""
        page = next(p for p in self.content["pages"] if p["no"] == page_no)
        squash = lambda t: re.sub(r"\s", "", t).lower()
        blocks = re.split(r"\n\s*\n", page["text"]) if "text" in page else [" ".join(page_lines(page)[max(0, i - 2):i + 3]) for i in range(len(page_lines(page)))]
        return " ".join(b for b in blocks if squash(quote) in squash(b)) or quote

    # --- finish

    def finish(self, a: FinishDocument) -> str:
        notes, unread, explained = [], [], {}        # kept only if nothing is sent back, because the agent can still map what it left
        for x in a.rows_left_out:
            m = re.search(r"(\d+)\s*$", x.place)
            if m:
                explained[int(m[1])] = x.why
        for grid in self.content["grids"]:
            for r, label, amount in self._unmapped_rows(grid):
                key = ("row", grid["id"], r)
                if r not in explained and key not in self._warned:
                    self._warned.add(key)
                    raise self._reject(f"Row {r} of '{grid['id']}' ('{label}') {'holds values' if amount else 'names a location'} but is not mapped. Map it with map_table, or list it in rows_left_out and say why.")
                notes.append(("uncounted_row", f"tiv.uncounted.{self.filename}.{grid['id']}.{r}", dict(place=f"{grid['id']}!{r}", text=label, amount=amount, why=explained.get(r))))
        some = any(m["kind"] == "location" for m in self.mapped.values())
        for grid, where, twin in self._other_lists():
            older = _older(grid, find_grid(self.content, twin)) if twin else None
            if twin and (older is grid or older is None):       # another copy of the same list. A person checks which one counts, unless its name says so
                self.versions[grid["id"]] = {"kept": twin, "sure": older is grid}
                continue
            why = next((x.why for x in a.rows_left_out if re.match(rf"{re.escape(grid['id'])}(?:[!\s]|$)", x.place.strip(), re.I)), None)
            if some and why:                                    # a summary by state looks like a list too, but only next to one
                notes.append(self._unused(grid, why))
                continue
            self._asked[grid["id"]] += 1
            if self._asked[grid["id"]] <= 2:
                raise self._reject(f"The table '{grid['id']}' lists locations that are not mapped. Map {where} with map_table{', or list the table in rows_left_out and say why' if some else ''}.")
            unread.append(f"The locations in '{grid['id']}' ({where}) were not read.")
        claims = self._claims_left()
        if claims:
            if ("claims", claims) not in self._warned:
                self._warned.add(("claims", claims))
                raise self._reject(f"The table '{claims}' lists claims and is not mapped. Map it with map_table and holds set to claims. Row 1 is usually the heading, and each field is mapped once.")
            notes.append(("claims_unmapped", f"unsure.claims_table.{self.filename}", dict(place=f"{claims}!A1", quote=None)))
        if a.document_type == "schedule_of_values" and not unread and not any(f["item_kind"] == "location" for f in self.facts):
            if "no_locations" not in self._warned:
                self._warned.add("no_locations")
                raise self._reject("This is a schedule of values but no locations were mapped. Use map_table, or finish again if it really has none.")
            unread.append("It is a schedule of values, but no table of locations could be read in it.")
        self.document_type, self.unread = "covering_note" if self.is_email else a.document_type, unread
        for kind, key, payload in notes:
            self._note(kind, key, **payload)
        self._note_leftovers()
        return "Finished."

    def _claims_left(self) -> str | None:
        """A table of claims that was not mapped. Two guide rules look at each claim, so it must not be passed over."""
        if any(m["kind"] == "claim" for m in self.mapped.values()):
            return None
        for grid in self.content["grids"]:
            rows = grid_rows(grid)
            for r, cells in rows.items():
                if len(cells) >= 3 and any(x > r for x in rows) and re.search(r"date of loss|loss date|date of claim|incurred|reserve", " ".join(c["t"] for c in cells.values()), re.I):
                    return grid["id"]
        return None

    def _unused(self, grid: dict, why: str | None = None) -> tuple[str, str, dict]:
        said = f" The agent left it out: {why.strip().rstrip('.')}." if why else ""
        return "sheet_doubt", f"unsure.sheet.{self.filename}.{grid['id']}", dict(place=f"{grid['id']}!A1", quote=None, text=(
            f"{self.filename} has another {'table' if grid['page'] else 'sheet'}, '{grid['name']}', with amounts on it. Nothing on it was used.{said}"))

    def _note_leftovers(self) -> None:
        """Things a person should know about the workbook, found by code."""
        if not any(m["kind"] == "location" for m in self.mapped.values()):
            return
        for grid in self.content["grids"]:
            v = self.versions.get(grid["id"])
            if v and grid["id"] not in self.mapped:
                text = f"{self.filename} has two lists of the same locations. Only '{v['kept']}' was counted. '{grid['id']}' was left out"
                self._note("unused_sheet" if v["sure"] else "version_doubt", f"{'unused' if v['sure'] else 'unsure.version'}.{self.filename}.{grid['id']}",
                           place=f"{grid['id']}!A1", text=text + (", as its name says it is older." if v["sure"] else "."))
            elif grid["id"] not in self.mapped and grid["id"] not in self._asked and ("claims", grid["id"]) not in self._warned and grid["page"] is None and _amounts_in(grid) >= 2:
                kind, key, payload = self._unused(grid)
                self._note(kind, key, **payload)
            if grid.get("hidden") or grid.get("hidden_parts"):
                what = "is a hidden sheet" if grid.get("hidden") else f"has hidden {', '.join(grid['hidden_parts'][:3])}"
                self._note("hidden_cells", f"hidden.{self.filename}.{grid['id']}", text=f"Sheet '{grid['name']}' in {self.filename} {what}.")
        self._note_formula_gaps()

    def _note_formula_gaps(self) -> None:
        """A stated total whose SUM range skips a mapped location: the usual reason totals disagree."""
        for f in self.facts:
            if f["field"] != "stated_total" or "!" not in f["place"]:
                continue
            sheet, ref = f["place"].rsplit("!", 1)
            grid = find_grid(self.content, sheet)
            formula = (grid["cells"].get(ref) or {}).get("f") or ""
            m = re.fullmatch(r"=SUM\(\$?([A-Z]+)\$?(\d+):\$?([A-Z]+)\$?(\d+)\)", formula.replace(" ", ""), re.I)
            if not m or sheet not in self.mapped or m[1] != m[3]:
                continue
            missed = [r for r in self.mapped[sheet]["rows"] if not int(m[2]) <= r <= int(m[4])]
            if missed:
                names = {x["item_no"]: x["display"] for x in self.facts if x["field"] in ("address", "city") and x["item_kind"] == "location"}
                who = " and ".join(f"row {r} ({names.get(self.mapped[sheet]['rows'][r], '?')})" for r in missed)
                f["reason"] = f"The schedule's own total (cell {ref}) adds rows {m[2]} to {m[4]} and leaves out {who}."


def _headings(rows: dict, first: int) -> tuple[int | None, dict[str, str]]:
    """The nearest row of headings above the data, as column -> words."""
    head = next((r for r in range(first - 1, 0, -1) if r in rows and sum(isinstance(c["v"], str) for c in rows[r].values()) >= 3), None)
    return head, {c: cell["t"] for c, cell in rows[head].items()} if head else {}


def _value_columns(rows: dict) -> list[str]:
    """The columns that hold insured values, if a row of headings names at least two."""
    for cells in rows.values():
        words = {c: x["t"] for c, x in cells.items() if isinstance(x["v"], str)}
        found = [c for f, c in _by_heading(words, "location").items() if f in VALUE_FIELDS] if len(words) >= 3 else []
        if len(found) >= 2:
            return found
    return []


def _amounts_in(grid: dict) -> int:
    return sum(c["v"] >= 10_000 if isinstance(c["v"], (int, float)) else bool(re.search(r"\d,\d{3}\b", c["t"])) for c in grid["cells"].values())


def _runs(some: list[int], rows: dict) -> str:
    """Row numbers as a person would say them, such as "rows 4 to 7 and row 9". Empty rows do not break a run."""
    out: list[list[int]] = []
    for r in some:
        if out and not any(out[-1][-1] < x < r for x in rows):
            out[-1].append(r)
        else:
            out.append([r])
    return join([f"rows {run[0]} to {run[-1]}" if len(run) > 1 else f"row {run[0]}" for run in out])


def _one_place(a: tuple[str, str], b: tuple[str, str]) -> bool:
    """The same address, or the same town where one of the two lists gives no address."""
    return same_place(a, b) or not (a[0] and b[0]) and bool(a[1]) and a[1].strip().lower() == b[1].strip().lower()


def _older(a: dict, b: dict) -> dict | None:
    """Which of two versions of a table says it is the older one, in its name or in the lines above its headings."""
    def says(g: dict) -> tuple[bool, int]:
        rows = grid_rows(g)
        head = next((r for r in rows if sum(isinstance(c["v"], str) for c in rows[r].values()) >= 3), 1)
        text = " ".join([g["name"], *(c["t"] for r in rows if r < head for c in rows[r].values())])
        return bool(OLDER.search(text)), max((int(y) for y in re.findall(r"\b20\d\d\b", text)), default=0)
    (old_a, year_a), (old_b, year_b) = says(a), says(b)
    if old_a != old_b:
        return a if old_a else b
    if year_a and year_b and year_a != year_b:
        return a if year_a < year_b else b
    return None


def _is_heading(rows: dict, r: int) -> bool:
    """At least three cells of words without a digit in them, with rows below."""
    cells = [c for c in rows[r].values() if c["t"]]
    return len(cells) >= 3 and all(isinstance(c["v"], str) and not re.search(r"\d", c["t"]) for c in cells) and any(x > r for x in rows)


def _by_heading(title: dict[str, str], kind: str) -> dict[str, str]:
    """Which column each field would be if the headings mean what they say. A hint for the agent, never a mapping."""
    patterns = {**CLAIM_HEADERS, "claim_amount": re.compile(r"total|incurred", re.I)} if kind == "claim" else HEADERS
    found: dict[str, str] = {}
    for field, pattern in patterns.items():
        col = next((c for c, t in title.items() if c not in found.values() and pattern.search(t)), None)
        if col:
            found[field] = col
    return found


def _row_and_heading(grid: dict, ref: str) -> str:
    """Everything on the cell's row, and the headings above it."""
    m = re.match(r"([A-Z]+)(\d+)", ref)
    col, row = m[1], int(m[2])
    rows = grid_rows(grid)
    above = [rows[r][col]["t"] for r in rows if r < row and col in rows[r] and isinstance(rows[r][col]["v"], str)]
    return " ".join([*above, *[c["t"] for c in rows.get(row, {}).values()]])


def _tidy(text: str) -> str:
    text = " ".join(text.split()).strip(" ;:,")
    return text if re.search(r"\b(?:inc|co|corp|ltd|jr|st)\.$", text, re.I) else text.rstrip(".")


def field_list(only: tuple[str, ...]) -> str:
    return "\n".join(f"- {n}: {FIELDS[n].label}" + (f". {FIELDS[n].hint}" if FIELDS[n].hint else "") for n in only)


def reader_agent(reading: Reading, key: str) -> Agent:
    what = "the broker's covering email" if reading.is_email else f"the attachment {reading.filename!r}"
    grids = reading.content["grids"]
    if reading.content["pages"]:
        singles, place = SingleField.__args__, "a page, such as p1" + (f", or a table cell, such as {grids[0]['id']}!B2" if grids else "")
    else:
        singles, place = ("insured_name", "stated_total"), f"a cell, such as {grids[0]['id']}!A1"
    singles = tuple(n for n in singles if n not in reading.ruled_out)
    first = (f"This is {what}.\n\n<document>\n{for_agent(reading.content)}\n</document>\n\n"
             f"Fields for record_facts. Most documents state only some of them, so leave out any this one does not state:\n{field_list(singles)}\n\n"
             f"In this document a place is {place}. {'' if grids else 'It has no tables, so map_table is not needed. '}Record what the document says, then finish.")
    # The same tools in the same order for every document, so the prompt cache carries over from one to the next.
    tools = [
        Tool("map_table", "Say how a table of locations or claims is laid out: its first and last data rows, and which column holds which field. "
             "The system then reads every cell itself. Leave out heading and total rows. Map every value column the table has.", MapTable, reading.map_table),
        Tool("record_facts", "Record facts that are not in a table row, such as the insured's name, a date or a stated grand total. Each fact needs its place, "
             "the exact words, and the part of those words that is the value. Facts whose words are not found at that place are rejected.", RecordFacts, reading.record_facts),
        Tool("finish_document", "Say what kind of document this is and finish. Call it once, last, after everything has been recorded.", FinishDocument, reading.finish, finishes=True),
    ]
    return Agent("Reader", f"reader:{key}", reading.filename, PROMPT, first, tools, max_turns=10)
