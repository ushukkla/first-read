"""Turn an attachment into text, table cells and positions, or say plainly why it cannot be read.

The result ("content") is JSON-ready and is the only view of a document that agents, evidence checks
and the source viewer share. What the agent sees is exactly what a quote is checked against.

    {"kind": "pdf",  "pages": [{"no", "width", "height", "words": [[text, x0, top, x1, bottom, line]]}],
                     "grids": [grid]}
    {"kind": "xlsx", "pages": [], "grids": [grid]}
    {"kind": "text", "pages": [{"no": 1, "text": "..."}], "grids": []}

    grid = {"id", "name", "page", "hidden", "cells": {"H6": {"t": shown text, "v": raw value, "f": formula, "box": [...]}}}
"""
from __future__ import annotations

import io
import re
import zipfile
from datetime import date, datetime
from typing import Any

import pdfplumber
from openpyxl import load_workbook
from openpyxl.utils import get_column_letter

MAX_BYTES = 20 * 1024 * 1024
MAX_PAGES, MAX_SHEETS, MAX_ROWS, MAX_COLS = 40, 20, 400, 40
OLE_MAGIC = bytes.fromhex("D0CF11E0A1B11AE1")


class Unreadable(Exception):
    def __init__(self, problem: str, detail: str):
        super().__init__(detail)
        self.problem, self.detail = problem, detail


def parse_document(filename: str, data: bytes) -> dict[str, Any]:
    if len(data) > MAX_BYTES:
        raise Unreadable("too_large", f"The file is {len(data) / 1e6:.0f} MB. The limit is {MAX_BYTES // 1024 // 1024} MB.")
    if not data:
        raise Unreadable("empty", "The file is empty.")
    ext = filename.lower().rsplit(".", 1)[-1]
    if ext == "pdf" or data[:5] == b"%PDF-":
        return _pdf(data)
    if ext in ("xlsx", "xlsm"):
        return _xlsx(data)
    if ext in ("txt", "md"):
        return text_content(data.decode("utf-8", "replace"))
    raise Unreadable("unsupported_type", f"'.{ext}' files are not read. PDF, XLSX and plain text are.")


def text_content(text: str) -> dict[str, Any]:
    return {"kind": "text", "pages": [{"no": 1, "text": text}], "grids": []}


# --------------------------------------------------------------------- PDF


def _pdf(data: bytes) -> dict[str, Any]:
    try:
        pdf = pdfplumber.open(io.BytesIO(data))
        n = len(pdf.pages)
    except Exception as e:  # pdfplumber raises many types for damaged and locked files
        if "password" in repr(e).lower() or "encrypt" in repr(e).lower():
            raise Unreadable("locked", "The PDF is password-protected.") from None
        raise Unreadable("damaged", "The PDF is damaged and cannot be opened.") from None
    with pdf:
        if n == 0:
            raise Unreadable("damaged", "The PDF has no readable pages.")
        if n > MAX_PAGES:
            raise Unreadable("too_large", f"The PDF has {n} pages. The limit is {MAX_PAGES}.")
        pages, grids, total_words = [], [], 0
        try:
            for no, page in enumerate(pdf.pages, start=1):
                words = _words(page)
                total_words += len(words)
                pages.append({"no": no, "width": float(page.width), "height": float(page.height), "words": words})
                for t, table in enumerate(page.find_tables(), start=1):
                    grid = _pdf_grid(page, table, f"p{no}t{t}", no)
                    if grid:
                        grids.append(grid)
        except Exception:
            raise Unreadable("damaged", "The PDF opened but its pages could not be read.") from None
        if total_words < 5 * n:
            raise Unreadable("no_text", "The PDF is a scan: a picture of a page with no text in it. This version does not read scans.")
    return {"kind": "pdf", "pages": pages, "grids": grids}


def _words(page) -> list[list]:
    raw = page.extract_words(x_tolerance=1.5, y_tolerance=2)
    raw.sort(key=lambda w: (round(w["top"]), w["x0"]))
    lines: list[list[dict]] = []
    for w in raw:
        if lines and abs(w["top"] - lines[-1][0]["top"]) <= 3:
            lines[-1].append(w)
        else:
            lines.append([w])
    out = []
    for i, line in enumerate(lines):
        for w in sorted(line, key=lambda w: w["x0"]):
            out.append([w["text"], round(w["x0"], 1), round(w["top"], 1), round(w["x1"], 1), round(w["bottom"], 1), i])
    return out


def _pdf_grid(page, table, grid_id: str, page_no: int) -> dict | None:
    """Ruled tables with three or more columns become grids. Two-column label/value boxes stay as text."""
    rows = table.rows
    if not rows or max(len(r.cells) for r in rows) < 3 or len(rows) < 2:
        return None
    cells = {}
    for r, row in enumerate(rows, start=1):
        for c, box in enumerate(row.cells, start=1):
            if box is None:
                continue
            text = " ".join((page.crop(box).extract_text(x_tolerance=1.5) or "").split())
            cells[f"{get_column_letter(c)}{r}"] = {"t": text, "v": text, "f": None, "box": [round(float(x), 1) for x in box]}
    return {"id": grid_id, "name": f"Table {grid_id[-1]} on page {page_no}", "page": page_no, "hidden": False, "cells": cells}


# -------------------------------------------------------------------- XLSX


def _xlsx(data: bytes) -> dict[str, Any]:
    if data[:8] == OLE_MAGIC:
        raise Unreadable("locked", "The workbook is password-protected.")
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            if sum(i.file_size for i in z.infolist()) > 200 * 1024 * 1024:
                raise Unreadable("too_large", "The workbook expands to an unsafe size.")
        values = load_workbook(io.BytesIO(data), data_only=True)
        formulas = load_workbook(io.BytesIO(data), data_only=False)
    except Unreadable:
        raise
    except Exception:
        raise Unreadable("damaged", "The workbook is damaged and cannot be opened.") from None
    if len(values.worksheets) > MAX_SHEETS:
        raise Unreadable("too_large", f"The workbook has {len(values.worksheets)} sheets. The limit is {MAX_SHEETS}.")
    grids = []
    for ws, wf in zip(values.worksheets, formulas.worksheets):
        if ws.max_row > MAX_ROWS or ws.max_column > MAX_COLS:
            raise Unreadable("too_large", f"Sheet '{ws.title}' is larger than {MAX_ROWS} rows by {MAX_COLS} columns.")
        cells, hidden = {}, []
        for row in ws.iter_rows():
            for cell in row:
                formula = wf[cell.coordinate].value
                formula = formula if isinstance(formula, str) and formula.startswith("=") else None
                if cell.value is None and formula is None:
                    continue
                cells[cell.coordinate] = {"t": _shown(cell), "v": _raw(cell.value), "f": formula}
            if row and ws.row_dimensions[row[0].row].hidden:
                hidden.append(f"row {row[0].row}")
        hidden += [f"column {k}" for k, d in ws.column_dimensions.items() if d.hidden]
        if cells:
            grids.append({"id": ws.title, "name": ws.title, "page": None, "hidden": ws.sheet_state != "visible",
                          "hidden_parts": hidden, "cells": cells})
    if not grids:
        raise Unreadable("empty", "The workbook has no filled cells.")
    return {"kind": "xlsx", "pages": [], "grids": grids}


def _raw(v: Any) -> Any:
    return v.date().isoformat() if isinstance(v, datetime) else v.isoformat() if isinstance(v, date) else v


def _shown(cell) -> str:
    v = cell.value
    if v is None:
        return ""
    if isinstance(v, (datetime, date)):
        return f"{v:%m/%d/%Y}"
    if isinstance(v, bool):
        return "TRUE" if v else "FALSE"
    if isinstance(v, (int, float)):
        fmt = cell.number_format or ""
        whole = float(v).is_integer()
        if "$" in fmt:
            return f"${v:,.0f}" if whole else f"${v:,.2f}"
        if "," in fmt:
            return f"{v:,.0f}" if whole else f"{v:,.2f}"
        return str(int(v)) if whole else str(v)
    return str(v)


# ---------------------------------------------------------------- helpers

_CELL = re.compile(r"^([A-Z]{1,2})(\d{1,4})$")


def split_cell(ref: str) -> tuple[str, int]:
    m = _CELL.match(ref.strip().upper().replace("$", ""))
    if not m:
        raise ValueError(f"'{ref}' is not a cell")
    return m[1], int(m[2])


def column_index(letter: str) -> int:
    n = 0
    for ch in letter:
        n = n * 26 + ord(ch) - 64
    return n


def grid_rows(grid: dict) -> dict[int, dict[str, dict]]:
    """Cells grouped by row number, then column letter, both in order."""
    rows: dict[int, dict[str, dict]] = {}
    for ref, cell in grid["cells"].items():
        col, row = split_cell(ref)
        rows.setdefault(row, {})[col] = cell
    return {r: dict(sorted(rows[r].items(), key=lambda kv: column_index(kv[0]))) for r in sorted(rows)}


def page_lines(page: dict) -> list[str]:
    if "text" in page:
        return page["text"].split("\n")
    lines: dict[int, list[str]] = {}
    for text, *_box, line in page["words"]:
        lines.setdefault(line, []).append(text)
    return [" ".join(w) for _, w in sorted(lines.items())]


def full_text(content: dict | None) -> str:
    if not content:
        return ""
    parts = ["\n".join(page_lines(p)) for p in content["pages"]]
    if content["kind"] == "xlsx":
        parts += [" ".join(c["t"] for c in g["cells"].values()) for g in content["grids"]]
    return "\n".join(parts)


def _without_tables(page: dict, grids: list[dict]) -> dict:
    """Page words that are not inside a table shown separately, so nothing is given twice."""
    if "text" in page or not grids:
        return page
    boxes = []
    for g in grids:
        cells = [c["box"] for c in g["cells"].values()]
        boxes.append((min(b[0] for b in cells), min(b[1] for b in cells), max(b[2] for b in cells), max(b[3] for b in cells)))
    inside = lambda w: any(x0 <= (w[1] + w[3]) / 2 <= x1 and top <= (w[2] + w[4]) / 2 <= bottom for x0, top, x1, bottom in boxes)
    return {**page, "words": [w for w in page["words"] if not inside(w)]}


def for_agent(content: dict) -> str:
    """The document as an agent reads it: page text, then every table with row numbers and column letters."""
    out = []
    for p in content["pages"]:
        out.append(f"[page p{p['no']}]")
        out += page_lines(_without_tables(p, [g for g in content["grids"] if g["page"] == p["no"]]))
    for g in content["grids"]:
        where = f"on page p{g['page']}" if g["page"] else "sheet"
        out.append(f"\n[table {g['id']!r}, {where}{', HIDDEN sheet' if g['hidden'] else ''}]")
        for r, cols in grid_rows(g).items():
            cells = " | ".join(f"{c}: {cell['t']}" + (f" {{{cell['f']}}}" if cell["f"] else "") for c, cell in cols.items() if cell["t"] or cell["f"])
            if cells:
                out.append(f"row {r} | {cells}")
    return "\n".join(out)
