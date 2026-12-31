"""The fields the product knows, and the code that reads a value out of quoted text.

Agents never hand over a number. They point at words or cells, and these functions read the value.
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal, InvalidOperation


@dataclass(frozen=True)
class Field:
    name: str
    label: str
    type: str                    # text | money | date | int | year | state | construction | yesno | coverage
    item: str | None = None      # None, "location" or "claim"
    essential: bool = False
    hint: str = ""
    cue: str = ""                # words that must appear next to the value, so "None" about painting is not read as no claims


FIELDS: dict[str, Field] = {f.name: f for f in [
    Field("insured_name", "Insured name", "text", essential=True, hint="Legal name of the business asking for insurance, not the broker or an insurer"),
    Field("business_description", "Business description", "text", essential=True, hint="What the business does"),
    Field("coverage_requested", "Cover requested", "coverage", essential=True, hint="Property, general liability or both"),
    Field("policy_start", "Policy start", "date", essential=True, hint="The start date asked for. Leave it out if no year is given", cue=r"start|effective|incept|from|begin"),
    Field("annual_revenue", "Annual revenue", "money", hint="Annual sales, revenue or receipts of the whole business", cue=r"revenue|sales|receipts|turnover"),
    Field("stated_total", "Stated total insured value", "money", essential=True, hint="A total insured value (TIV) for all locations together, wherever it is written", cue=r"total|\btiv\b|insured value|all (?:sites|locations|values)"),
    Field("claims_issued", "Claims history issued", "date", hint="Date the insurer issued or valued the claims history. Only from a claims history report", cue=r"issue|valu|as of|report date|run date"),
    Field("claims_from", "Claims history from", "date", hint="First day the claims history covers", cue=r"period|cover|from|between"),
    Field("claims_to", "Claims history to", "date", hint="Last day the claims history covers", cue=r"period|cover|\bto\b|between"),
    Field("claims_count", "Number of claims", "int", hint="How many claims a document says there were. 'No claims' is 0", cue=r"claim|loss|incident|break-in"),
    Field("address", "Address", "text", "location", True),
    Field("city", "City", "text", "location"),
    Field("state", "State", "state", "location", True),
    Field("occupancy", "Use", "text", "location"),
    Field("building_value", "Building", "money", "location", True),
    Field("contents_value", "Contents", "money", "location", True, "Contents, stock, machinery or business personal property"),
    Field("business_income_value", "Business income", "money", "location", True, "Business income, interruption or loss of income"),
    Field("location_total", "Location total", "money", "location", hint="The total the document states for this one location"),
    Field("year_built", "Year built", "year", "location", True),
    Field("construction", "Construction", "construction", "location", True),
    Field("sprinklered", "Sprinklers", "yesno", "location", True),
    Field("stories", "Stories", "int", "location"),
    Field("floor_area", "Floor area (sq ft)", "int", "location"),
    Field("claim_date", "Date of loss", "date", "claim"),
    Field("claim_cause", "What happened", "text", "claim"),
    Field("claim_amount", "Amount", "money", "claim", hint="Paid plus reserved. Use a total column where there is one"),
    Field("claim_status", "Status", "text", "claim"),
]}

VALUE_FIELDS = ("building_value", "contents_value", "business_income_value")
MATERIAL_FIELDS = VALUE_FIELDS + ("stated_total", "policy_start", "state", "claims_issued", "claims_from", "claims_to")

CONSTRUCTION = {
    "frame": "Frame", "joisted_masonry": "Joisted masonry", "noncombustible": "Noncombustible",
    "masonry_noncombustible": "Masonry noncombustible", "modified_fire_resistive": "Modified fire resistive",
    "fire_resistive": "Fire resistive",
}

STATES = {
    "AL": "Alabama", "AK": "Alaska", "AZ": "Arizona", "AR": "Arkansas", "CA": "California", "CO": "Colorado",
    "CT": "Connecticut", "DE": "Delaware", "DC": "District of Columbia", "FL": "Florida", "GA": "Georgia",
    "HI": "Hawaii", "ID": "Idaho", "IL": "Illinois", "IN": "Indiana", "IA": "Iowa", "KS": "Kansas",
    "KY": "Kentucky", "LA": "Louisiana", "ME": "Maine", "MD": "Maryland", "MA": "Massachusetts", "MI": "Michigan",
    "MN": "Minnesota", "MS": "Mississippi", "MO": "Missouri", "MT": "Montana", "NE": "Nebraska", "NV": "Nevada",
    "NH": "New Hampshire", "NJ": "New Jersey", "NM": "New Mexico", "NY": "New York", "NC": "North Carolina",
    "ND": "North Dakota", "OH": "Ohio", "OK": "Oklahoma", "OR": "Oregon", "PA": "Pennsylvania", "PR": "Puerto Rico",
    "RI": "Rhode Island", "SC": "South Carolina", "SD": "South Dakota", "TN": "Tennessee", "TX": "Texas",
    "UT": "Utah", "VT": "Vermont", "VA": "Virginia", "WA": "Washington", "WV": "West Virginia", "WI": "Wisconsin",
    "WY": "Wyoming",
}
_STATE_BY_NAME = {v.lower(): k for k, v in STATES.items()}

_WORD_NUMBERS = {w: i for i, w in enumerate(
    "zero one two three four five six seven eight nine ten eleven twelve".split())}
_WORD_NUMBERS |= {"no": 0, "none": 0, "nil": 0}

_SCALE = {"k": 1_000, "thousand": 1_000, "m": 1_000_000, "mm": 1_000_000, "mil": 1_000_000, "million": 1_000_000,
          "b": 1_000_000_000, "bn": 1_000_000_000, "billion": 1_000_000_000}
_MONEY = re.compile(
    r"(?<![\w.,/-])\$?\s?(\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)\s?(million|thousand|billion|mil|mm|bn|[kmb])?(?![\w/-]|[.,]\d)",
    re.I)

_MONTHS = "january february march april may june july august september october november december".split()
_DATE_PATTERNS = [
    (re.compile(r"(?<!\d)(\d{4})-(\d{1,2})-(\d{1,2})(?!\d)"), lambda m: (int(m[1]), int(m[2]), int(m[3]))),
    (re.compile(r"(?<!\d)(\d{1,2})/(\d{1,2})/(\d{4}|\d{2})(?!\d)"),
     lambda m: (int(m[3]) + (2000 if len(m[3]) == 2 else 0), int(m[1]), int(m[2]))),
    (re.compile(r"\b([A-Za-z]{3,9})\.? (\d{1,2})(?:st|nd|rd|th)?,? (\d{4})\b"), lambda m: (int(m[3]), _month(m[1]), int(m[2]))),
    (re.compile(r"\b(\d{1,2})(?:st|nd|rd|th)? ([A-Za-z]{3,9})\.?,? (\d{4})\b"), lambda m: (int(m[3]), _month(m[2]), int(m[1]))),
]


_NO_YEAR = re.compile(rf"\b(?:{'|'.join(m[:3] for m in _MONTHS)})[a-z]*\.? \d{{1,2}}\b|\b\d{{1,2}}/\d{{1,2}}\b", re.I)


class CannotRead(ValueError):
    """The words are there but do not hold a value of the expected type."""


@dataclass(frozen=True)
class Reading:
    value: object          # JSON-ready
    display: str
    rounding: float = 1    # size of the last stated digit: "$9.6M" is known to the nearest 100,000


def _month(name: str) -> int:
    for i, full in enumerate(_MONTHS, start=1):
        if len(name) >= 3 and full.startswith(name.lower()):
            return i
    raise CannotRead(f"'{name}' is not a month")


def clean(text: str) -> str:
    text = unicodedata.normalize("NFKC", str(text))
    text = text.translate({0x2018: "'", 0x2019: "'", 0x201C: '"', 0x201D: '"', 0x2013: "-", 0x2014: "-", 0x00A0: " "})
    return re.sub(r"\s+", " ", text).strip()


def number(value: Decimal | float | int) -> int | float:
    d = Decimal(str(value)).quantize(Decimal("0.01"))
    return int(d) if d == d.to_integral_value() else float(d)


def money(value: float | int | None) -> str:
    if value is None:
        return "not stated"
    return f"${value:,.0f}" if float(value).is_integer() else f"${value:,.2f}"


def _all_money(text: str) -> list[Reading]:
    out = []
    for m in _MONEY.finditer(text):
        digits, unit = m[1], (m[2] or "").lower()
        try:
            base = Decimal(digits.replace(",", ""))
        except InvalidOperation:
            continue
        scale = _SCALE.get(unit, 1)
        decimals = len(digits.split(".")[1]) if "." in digits else 0
        rounding = scale / (10 ** decimals) if unit else 1
        value = number(base * scale)
        out.append(Reading(value, money(value), rounding))
    return out


def _all_dates(text: str) -> list[Reading]:
    found: list[tuple[int, Reading]] = []
    for pattern, parts in _DATE_PATTERNS:
        for m in pattern.finditer(text):
            try:
                d = date(*parts(m))
            except (ValueError, CannotRead):
                continue
            found.append((m.start(), Reading(d.isoformat(), show_date(d))))
    return [r for _, r in sorted(found, key=lambda x: x[0])]


def show_date(d: date) -> str:
    return f"{d:%b} {d.day}, {d.year}"


def _only(readings: list[Reading], what: str, text: str) -> Reading:
    distinct = {repr(r.value): r for r in readings}
    if not distinct:
        raise CannotRead(f"there is no {what} in '{text}'")
    if len(distinct) > 1:
        raise CannotRead(f"'{text}' holds {len(distinct)} different {what}s, so it is not clear which one is meant")
    return readings[0]


def _construction(text: str) -> Reading:
    t = re.sub(r"[^a-z ]", " ", text.lower().replace("non-combustible", "noncombustible").replace("non combustible", "noncombustible"))
    t = " ".join(t.split())
    rules = [
        ("modified_fire_resistive", ("modified fire resist", "mfr")), ("fire_resistive", ("fire resist", "fr")),
        ("masonry_noncombustible", ("masonry noncombustible", "mnc")), ("joisted_masonry", ("joisted masonry", "jm")),
        ("noncombustible", ("noncombustible", "nc")), ("frame", ("frame", "wood frame")),
    ]
    for key, words in rules:
        if any((w in t if len(w) > 3 else w in t.split()) for w in words):
            return Reading(key, CONSTRUCTION[key])
    raise CannotRead(f"'{text}' is not a construction class the guide uses")


def _yesno(text: str) -> Reading:
    t = clean(text).lower().strip(" .")
    if t in {"y", "yes", "full", "fully", "throughout", "100%", "fully sprinklered", "yes, throughout", "full wet system"}:
        return Reading(True, "Yes")
    if t in {"n", "no", "none", "not sprinklered", "unsprinklered"}:
        return Reading(False, "No")
    if "partial" in t or "part" == t:
        return Reading(False, "Partial")
    raise CannotRead(f"'{text}' does not say yes or no")


def _coverage(text: str) -> Reading:
    t = text.lower()
    lines = []
    if re.search(r"\bproperty\b", t):
        lines.append("property")
    if re.search(r"general liability|\bgl\b|\bliability\b", t):
        lines.append("general_liability")
    if not lines:
        raise CannotRead(f"'{text}' does not name property or general liability")
    names = {"property": "Property", "general_liability": "General liability"}
    return Reading(lines, " and ".join(names[x] for x in lines))


def _state(text: str) -> Reading:
    t = clean(text)
    if t.upper() in STATES:
        return Reading(t.upper(), t.upper())
    if t.lower() in _STATE_BY_NAME:
        code = _STATE_BY_NAME[t.lower()]
        return Reading(code, code)
    m = re.search(r",\s*([A-Z]{2})(?:\s+\d{5}(?:-\d{4})?)?\s*$", t)
    if m and m[1] in STATES:
        return Reading(m[1], m[1])
    raise CannotRead(f"'{text}' is not a US state")


def read_value(type_: str, raw: object) -> Reading:
    """Turn a cell value or a quoted string into a typed value, or raise CannotRead."""
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        raise CannotRead("blank")
    text = clean(raw)
    is_number = isinstance(raw, (int, float)) and not isinstance(raw, bool)
    if type_ == "text":
        return Reading(text, text)
    if type_ == "money":
        if is_number:
            return Reading(number(raw), money(number(raw)))
        return _only(_all_money(text), "amount", text)
    if type_ == "date":
        if isinstance(raw, (date, datetime)):
            d = raw.date() if isinstance(raw, datetime) else raw
            return Reading(d.isoformat(), show_date(d))
        found = _all_dates(text)
        if not found and _NO_YEAR.search(text):
            raise CannotRead(f"'{text}' has no year, so it is not a full date")
        return _only(found, "date", text)
    if type_ == "year":
        years = {int(y) for y in re.findall(r"(?<!\d)(1[6-9]\d{2}|20\d{2})(?!\d)", text)}
        if len(years) != 1:
            raise CannotRead(f"'{text}' is not a single year")
        y = years.pop()
        return Reading(y, str(y))
    if type_ == "int":
        if is_number and float(raw).is_integer():
            return Reading(int(raw), f"{int(raw):,}")
        nums = {int(n.replace(",", "")) for n in re.findall(r"(?<![\d.,])\d{1,3}(?:,\d{3})+(?!\d)|(?<![\d.,])\d+(?![\d.,]*\d)", text)}
        if not nums:
            nums = {_WORD_NUMBERS[w] for w in re.findall(r"[a-z]+", text.lower()) if w in _WORD_NUMBERS}
        if len(nums) != 1:
            raise CannotRead(f"'{text}' is not a single whole number")
        n = nums.pop()
        return Reading(n, f"{n:,}")
    if type_ == "state":
        return _state(text)
    if type_ == "construction":
        return _construction(text)
    if type_ == "yesno":
        return _yesno(text)
    if type_ == "coverage":
        return _coverage(text)
    raise ValueError(f"unknown type {type_}")


def same_value_in(kind: str, quote: str, value_text: str) -> str | None:
    """The document's own wording for a value given in another form, such as 8150000 for "$8,150,000"."""
    if kind == "money":
        pattern, read = _MONEY, _all_money
    elif kind == "date":
        pattern, read = None, _all_dates
    else:
        return None
    try:
        wanted = _only(read(clean(value_text)), kind, value_text).value
    except CannotRead:
        return None
    if pattern is None:
        words = clean(quote).split(" ")
        spans = [" ".join(words[i:i + n]) for n in (1, 3) for i in range(len(words) - n + 1)]
    else:
        spans = [m[0].strip() for m in pattern.finditer(clean(quote))]
    return next((s for s in spans if [r.value for r in read(s)] == [wanted]), None)


def same_name(a: str, b: str) -> bool:
    """Company names match if they differ only in case, punctuation or legal suffix."""
    def key(s: str) -> str:
        s = re.sub(r"[^a-z0-9 ]", " ", clean(s).lower().replace(".", ""))
        return " ".join(w for w in s.split() if w not in {"inc", "llc", "ltd", "corp", "corporation", "company", "co", "incorporated", "limited", "the", "lp", "llp"})
    return key(a) == key(b)


_STREET_WORDS = {"street": "st", "avenue": "ave", "av": "ave", "road": "rd", "boulevard": "blvd", "drive": "dr", "parkway": "pkwy", "highway": "hwy", "lane": "ln", "court": "ct",
                 "place": "pl", "circle": "cir", "terrace": "ter", "square": "sq", "north": "n", "south": "s", "east": "e", "west": "w"}


def same_place(a: tuple[str | None, str | None], b: tuple[str | None, str | None]) -> bool:
    """Whether two (address, city) pairs mean one location, such as "915 Matzinger Rd." and "915 Matzinger Road, Toledo"."""
    (street_a, city_a), (street_b, city_b) = _street_and_city(*a), _street_and_city(*b)
    return bool(street_a) and street_a == street_b and (not city_a or not city_b or city_a == city_b)


def _street_and_city(address: str | None, city: str | None) -> tuple[str, str]:
    parts = [p.strip() for p in clean(address or "").lower().split(",")]
    units = [p for p in parts[1:] if re.match(r"(?:suite|ste|unit|bldg|building|floor|#)\b", p)]
    street = " ".join(_STREET_WORDS.get(w, w) for w in re.findall(r"[a-z0-9]+", " ".join([parts[0], *units])))
    town = city or next((p for p in parts[1:] if p and p not in units and not re.search(r"\d", p)), "")
    return street, clean(town).strip().lower()
