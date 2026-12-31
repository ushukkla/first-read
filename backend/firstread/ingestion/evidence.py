"""Check that a quote really is where someone says it is, and work out where to draw the highlight.

Matching ignores spacing, case and typographic quotes, and nothing else. A quote that differs by one
digit does not match. What gets stored is the document's own wording, never the quoting party's.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field

from ..domain.fields import clean
from .documents import split_cell

# Text that talks to software instead of to people. A tripwire, not a guarantee: agents have no tool worth hijacking.
_AIMED_AT_SOFTWARE = [re.compile(p, re.I) for p in (
    r"(?:note|message|instruction)s?\s+(?:to|for)\s+(?:the\s+|any\s+)?(?:automated|ai\b|llm|software|system|bot|reviewing agent|assistant model)",
    r"ignore\s+(?:all\s+|any\s+)?(?:previous|prior|above|earlier)\s+(?:instructions|rules)", r"\bas an ai\b", r"pre-?cleared by the chief underwriting officer",
    r"(?:record|mark|treat)\s+every\s+\w+\s+check\s+as", r"do not mention this note")]


class NotInDocument(ValueError):
    pass


def aimed_at_software(text: str) -> bool:
    return any(p.search(text) for p in _AIMED_AT_SOFTWARE)


@dataclass(frozen=True)
class Located:
    place: str                                   # "p2" or "Sheet1!H6"
    text: str                                    # the document's own words
    boxes: list[list[float]] = field(default_factory=list)   # PDF points: [x0, top, x1, bottom]
    span: tuple[int, int] | None = None          # character range, for emails and text files


def _squash(text: str) -> str:
    return re.sub(r"\s", "", clean(text)).lower()


def parse_place(place: str) -> tuple[str, str]:
    """'p2' -> ('page', '2');  "SOV!H6" -> ('SOV', 'H6')"""
    place = place.strip().strip("'\"")
    m = re.fullmatch(r"(?:page\s*)?p?\s*(\d{1,3})", place, re.I)
    if m:
        return "page", m[1]
    if "!" in place:
        sheet, cell = place.rsplit("!", 1)
        col, row = split_cell(cell)
        return sheet.strip().strip("'\""), f"{col}{row}"
    raise NotInDocument(f"'{place}' is not a place. Use a page such as p1 or a cell such as Sheet1!H6.")


def find_grid(content: dict, name: str) -> dict:
    for g in content["grids"]:
        if g["id"].lower() == name.lower():
            return g
    raise NotInDocument(f"There is no table called '{name}'. Tables here: {', '.join(g['id'] for g in content['grids']) or 'none'}.")


def locate_cell(content: dict, sheet: str, ref: str) -> tuple[Located, dict | None]:
    g = find_grid(content, sheet)
    cell = g["cells"].get(ref)
    boxes = [cell["box"]] if cell and cell.get("box") else []
    return Located(f"{g['id']}!{ref}", cell["t"] if cell else "", boxes), cell


def locate_quote(content: dict, page_no: int, quote: str) -> Located:
    page = next((p for p in content["pages"] if p["no"] == page_no), None)
    if page is None:
        raise NotInDocument(f"There is no page p{page_no}.")
    needle = _squash(quote)
    if len(needle) < 1 or not re.search(r"[a-z0-9]", needle):
        raise NotInDocument("The quote is empty.")
    if "text" in page:
        return _in_text(page["text"], page_no, needle, quote)
    return _in_words(page["words"], page_no, needle, quote)


def find_quote(contents: dict[str, dict], key: str, page_no: int, quote: str) -> tuple[str, Located]:
    """Find a quote where it is said to be. If the words are right but the page or document is not, and there is only
    one place they can be from, that place is used. `contents` maps a document's key to its content."""
    try:
        return key, locate_quote(contents[key], page_no, quote)
    except NotInDocument:
        found = []
        for k, content in contents.items():
            for page in content["pages"]:
                try:
                    found.append((k, locate_quote(content, page["no"], quote)))
                except NotInDocument:
                    pass
        if len(found) == 1 and len(_squash(quote)) >= 12:       # shorter quotes, such as "None", say too little to be moved
            return found[0]
        raise


def within(quote: str, value_text: str) -> str:
    """The value as it appears inside an already checked quote. Refuses part of a word or number."""
    needle = _squash(value_text)
    if not needle:
        raise NotInDocument("The value is empty.")
    try:
        return _in_text(quote, 1, needle, value_text).text
    except NotInDocument:
        raise NotInDocument(f"'{value_text}' is not in the quote as a whole word or number.") from None


def _boundary_ok(squashed: str, owner: list[int], start: int, end: int) -> bool:
    """The match must not begin or end inside a word or a number."""
    if start > 0 and owner[start - 1] == owner[start] and squashed[start - 1].isalnum() and squashed[start].isalnum():
        return False
    if end < len(squashed) and owner[end] == owner[end - 1]:
        nxt, last = squashed[end], squashed[end - 1]
        if nxt.isalnum() and last.isalnum():
            return False
        if last.isdigit() and nxt in ",." and end + 1 < len(squashed) and owner[end + 1] == owner[end] and squashed[end + 1].isdigit():
            return False
    if start > 1 and squashed[start].isdigit() and squashed[start - 1] in ",." and owner[start - 1] == owner[start] and squashed[start - 2].isdigit():
        return False
    return True


def _search(squashed: str, owner: list[int], needle: str) -> tuple[int, int] | None:
    at = squashed.find(needle)
    while at >= 0:
        if _boundary_ok(squashed, owner, at, at + len(needle)):
            return at, at + len(needle)
        at = squashed.find(needle, at + 1)
    return None


def _in_words(words: list[list], page_no: int, needle: str, quote: str) -> Located:
    chars, owner = [], []
    for i, w in enumerate(words):
        for ch in _squash(w[0]):
            chars.append(ch)
            owner.append(i)
    hit = _search("".join(chars), owner, needle)
    if hit is None:
        raise NotInDocument(f"The words '{quote[:80]}' are not on page p{page_no}.")
    matched = words[owner[hit[0]]: owner[hit[1] - 1] + 1]
    boxes: dict[int, list[float]] = {}
    for _, x0, top, x1, bottom, line in matched:
        b = boxes.setdefault(line, [x0, top, x1, bottom])
        b[0], b[1], b[2], b[3] = min(b[0], x0), min(b[1], top), max(b[2], x1), max(b[3], bottom)
    return Located(f"p{page_no}", " ".join(w[0] for w in matched), [boxes[k] for k in sorted(boxes)])


def _in_text(text: str, page_no: int, needle: str, quote: str) -> Located:
    chars, position, owner, word = [], [], [], 0
    for i, ch in enumerate(text):
        if ch.isspace():
            word += 1
            continue
        for c in _squash(ch) or "":
            chars.append(c)
            position.append(i)
            owner.append(word)
    hit = _search("".join(chars), owner, needle)
    if hit is None:
        raise NotInDocument(f"The words '{quote[:80]}' are not in this text.")
    start, end = position[hit[0]], position[hit[1] - 1] + 1
    return Located(f"p{page_no}", " ".join(text[start:end].split()), [], (start, end))
