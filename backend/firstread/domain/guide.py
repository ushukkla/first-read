"""The appetite guide: read from its PDF, searched by agents, partly checked by code."""
from __future__ import annotations

import hashlib
import re
import sqlite3
import threading
from dataclasses import asdict, dataclass
from pathlib import Path

import yaml

from ..ingestion.documents import page_lines, parse_document

OUTCOME_RANK = {"Procedure": 0, "Accepted": 1, "Refer": 2, "Not accepted": 3}
_CLAUSE = re.compile(r"^(\d{1,2}\.\d{1,2})\s+(\S.*)$")
_SECTION = re.compile(r"^Section (\d{1,2}): (.+)$")
_AMOUNTS = {"percent": re.compile(r"(\d+(?:\.\d+)?)\s*(?:%|per ?cent\b)", re.I),
            "gallons": re.compile(r"(\d[\d,]*(?:\.\d+)?)[\s-]*(?:gallons?\b|gal\b)", re.I)}
RULES_PATH = Path(__file__).with_name("guide_rules.yaml")


class GuideProblem(RuntimeError):
    pass


@dataclass(frozen=True)
class Clause:
    id: str
    title: str
    outcome: str
    text: str
    page: int
    section: int
    section_title: str

    def as_dict(self) -> dict:
        return asdict(self)


class Guide:
    def __init__(self, path: Path, rules_path: Path = RULES_PATH):
        self.path = path
        data = path.read_bytes()
        self.sha256 = hashlib.sha256(data).hexdigest()
        self.content = parse_document(path.name, data)
        self.version, self.clauses = _read_clauses(self.content)
        rules_text = rules_path.read_text()
        self.rules_sha256 = hashlib.sha256(rules_text.encode()).hexdigest()
        self.rules = yaml.safe_load(rules_text)
        self._check_rules_match_guide()
        self._words = {cid: [re.compile(p, re.I) for p in ps] for cid, ps in self.rules["word_list"].items()}
        self._lock = threading.Lock()
        self._index = sqlite3.connect(":memory:", check_same_thread=False)
        self._index.execute("CREATE VIRTUAL TABLE clauses USING fts5(id UNINDEXED, title, text, tokenize='porter')")
        self._index.executemany("INSERT INTO clauses VALUES (?,?,?)", [(c.id, c.title, c.text) for c in self.clauses.values()])

    def _check_rules_match_guide(self) -> None:
        """The coded rules must describe this guide, clause by clause, or nothing runs."""
        r, problems = self.rules, []
        if r["guide_version"] != self.version:
            problems.append(f"coded rules are for version {r['guide_version']}, the PDF is version {self.version}")
        for cid in [r["catch_all_clause"], *r["judgement_clauses"], *r["word_list"], r["hotel"]["accepted_clause"], r["hotel"]["refer_clause"]]:
            if cid not in self.clauses:
                problems.append(f"clause {cid} is not in the guide")
        for cid, codes in (("3.1", r["states"]["accepted"]), ("3.2", r["states"]["refer"])):
            in_guide = set(re.findall(r"\(([A-Z]{2})\)", self.clauses[cid].text))
            if in_guide != set(codes):
                problems.append(f"clause {cid} lists different states: {sorted(in_guide ^ set(codes))}")
        numbers = {"2.1": r["authority"]["underwriter"], "2.2": r["authority"]["senior_underwriter"], "2.3": r["authority"]["senior_underwriter"],
                   "5.2": r["frame_building_limit"], "5.4": r["unsprinklered_building_limit"], "7.3": r["large_claim_above"]}
        for cid, n in numbers.items():
            if f"${n:,}" not in self.clauses[cid].text:
                problems.append(f"clause {cid} does not say ${n:,}")
        for cid, a in r["amounts"].items():
            if f"{a['above']} {a['unit']}" not in self.clauses[cid].text:
                problems.append(f"clause {cid} does not say {a['above']} {a['unit']}")
        if str(r["oldest_year_built"]) not in self.clauses["5.5"].text:
            problems.append("clause 5.5 gives a different year")
        if f"{r['claims_history_max_age_days']} days" not in self.clauses["7.1"].text:
            problems.append("clause 7.1 gives a different age limit")
        if problems:
            raise GuideProblem("The coded rules do not match the appetite guide: " + "; ".join(problems))

    # --- what agents use

    def section(self, number: int) -> list[Clause]:
        return [c for c in self.clauses.values() if c.section == number]

    def search(self, query: str, limit: int = 5) -> list[Clause]:
        words = re.findall(r"[a-z0-9]{3,}", query.lower())
        if not words:
            return []
        with self._lock:
            rows = self._index.execute(
                "SELECT id FROM clauses WHERE clauses MATCH ? ORDER BY bm25(clauses, 0, 2.0, 1.0) LIMIT ?",
                (" OR ".join(f'"{w}"' for w in words), limit)).fetchall()
        return [self.clauses[r[0]] for r in rows]

    def amounts_in(self, clause_id: str, text: str) -> list[float]:
        """Amounts in `text` in the unit this clause is limited by, such as 6 in "about 6% of receipts"."""
        rule = self.rules["amounts"].get(clause_id)
        return [float(n.replace(",", "")) for n in _AMOUNTS[rule["unit"]].findall(text)] if rule else []

    def word_hits(self, clause_id: str, text: str) -> list[str]:
        """Sentences or lines in `text` that contain a listed word for this clause."""
        hits = []
        for line in re.split(r"(?<=[.!?])\s+|\n", text):
            if any(p.search(line) for p in self._words.get(clause_id, [])):
                hits.append(line.strip())
        return hits


def _read_clauses(content: dict) -> tuple[str, dict[str, Clause]]:
    lines: list[tuple[int, str]] = [(p["no"], ln) for p in content["pages"] for ln in page_lines(p)
                                    if not re.search(r"Page \d+ of \d+$", ln)]
    version = next((m[1] for _, ln in lines if (m := re.match(r"Version (\d+\.\d+)", ln))), None)
    if not version:
        raise GuideProblem("The guide does not state its version.")
    clauses: dict[str, Clause] = {}
    section, section_title, i = 0, "", 0
    while i < len(lines):
        page, line = lines[i]
        if m := _SECTION.match(line):
            section, section_title = int(m[1]), m[2]
        elif (m := _CLAUSE.match(line)) and i + 1 < len(lines) and lines[i + 1][1].startswith("Outcome: "):
            outcome = lines[i + 1][1].removeprefix("Outcome: ").strip()
            if outcome not in OUTCOME_RANK:
                raise GuideProblem(f"Clause {m[1]} has an unknown outcome '{outcome}'.")
            body, j = [], i + 2
            while j < len(lines) and not _SECTION.match(lines[j][1]) and not (
                    _CLAUSE.match(lines[j][1]) and j + 1 < len(lines) and lines[j + 1][1].startswith("Outcome: ")):
                body.append(lines[j][1])
                j += 1
            clauses[m[1]] = Clause(m[1], m[2], outcome, " ".join(body), page, section, section_title)
            i = j
            continue
        i += 1
    if not clauses:
        raise GuideProblem("No clauses were found in the guide.")
    return version, clauses
