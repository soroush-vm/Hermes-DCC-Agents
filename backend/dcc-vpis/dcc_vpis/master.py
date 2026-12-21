"""Reads the master Excel (sheet VPIS of "921- Andimeshk Report") and keeps the planned changes.

Layout of the sheet, found from the header texts (not from fixed letters):
    No. | DOCUMENT NO. | DOCUMENT TITLE | DISCIPLINE | PLANNED ISSUE DATE (FIRST/FINAL)
    | P.O.I (PSM) FINAL / FIRST ISSUE | Weight Factor | Class | (B-rev) | Doc. Rev. | DTA~PSM | ST.
    then one block of five columns per round trip:
    DTA. TR | Date | PSM-COMMENTS | Date | ST.
The column with no header just left of "Doc. Rev." holds B revisions (B0, B2, ...).
Column A (no header) holds the person responsible for the document.
Dates are Jalali numbers, e.g. 14031214.
"""

from __future__ import annotations

import io
import re
from dataclasses import dataclass, field

import openpyxl

from . import naming
from .xlsx_patch import col_letter

HEADERS = {
    "no.": "no",
    "documentno.": "doc_no",
    "documentno": "doc_no",
    "documenttitle": "title",
    "discipline": "discipline",
    "weightfactor": "weight",
    "class": "class",
    "doc.rev.": "rev",
    "doc.rev": "rev",
    "dta~psm": "direction",
}

LABELS_FA = {
    "responsible": "مسئول (ستون A)",
    "no": "No.",
    "doc_no": "DOCUMENT NO.",
    "title": "DOCUMENT TITLE",
    "discipline": "DISCIPLINE",
    "planned_first": "PLANNED ISSUE DATE (FIRST)",
    "planned_final": "PLANNED ISSUE DATE (FINAL)",
    "poi_final": "P.O.I (PSM) FINAL ISSUE",
    "poi_first": "P.O.I (PSM) FIRST ISSUE",
    "weight": "Weight Factor",
    "class": "Class",
    "b_rev": "B Rev.",
    "rev": "Doc. Rev.",
    "direction": "DTA~PSM",
    "status": "ST.",
    "tr": "DTA. TR",
    "tr_date": "Date",
    "comment": "PSM-COMMENTS",
    "comment_date": "Date",
    "code": "ST.",
}


def _key(v) -> str:
    return re.sub(r"\s+", "", str(v or "")).lower()


def _empty(v) -> bool:
    return v is None or (isinstance(v, str) and not v.strip())


@dataclass
class Cycle:
    tr: int
    tr_date: int
    comment: int
    comment_date: int
    code: int


@dataclass
class Layout:
    header_row: int
    cols: dict[str, int] = field(default_factory=dict)
    cycles: list[Cycle] = field(default_factory=list)


def find_layout(ws) -> Layout | None:
    for r in range(1, 20):
        keys = {c: _key(ws.cell(r, c).value) for c in range(1, ws.max_column + 1)}
        if not any(k in ("documentno.", "documentno") for k in keys.values()):
            continue
        lay = Layout(header_row=r)
        c = 1
        while c <= ws.max_column:
            k = keys.get(c, "")
            if k == "dta.tr" and c + 4 <= ws.max_column:
                lay.cycles.append(Cycle(c, c + 1, c + 2, c + 3, c + 4))
                c += 5
                continue
            if not lay.cycles:
                if k in HEADERS and HEADERS[k] not in lay.cols:
                    lay.cols[HEADERS[k]] = c
                elif k.startswith("plannedissuedate(first)"):
                    lay.cols["planned_first"] = c
                elif k.startswith("plannedissuedate(final)"):
                    lay.cols["planned_final"] = c
                elif k.startswith("p.o.i(psm)") and "final" in k:
                    lay.cols["poi_final"] = c
                elif k.startswith("p.o.i(psm)") and "first" in k:
                    lay.cols["poi_first"] = c
                elif k == "st." and "status" not in lay.cols:
                    lay.cols["status"] = c
            c += 1
        rev = lay.cols.get("rev")
        if rev and rev > 1 and not keys.get(rev - 1):
            lay.cols["b_rev"] = rev - 1
        return lay
    return None


class Master:
    """Values of the VPIS sheet plus an overlay of planned changes."""

    def __init__(self, data: bytes, sheet: str):
        wb = openpyxl.load_workbook(io.BytesIO(data), data_only=True)
        if sheet not in wb.sheetnames:
            raise ValueError(f"در اکسل جامع شیت «{sheet}» نیست.")
        ws = wb[sheet]
        self.sheet = sheet
        self.layout = find_layout(ws)
        if self.layout is None:
            raise ValueError(f"در شیت {sheet} سرستون DOCUMENT NO. پیدا نشد.")
        self.max_row = ws.max_row
        self.max_col = ws.max_column
        self.cells: dict[tuple[int, int], object] = {}
        for row in ws.iter_rows(min_row=self.layout.header_row + 1):
            for c in row:
                if not _empty(c.value):
                    self.cells[(c.row, c.column)] = c.value
        self.changes: dict[tuple[int, int], object] = {}
        self.doc_rows: dict[str, int] = {}
        doc_col = self.layout.cols["doc_no"]
        for (r, c), v in self.cells.items():
            if c == doc_col and isinstance(v, str):
                self.doc_rows.setdefault(v.strip().upper(), r)

    # ---- reading -------------------------------------------------------------
    def get(self, row: int, col: int | None):
        if col is None:
            return None
        if (row, col) in self.changes:
            return self.changes[(row, col)]
        return self.cells.get((row, col))

    def col(self, name: str) -> int | None:
        return self.layout.cols.get(name)

    def value(self, row: int, name: str):
        return self.get(row, self.col(name))

    def find_row(self, doc_no: str) -> int | None:
        return self.doc_rows.get(doc_no.strip().upper())

    def recorded_trs(self) -> set[str]:
        found = set()
        cols = {x for cy in self.layout.cycles for x in (cy.tr, cy.comment)}
        for (r, c), v in self.cells.items():
            if c in cols and isinstance(v, str):
                for m in naming.TR_ANY_RE.findall(v):
                    found.add(naming.normalize_tr(m))
        return found

    def last_used_cycle(self, row: int) -> int:
        last = -1
        for i, cy in enumerate(self.layout.cycles):
            if any(not _empty(self.get(row, x)) for x in (cy.tr, cy.tr_date, cy.comment, cy.comment_date, cy.code)):
                last = i
        return last

    def open_cycle(self, row: int) -> int | None:
        """The latest round trip that was sent and has no PSM answer yet."""
        for i in range(self.last_used_cycle(row), -1, -1):
            cy = self.layout.cycles[i]
            if not _empty(self.get(row, cy.tr)) and _empty(self.get(row, cy.comment)):
                return i
        return None

    def row_is_empty(self, row: int) -> bool:
        return all(_empty(self.get(row, c)) for c in range(1, self.max_col + 1))

    def free_row(self) -> int:
        """Row for a new VP document: the first empty row after the last VP document
        (the sheet keeps empty rows before the TQ list), else a new row at the end."""
        doc_col = self.col("doc_no")
        vp_rows = [r for doc, r in self.doc_rows.items() if naming.DOC_RE.fullmatch(doc)]
        start = (max(vp_rows) if vp_rows else self.layout.header_row) + 1
        if start <= self.max_row and self.row_is_empty(start):
            return start
        r = self.max_row + 1
        while not self.row_is_empty(r) or any(rr == r for (rr, cc) in self.changes if cc == doc_col):
            r += 1
        return r

    def row_summary(self, row: int) -> dict:
        out = {"row": row}
        for name in ("doc_no", "title", "discipline", "class", "poi_first", "poi_final", "b_rev", "rev",
                     "direction", "status"):
            if self.col(name):
                out[name] = self.value(row, name)
        out["responsible"] = self.get(row, 1)
        trips = []
        for cy in self.layout.cycles:
            vals = [self.get(row, x) for x in (cy.tr, cy.tr_date, cy.comment, cy.comment_date, cy.code)]
            if any(not _empty(v) for v in vals):
                trips.append(dict(zip(("dta_tr", "date", "psm_comments", "comment_date", "code"), vals)))
        out["round_trips"] = trips
        return out

    # ---- planning ------------------------------------------------------------
    def set(self, row: int, col: int | None, value, log: list, name: str) -> None:
        if col is None:
            return
        old = self.get(row, col)
        if (old if not _empty(old) else None) == (value if not _empty(value) else None):
            return
        self.changes[(row, col)] = value
        if name == "doc_no" and isinstance(value, str):
            self.doc_rows[value.strip().upper()] = row
        log.append({"row": row, "col": col, "ref": f"{col_letter(col)}{row}",
                    "field": LABELS_FA.get(name, name), "old": old, "new": value})

    def fill_if_empty(self, row: int, name: str, value, log: list) -> None:
        if _empty(value) or not self.col(name):
            return
        if _empty(self.value(row, name)):
            self.set(row, self.col(name), value, log, name)
