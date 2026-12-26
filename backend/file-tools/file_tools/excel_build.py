"""Builds the output workbook: Summary, Fields, one sheet per table, Text (same as doc-extractor)."""

from __future__ import annotations

import io
import re

from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

from .schemas import Document, Table

HEAD = PatternFill("solid", fgColor="1F4E78")
LINE = Side(style="thin", color="BFBFBF")
BOX = Border(left=LINE, right=LINE, top=LINE, bottom=LINE)
NUMBER = re.compile(r"-?(0|[1-9]\d{0,14})(\.\d{1,10})?")
RTL = re.compile(r"[\u0600-\u06FF]")


def _put(ws, row: int, col: int, text: str, numbers: bool = False):
    c = ws.cell(row, col)
    text = ILLEGAL_CHARACTERS_RE.sub("", text)[:32767]
    if numbers and NUMBER.fullmatch(text) and len(text) <= 16:
        c.value = float(text) if "." in text else int(text)
        if "." in text:  # keep 1.50 looking like 1.50
            c.number_format = "0." + "0" * len(text.split(".")[1])
    elif text:
        c.value = text
        c.data_type = "s"  # text that starts with "=" must not become a formula
    c.alignment = Alignment(wrap_text=True, vertical="top")
    return c


def _finish(ws, widths: dict[int, int], sample: str) -> None:
    for col, w in widths.items():
        ws.column_dimensions[get_column_letter(col)].width = min(max(w + 2, 10), 60)
    letters = re.findall(r"[^\W\d_]", sample)
    ws.sheet_view.rightToLeft = bool(letters) and len(RTL.findall(sample)) > len(letters) / 2


def _list_sheet(wb: Workbook, title: str, head: list[str], rows: list[list[str]]) -> None:
    ws = wb.create_sheet(title)
    widths: dict[int, int] = {}
    for r, values in enumerate([head, *rows], 1):
        for c, v in enumerate(values, 1):
            cell = _put(ws, r, c, v)
            cell.border = BOX
            if r == 1:
                cell.font, cell.fill = Font(bold=True, color="FFFFFF"), HEAD
            widths[c] = max(widths.get(c, 0), *(len(x) for x in v.split("\n")))
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = f"A1:{get_column_letter(len(head))}{len(rows) + 1}"
    _finish(ws, widths, " ".join(x for row in rows for x in row[1:]))


def _table_sheet(wb: Workbook, title: str, table: Table) -> None:
    ws = wb.create_sheet(title)
    widths: dict[int, int] = {}
    for r, row in enumerate(table.rows, 1):
        for i, cell in row.items():
            c = i + 1
            _put(ws, r, c, cell.text, numbers=True)
            r2, c2 = r + cell.rowspan - 1, c + cell.colspan - 1
            for rr in range(r, r2 + 1):
                for cc in range(c, c2 + 1):
                    ws.cell(rr, cc).border = BOX
            if (r2, c2) != (r, c):
                ws.merge_cells(start_row=r, start_column=c, end_row=r2, end_column=c2)
            if cell.colspan == 1:
                widths[c] = max(widths.get(c, 0), *(len(x) for x in cell.text.split("\n")))
    _finish(ws, widths, " ".join(c.text for row in table.rows for c in row.values()))


def build(docs: list[Document]) -> bytes:
    wb = Workbook()
    wb.remove(wb.active)
    table_rows, tables = [], []
    for d in docs:
        for i, t in enumerate(d.tables, 1):
            name = f"Table {len(tables) + 1}"
            tables.append((name, t))
            table_rows.append([d.filename, f"table {i}", t.place, name, str(len(t.rows))])

    _list_sheet(wb, "Summary", ["File", "Paragraphs", "Tables", "Fields", "Warnings"],
                [[d.filename, str(len(d.lines)), str(len(d.tables)),
                  str(len(d.fields)), "\n".join(d.warnings)] for d in docs])
    if any(d.fields for d in docs):
        _list_sheet(wb, "Fields", ["File", "Place", "Field", "Value"],
                    [[d.filename, f.place, f.label, f.value] for d in docs for f in d.fields])
    if tables:
        _list_sheet(wb, "Tables", ["File", "Table", "Place", "Sheet", "Rows"], table_rows)
        for name, t in tables:
            _table_sheet(wb, name, t)
    if any(d.lines for d in docs):
        _list_sheet(wb, "Text", ["File", "Place", "Style", "Text"],
                    [[d.filename, x.place, x.style, x.text] for d in docs for x in d.lines])
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()
