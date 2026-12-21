"""Reads the title block of a document (PDF first, then the native Excel file).

What we take from it, for the transmittal (and later for the VPIS Excel):
    doc_no, rev  from the row  AISPC 10 910 VP DTA PM 0043 SCH 0001 A1
    title        the line under "P.o. No.:PSM-AISP-P-403-0043"
    sheets       "Page 1 of 34" (else the PDF page count)
    doc_class    "Class : 1A"
    purpose      the Purpose of Issue of this revision in the revision table
    size         A4 / A3 / ... from the first PDF page
"""

from __future__ import annotations

import io
import re
import shutil
import subprocess
from dataclasses import asdict, dataclass

PURPOSE_TO_POI = {
    "ISSUED FOR APPROVAL": "IFA",
    "ISSUED FOR REVIEW": "IFR",
    "ISSUED FOR INFORMATION": "IFI",
    "FOR INFORMATION": "FI",
    "FINAL ISSUE": "FI",
    "ISSUED FOR CONSTRUCTION": "IFC",
    "AS BUILT": "AB",
}

PAPER = {"A4": (595, 842), "A3": (842, 1191), "A2": (1191, 1684), "A1": (1684, 2384), "A0": (2384, 3370)}


@dataclass
class DocInfo:
    doc_no: str = ""
    rev: str = ""
    title: str = ""
    sheets: int | None = None
    doc_class: str = ""
    purpose: str = ""
    size: str = ""
    source: str = ""  # which file the info came from

    def to_dict(self) -> dict:
        return asdict(self)


def _squash(s: str) -> str:
    return re.sub(r"\s+", " ", s).strip()


def _pdf_text_first_page(data: bytes) -> str:
    if shutil.which("pdftotext"):
        r = subprocess.run(["pdftotext", "-layout", "-f", "1", "-l", "1", "-", "-"],
                           input=data, capture_output=True, timeout=60)
        if r.returncode == 0:
            return r.stdout.decode("utf-8", "replace")
    from pypdf import PdfReader
    return PdfReader(io.BytesIO(data)).pages[0].extract_text(extraction_mode="layout") or ""


def _pdf_pages_and_size(data: bytes) -> tuple[int | None, str]:
    try:
        from pypdf import PdfReader
        reader = PdfReader(io.BytesIO(data))
        box = reader.pages[0].mediabox
        w, h = sorted((float(box.width), float(box.height)))
        size = next((k for k, (a, b) in PAPER.items() if abs(w - a) < 15 and abs(h - b) < 15), "")
        return len(reader.pages), size
    except Exception:
        return None, ""


def parse_title_block_text(text: str) -> DocInfo:
    info = DocInfo()
    lines = [l for l in text.splitlines() if l.strip()]
    for i, line in enumerate(lines):
        flat = line.replace(" ", "").lower()
        if "p.o.no" in flat and not info.title:
            # Title is under the P.O. line (Excel/PDF layout) or above it (Word layout)
            after = lines[i + 1] if i + 1 < len(lines) else ""
            before = lines[i - 1] if i > 0 else ""
            a = after.replace(" ", "").lower()
            looks_like_header = any(w in a for w in ("owner", "serial", "secti", "unit", "rev.", "page1"))
            if after and not looks_like_header:
                info.title = _squash(after)
            elif before and "petrochemical" not in before.lower():
                info.title = _squash(before)
        if "serial" in flat and "rev" in flat and i + 1 < len(lines):
            m = re.search(r"Page\s*1\s*of\s*(\d+)", line, re.IGNORECASE)
            if m:
                info.sheets = int(m.group(1))
            tokens = lines[i + 1].split()
            if len(tokens) >= 10 and tokens[0].upper() == "AISPC":
                info.doc_no = "-".join(tokens[:9]).upper()
                info.rev = tokens[9].upper()
            m = re.search(r"Class\s*:\s*(\w+)", lines[i + 1], re.IGNORECASE)
            if m:
                info.doc_class = m.group(1)
            break
    if info.rev:
        m = re.search(rf"^\s*{re.escape(info.rev)}\s+\S+\s+((?:ISSUED?\s+)?FOR\s+[A-Z]+(?:\s[A-Z]+)?|FINAL ISSUE|AS BUILT)",
                      text, re.IGNORECASE | re.MULTILINE)
        if m:
            info.purpose = _squash(m.group(1)).upper()
    return info


def from_pdf(data: bytes) -> DocInfo:
    info = parse_title_block_text(_pdf_text_first_page(data))
    pages, size = _pdf_pages_and_size(data)
    if info.sheets is None:
        info.sheets = pages
    info.size = size
    info.source = "pdf"
    return info


def from_xlsx(data: bytes) -> DocInfo:
    """Cover sheet of a native Excel document, same title block layout."""
    import openpyxl
    wb = openpyxl.load_workbook(io.BytesIO(data), data_only=True, read_only=True)
    ws = wb.worksheets[0]
    rows = [[c for c in r] for r in ws.iter_rows(min_row=1, max_row=40, values_only=True)]
    info = DocInfo(source="xlsx")
    for i, row in enumerate(rows):
        cells = [str(c).strip() for c in row if c not in (None, "")]
        joined = " ".join(cells)
        if "p.o. no" in joined.lower() and not info.title:
            for nxt in rows[i + 1:i + 4]:
                vals = [str(c).strip() for c in nxt if c not in (None, "")]
                if vals:
                    info.title = _squash(vals[0])
                    break
        if "Serial" in cells and i + 1 < len(rows):
            m = re.search(r"Page\s*1\s*of\s*(\d+)", joined, re.IGNORECASE)
            if m:
                info.sheets = int(m.group(1))
            vals = [str(c).strip() for c in rows[i + 1] if c not in (None, "")]
            if len(vals) >= 10 and vals[0].upper() == "AISPC":
                parts = vals[:9]
                parts[6] = parts[6].zfill(4)
                parts[8] = parts[8].zfill(4)
                info.doc_no = "-".join(parts).upper()
                info.rev = vals[9].upper()
            m = re.search(r"Class\s*:\s*(\w+)", " ".join(vals), re.IGNORECASE)
            if m:
                info.doc_class = m.group(1)
            break
    return info


def from_docx(data: bytes) -> DocInfo:
    """Title block of a native Word document (it sits in the page header)."""
    import docx
    d = docx.Document(io.BytesIO(data))
    lines: list[str] = []

    def table_lines(tables):
        for tbl in tables:
            for row in tbl.rows:
                try:
                    cells = list(dict.fromkeys(c.text.strip() for c in row.cells))
                except ValueError:  # broken merged cells
                    continue
                cells = [c for c in cells if c and not c.lower().startswith(("owner/", "contractor"))]
                if cells:
                    lines.append("   ".join(cells))

    for s in d.sections:
        for h in (s.first_page_header, s.header):
            if not h.is_linked_to_previous:
                table_lines(h.tables)
                lines.extend(p.text for p in h.paragraphs if p.text.strip())
        break
    table_lines(d.tables[:3])
    info = parse_title_block_text("\n".join(lines))
    info.source = "docx"
    return info


def poi_from_purpose(purpose: str) -> str:
    p = re.sub(r"\bISSUE\b", "ISSUED", purpose.upper())
    for k in sorted(PURPOSE_TO_POI, key=len, reverse=True):
        if k in p:
            return PURPOSE_TO_POI[k]
    return ""
