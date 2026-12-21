"""Reads what happened from the folders that dcc-filing fills.

Sent (ours):   921- Transmittal & Email/AISPC-10-VPIS-DTA_PSM-TR-####/
    The transmittal Word file in that folder gives the number, the date and the document
    rows (Document No., Title, Rev., POI, Size, Sheet). The Class comes from the title
    block of the document itself (PDF, else Word or Excel). If the Word file is missing,
    the documents are taken from the file names (<DocNo>-<Rev>.pdf) and the date from the
    time the PDF was put there.
Received (PSM): 921- Received/AISPC-10-VPIS-PSM_DTA-TR-####/
    Document numbers come from the file names (and from the PSM transmittal, if it is a
    Word or PDF file in the folder). The review code ("CODE 3") is looked up in the file
    names and in the text of the PSM transmittal; if it is not found it stays empty.
"""

from __future__ import annotations

import io
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from datetime import date, datetime
from zoneinfo import ZoneInfo

from . import extract, naming
from .storage import Entry, Storage, walk_files


@dataclass
class DocLine:
    doc_no: str
    rev: str = ""
    title: str = ""
    poi: str = ""
    doc_class: str = ""
    code: str = ""


@dataclass
class Event:
    kind: str  # "sent" or "received"
    tr: str  # as written in the Excel: AISPC-10-VPIS-DTA_PSM-TR-0505
    number: int
    day: date | None
    folder: str
    docs: list[DocLine] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def _key(text: str) -> str:
    return "".join(str(text).split()).lower()


def _local_day(ts: float, tz: str) -> date:
    return datetime.fromtimestamp(ts, ZoneInfo(tz)).date()


def _parse_day(text: str) -> date | None:
    m = re.search(r"(20\d{2})[-/.](\d{1,2})[-/.](\d{1,2})", text or "")
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3)))
        except ValueError:
            return None
    return None


# ---- Word / PDF text ---------------------------------------------------------------

def _docx_rows(d) -> list[list[str]]:
    """All table rows (headers first, then body) as lists of distinct cell texts."""
    out: list[list[str]] = []

    def add(tables):
        for t in tables:
            for r in t.rows:
                try:
                    cells = list(dict.fromkeys(c.text.strip() for c in r.cells))
                except ValueError:
                    continue
                out.append(cells)
                for c in r.cells:  # nested tables
                    if c.tables:
                        add(c.tables)

    for s in d.sections:
        for h in (s.first_page_header, s.header):
            if not h.is_linked_to_previous:
                add(h.tables)
    add(d.tables)
    return out


def docx_text(data: bytes) -> str:
    import docx
    d = docx.Document(io.BytesIO(data))
    lines = ["   ".join(r) for r in _docx_rows(d)]
    lines += [p.text for p in d.paragraphs if p.text.strip()]
    return "\n".join(lines)


def pdf_text(data: bytes, pages: int = 3) -> str:
    if shutil.which("pdftotext"):
        r = subprocess.run(["pdftotext", "-layout", "-f", "1", "-l", str(pages), "-", "-"],
                           input=data, capture_output=True, timeout=60)
        if r.returncode == 0:
            return r.stdout.decode("utf-8", "replace")
    from pypdf import PdfReader
    reader = PdfReader(io.BytesIO(data))
    return "\n".join((p.extract_text() or "") for p in reader.pages[:pages])


def read_transmittal_docx(data: bytes) -> tuple[str, str, list[dict]]:
    """(number, date text, rows) of one of our transmittal Word files."""
    import docx
    d = docx.Document(io.BytesIO(data))
    rows = _docx_rows(d)
    no = when = ""
    for cells in rows:
        for i, x in enumerate(cells[:-1]):
            k = _key(x)
            if k.startswith("transmittalno") and not no:
                no = cells[i + 1].strip()
            if k.startswith("transmittaldate") and not when:
                when = cells[i + 1].strip()
    docs: list[dict] = []
    for t in d.tables:
        head = [_key(c.text) for c in t.rows[0].cells]
        if "documentno." not in head and "documentno" not in head:
            continue
        idx = {}
        for i, h in enumerate(head):
            name = {"documentno.": "doc_no", "documentno": "doc_no", "documenttitle": "title",
                    "rev.": "rev", "rev": "rev", "*poi": "poi", "poi": "poi"}.get(h)
            if name and name not in idx:
                idx[name] = i
        for r in t.rows[1:]:
            cells = [c.text.strip() for c in r.cells]
            row = {k: cells[i] if i < len(cells) else "" for k, i in idx.items()}
            if naming.DOC_RE.fullmatch(row.get("doc_no", "").upper()):
                docs.append(row)
        break
    return no, when, docs


# ---- document title block ----------------------------------------------------------

def _doc_files(files: list[Entry], doc_no: str, rev: str) -> list[Entry]:
    stem = f"{doc_no}-{rev}".lower()
    picked = [f for f in files if f.name.lower().rsplit(".", 1)[0] == stem]
    order = {"pdf": 0, "docx": 1, "xlsx": 2, "xlsm": 3}
    return sorted((f for f in picked if f.name.rsplit(".", 1)[-1].lower() in order),
                  key=lambda f: order[f.name.rsplit(".", 1)[-1].lower()])


def title_block(storage: Storage, files: list[Entry], doc_no: str, rev: str) -> extract.DocInfo:
    """Class, title and purpose from the document's own title block."""
    best = extract.DocInfo()
    for f in _doc_files(files, doc_no, rev):
        ext = f.name.rsplit(".", 1)[-1].lower()
        try:
            data = storage.read_bytes(f.path)
            info = (extract.from_pdf(data) if ext == "pdf" else
                    extract.from_docx(data) if ext == "docx" else extract.from_xlsx(data))
        except Exception:
            continue
        for k in ("title", "doc_class", "purpose"):
            if not getattr(best, k):
                setattr(best, k, getattr(info, k))
        if best.doc_class and best.title:
            break
    return best


# ---- sent --------------------------------------------------------------------------

def read_sent(storage: Storage, folder: Entry, tz: str) -> Event:
    number = naming.tr_out_number(folder.name)
    ev = Event("sent", naming.tr_out_name(number), number, None, folder.path)
    files = [f for f in walk_files(storage, folder.path) if not naming.is_ignored(f.name)]

    tr_doc = next((f for f in files if f.name.lower().endswith(".docx")
                   and naming.tr_out_number(f.name.rsplit(".", 1)[0]) is not None), None)
    rows: list[dict] = []
    if tr_doc:
        try:
            no, when, rows = read_transmittal_docx(storage.read_bytes(tr_doc.path))
            if no and naming.normalize_tr(no) != ev.tr:
                ev.warnings.append(f"شماره داخل فایل ترنسمیتال ({no}) با نام پوشه یکی نیست؛ نام پوشه ملاک است.")
            ev.day = _parse_day(when)
        except Exception as exc:
            ev.warnings.append(f"فایل ترنسمیتال خوانده نشد ({exc}).")
    else:
        ev.warnings.append("فایل Word ترنسمیتال در پوشه نیست؛ مدارک از نام فایل‌ها خوانده شد.")

    if not rows:
        seen = {}
        for f in files:
            stem = f.name.rsplit(".", 1)[0]
            m = re.fullmatch(rf"({naming.DOC_NO})-({naming.REV})", stem, re.IGNORECASE)
            if m:
                seen.setdefault((m.group(1).upper(), m.group(2).upper()), f)
        rows = [{"doc_no": d, "rev": r} for d, r in sorted(seen)]

    if ev.day is None:
        pdfs = [f.mtime for f in files if f.name.lower().endswith(".pdf")]
        stamps = pdfs or [f.mtime for f in files]
        if stamps:
            ev.day = _local_day(min(stamps), tz)
            ev.warnings.append("تاریخ از زمان گذاشتن فایل‌ها برداشته شد.")

    for row in rows:
        line = DocLine(row["doc_no"].upper(), row.get("rev", "").upper(), row.get("title", ""), row.get("poi", ""))
        info = title_block(storage, files, line.doc_no, line.rev) if line.rev else extract.DocInfo()
        line.doc_class = info.doc_class
        if not line.title:
            line.title = info.title
        if not line.poi:
            line.poi = extract.poi_from_purpose(info.purpose)
        ev.docs.append(line)
    if not ev.docs:
        ev.warnings.append("در این پوشه مدرکی پیدا نشد.")
    return ev


# ---- received ----------------------------------------------------------------------

def read_received(storage: Storage, folder: Entry, tz: str) -> Event:
    number = naming.tr_in_number(folder.name)
    ev = Event("received", naming.tr_in_name(number), number, None, folder.path)
    files = [f for f in walk_files(storage, folder.path) if not naming.is_ignored(f.name)]

    docs: dict[str, DocLine] = {}
    for f in files:
        for m in naming.DOC_REV_RE.finditer(f.name):
            line = docs.setdefault(m.group("doc").upper(), DocLine(m.group("doc").upper()))
            if m.group("rev") and not line.rev:
                line.rev = m.group("rev").upper()
            c = naming.CODE_RE.search(f.name)
            if c and not line.code:
                line.code = naming.code_label(c.group(1))

    # PSM transmittal (Word or PDF named after the folder): document lines with codes, and its date
    for f in files:
        ext = f.name.rsplit(".", 1)[-1].lower()
        if ext not in ("docx", "pdf") or not naming.TR_IN_RE.search(f.name):
            continue
        try:
            data = storage.read_bytes(f.path)
            text = docx_text(data) if ext == "docx" else pdf_text(data)
        except Exception as exc:
            ev.warnings.append(f"{f.name} خوانده نشد ({exc}).")
            continue
        for raw in text.splitlines():
            for m in naming.DOC_REV_RE.finditer(raw):
                line = docs.setdefault(m.group("doc").upper(), DocLine(m.group("doc").upper()))
                if m.group("rev") and not line.rev:
                    line.rev = m.group("rev").upper()
                c = naming.CODE_RE.search(raw)
                if c and not line.code:
                    line.code = naming.code_label(c.group(1))
        if ev.day is None:
            m = re.search(r"Transmittal\s*Date\s*[:\-]?\s*(.{0,40})", text, re.IGNORECASE)
            if m:
                ev.day = _parse_day(m.group(1))
        # a single document and a single code anywhere in the transmittal
        codes = set(naming.CODE_RE.findall(text))
        if len(docs) == 1 and len(codes) == 1:
            only = next(iter(docs.values()))
            if not only.code:
                only.code = naming.code_label(codes.pop())

    if ev.day is None and files:
        ev.day = _local_day(min(f.mtime for f in files), tz)
        ev.warnings.append("تاریخ از زمان گذاشتن فایل‌ها برداشته شد.")
    ev.docs = sorted(docs.values(), key=lambda d: d.doc_no)
    if not ev.docs:
        ev.warnings.append("در نام فایل‌ها و ترنسمیتال PSM شماره مدرکی پیدا نشد.")
    for d in ev.docs:
        if not d.code:
            ev.warnings.append(f"کد بررسی (CODE) برای {d.doc_no} پیدا نشد؛ ستون ST. خالی می‌ماند.")
    return ev
