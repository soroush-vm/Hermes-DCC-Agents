"""Small helpers for reading the register sheet (VPIS)."""

from collections.abc import Iterator

from openpyxl import Workbook as OpenpyxlWorkbook
from openpyxl.worksheet.worksheet import Worksheet


def normalize(value) -> str:
    """Trim and collapse whitespace (headers contain line breaks)."""
    return " ".join(str(value).split()) if value is not None else ""


def header_columns(ws: Worksheet, header_row: int) -> dict[str, list[int]]:
    """Map each header text to the column numbers that carry it."""
    columns: dict[str, list[int]] = {}
    for cell in ws[header_row]:
        name = normalize(cell.value)
        if name:
            columns.setdefault(name, []).append(cell.column)
    return columns


def register_rows(workbook: OpenpyxlWorkbook, rules: dict) -> Iterator[int]:
    """Yield the row numbers of the documents that must be checked."""
    register = rules.get("register", {})
    sheet_name = register.get("sheet")
    if sheet_name not in workbook.sheetnames:
        return

    ws = workbook[sheet_name]
    headers = header_columns(ws, register["header_row"])
    doc_columns = headers.get(register["document_number_column"])
    if not doc_columns:
        return

    skip = tuple(register.get("skip_document_prefixes", []))
    for row in range(register["first_data_row"], ws.max_row + 1):
        doc_no = normalize(ws.cell(row, doc_columns[0]).value)
        if doc_no and not (skip and doc_no.startswith(skip)):
            yield row
