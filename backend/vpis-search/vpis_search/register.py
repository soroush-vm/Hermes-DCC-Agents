"""Turns the VPIS sheet into a list of documents. Used by search.py and check.py.

Columns are found from the header texts, not from letters:
    No. | DOCUMENT NO. | DOCUMENT TITLE | DISCIPLINE | PLANNED ISSUE DATE (FIRST/FINAL)
    | P.O.I (PSM) FINAL/FIRST | Weight Factor | Class | Doc. Rev. | DTA~PSM | ST.
    then one block of five columns per round trip:
    DTA. TR | Date | PSM-COMMENTS | Date | ST.
Three columns have no header: A = responsible person, the one left of Doc. Rev. = B revisions,
and one between Class and Doc. Rev. that may say VOID.
"""

from __future__ import annotations

import io
import re
from dataclasses import dataclass, field

import openpyxl
from openpyxl.utils import get_column_letter

from . import jalali

HEADERS = {
    "no.": "no", "documentno.": "doc_no", "documentno": "doc_no", "documenttitle": "title",
    "discipline": "discipline", "weightfactor": "weight", "class": "class",
    "doc.rev.": "rev", "doc.rev": "rev", "dta~psm": "holder", "st.": "status",
    "plannedissuedate(first)": "planned_first", "plannedissuedate(final)": "planned_final",
    "p.o.i(psm)finalissue": "poi_final", "p.o.i(psm)firstissue": "poi_first",
}
TRIP = ["tr", "date", "answer", "answer_date", "code"]

STATES = {
    "with_psm": "دست کارفرما",
    "with_dta": "دست ما",
    "approved": "تأیید (CODE 1)",
    "not_sent": "ارسال‌نشده",
    "void": "VOID",
}


def text(v) -> str:
    """One-line text; a class typed as the number 3 becomes '3'."""
    if isinstance(v, float) and v.is_integer():
        v = int(v)
    return " ".join(str(v).split()) if v is not None else ""


def dash(v) -> bool:
    """Empty, or the "-" people type for "there was no answer"."""
    return text(v) in ("", "-")


@dataclass
class Trip:
    values: dict
    cells: dict  # field -> "AE12"

    def __getitem__(self, name):
        return self.values.get(name)


@dataclass
class Document:
    row: int
    values: dict
    cells: dict
    trips: list[Trip] = field(default_factory=list)  # only the used ones
    void: bool = False

    def __getitem__(self, name):
        return self.values.get(name)

    @property
    def doc_no(self) -> str:
        return text(self["doc_no"]).upper()

    @property
    def is_tq(self) -> bool:
        return "-TQ-" in self.doc_no

    @property
    def rev(self) -> str:
        return text(self["rev"]) or text(self["b_rev"])

    @property
    def status(self) -> str:
        """The row's ST.; if it is empty, the code of the last answer."""
        codes = [self["status"], *(t["code"] for t in reversed(self.trips))]
        return next((text(c).upper() for c in codes if not dash(c)), "")

    @property
    def state(self) -> str:
        if self.void:
            return "void"
        if not self.trips:
            return "not_sent"
        if self.trips[-1]["answer"] is None:
            return "with_psm"
        return "approved" if self.status == "CODE 1" else "with_dta"

    @property
    def last_date(self):
        """Jalali number of the last thing that happened: our sending, or their answer."""
        if not self.trips:
            return None
        t = self.trips[-1]
        return t["date"] if self.state == "with_psm" or dash(t["answer_date"]) else t["answer_date"]

    def days(self, today) -> int | None:
        d = jalali.to_date(self.last_date)
        return (today - d).days if d else None


@dataclass
class Register:
    documents: list[Document]
    columns: dict[str, int]
    trip_blocks: int


def _key(v) -> str:
    key = re.sub(r"\s+", "", str(v or "")).lower()
    return key.removesuffix("(dd/mm/yyyy)")


def _read_header(ws):
    for r in range(1, min(ws.max_row, 30) + 1):
        keys = {c.column: _key(c.value) for c in ws[r]}
        if not {"documentno.", "documentno"} & set(keys.values()):
            continue
        cols: dict[str, int] = {}
        blocks = [c for c, k in keys.items() if k == "dta.tr"]
        for c, k in keys.items():
            if k in HEADERS and (not blocks or c < blocks[0]):
                cols.setdefault(HEADERS[k], c)
        if not keys.get(1):
            cols["responsible"] = 1
        if "rev" in cols and cols["rev"] > 1 and not keys.get(cols["rev"] - 1):
            cols["b_rev"] = cols["rev"] - 1
        # headerless columns between the document columns and the round trips
        blank = [c for c, k in keys.items() if not k and cols["doc_no"] < c < cols.get("rev", 0)]
        return r, cols, blocks, blank
    return None


def read_register(data: bytes, sheet: str) -> Register:
    wb = openpyxl.load_workbook(io.BytesIO(data), data_only=True)
    if sheet not in wb.sheetnames:
        raise ValueError(f"شیت «{sheet}» در اکسل نیست.")
    ws = wb[sheet]
    header = _read_header(ws)
    if header is None:
        raise ValueError(f"در شیت {sheet} سرستون DOCUMENT NO. پیدا نشد.")
    header_row, cols, blocks, blank = header

    def pick(row, names: dict[str, int]):
        values, cells = {}, {}
        for name, c in names.items():
            v = row[c - 1].value if c <= len(row) else None
            values[name] = v if text(v) else None
            cells[name] = f"{get_column_letter(c)}{row[0].row}"
        return values, cells

    docs = []
    for row in ws.iter_rows(min_row=header_row + 1):
        values, cells = pick(row, cols)
        if values["doc_no"] is None:
            continue
        doc = Document(row[0].row, values, cells)
        doc.void = any(text(row[c - 1].value).upper() == "VOID" for c in blank)
        for start in blocks:
            t = Trip(*pick(row, {name: start + i for i, name in enumerate(TRIP)}))
            if any(v is not None for v in t.values.values()):
                doc.trips.append(t)
        docs.append(doc)
    return Register(docs, cols, len(blocks))
