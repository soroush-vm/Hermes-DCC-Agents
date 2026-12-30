"""Reads Word, PDF, Excel and image files into a Document (from doc-extractor, with better PDF tables)."""

from __future__ import annotations

import datetime as dt
import io
import re
import unicodedata
import zipfile
from pathlib import PurePath
from typing import NamedTuple

import docx
import openpyxl
import pdfplumber
import pypdfium2
from PIL import Image

from .schemas import Cell, Document, KeyValue, Table, TextLine

SUPPORTED = (".docx", ".pdf", ".xlsx", ".xlsm", ".png", ".jpg", ".jpeg")
MAX_UNZIPPED = 500 * 1024 * 1024

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
MC_FALLBACK = "{http://schemas.openxmlformats.org/markup-compatibility/2006}Fallback"


class ParseError(Exception):
    pass


def parse(filename: str, data: bytes, ocr_langs: str = "fas+eng", ocr_max_pages: int = 30,
          only_pages: set[int] | None = None) -> Document:
    ext = PurePath(filename).suffix.lower()
    if ext not in SUPPORTED:
        hint = " فایل را در Word با فرمت docx ذخیره کنید." if ext == ".doc" else ""
        raise ParseError(f"فرمت {ext or 'نامشخص'} پشتیبانی نمی‌شود.{hint}")
    doc = Document(filename=filename)
    try:
        if ext in (".docx", ".xlsx", ".xlsm"):
            _check_zip(data)
        if ext == ".docx":
            _word(data, doc)
        elif ext in (".xlsx", ".xlsm"):
            _excel(data, doc)
        elif ext == ".pdf":
            _pdf(data, doc, ocr_langs, ocr_max_pages, only_pages)
        else:
            _add_text(doc, _ocr(Image.open(io.BytesIO(data)), ocr_langs), "image", "OCR")
            doc.warnings.append("متن با OCR خوانده شد؛ حتماً با اصل سند مقایسه شود.")
    except ParseError:
        raise
    except Exception as exc:
        raise ParseError(f"فایل خوانده نشد؛ شاید خراب یا رمزدار باشد ({type(exc).__name__}).") from exc
    doc.fields = _fields(doc)
    if not doc.lines and not doc.tables:
        doc.warnings.append("هیچ متنی در این فایل پیدا نشد.")
    return doc


def _check_zip(data: bytes) -> None:
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        if sum(i.file_size for i in z.infolist()) > MAX_UNZIPPED:
            raise ParseError("حجم فایل بعد از باز شدن بیش از حد مجاز است.")


def _add_text(doc: Document, text: str, place: str, style: str = "") -> None:
    for line in text.splitlines():
        if line.strip():
            doc.lines.append(TextLine(place=place, style=style, text=line.strip()))


# ---------- Word ----------
# The XML is walked directly because python-docx's .paragraphs and .tables leave out
# content controls, text boxes and tables inside cells.

def _word(data: bytes, doc: Document) -> None:
    d = docx.Document(io.BytesIO(data))
    styles = {s.style_id: s.name for s in d.styles}
    seen = set()
    for section in d.sections:
        for part, place in ((section.header, "header"), (section.first_page_header, "header"),
                            (section.even_page_header, "header"), (section.footer, "footer"),
                            (section.first_page_footer, "footer"), (section.even_page_footer, "footer")):
            if part.is_linked_to_previous or part.part.partname in seen:
                continue
            seen.add(part.part.partname)
            _word_blocks(part._element, doc, place, styles)
    _word_blocks(d.element.body, doc, "body", styles)


def _word_blocks(parent, doc: Document, place: str, styles: dict) -> None:
    for el in parent:
        if el.tag == W + "p":
            text = _para_text(el).strip()
            if text:
                ref = el.find(f"{W}pPr/{W}pStyle")
                style = styles.get(ref.get(W + "val"), "") if ref is not None else ""
                doc.lines.append(TextLine(place=place, style=style or "", text=text))
            for box in _text_boxes(el):
                _word_blocks(box, doc, "text box", styles)
        elif el.tag == W + "tbl":
            _word_table(el, doc, place, styles)
        elif el.tag in (W + "sdt", W + "sdtContent", W + "ins", W + "customXml", W + "moveTo"):
            _word_blocks(el, doc, place, styles)


def _para_text(p) -> str:
    """Visible text of one paragraph; deleted text, field codes and text boxes are left out."""
    out = []

    def walk(el):
        for c in el:
            if c.tag == W + "t":
                out.append(c.text or "")
            elif c.tag == W + "tab":
                out.append("\t")
            elif c.tag in (W + "br", W + "cr"):
                out.append("\n")
            elif c.tag == W + "noBreakHyphen":
                out.append("-")
            elif c.tag not in (W + "txbxContent", W + "del", W + "moveFrom", W + "pPr", W + "rPr", MC_FALLBACK):
                walk(c)

    walk(p)
    return "".join(out)


def _text_boxes(p):
    def walk(el):
        for c in el:
            if c.tag == W + "txbxContent":
                yield c
            elif c.tag not in (MC_FALLBACK, W + "del"):
                yield from walk(c)
    return list(walk(p))


def _children(el, tag):
    """Direct children with this tag, also looking inside content controls."""
    for c in el:
        if c.tag == W + tag:
            yield c
        elif c.tag in (W + "sdt", W + "sdtContent", W + "customXml", W + "ins"):
            yield from _children(c, tag)


def _int(el, path: str, default: int) -> int:
    found = el.find(path)
    return int(found.get(W + "val", default)) if found is not None else default


def _word_table(tbl, doc: Document, place: str, styles: dict) -> None:
    table = Table(place=place)
    doc.tables.append(table)
    open_merges: dict[int, Cell] = {}
    for tr in _children(tbl, "tr"):
        row: dict[int, Cell] = {}
        col = _int(tr, f"{W}trPr/{W}gridBefore", 0)
        for tc in _children(tr, "tc"):
            span = _int(tc, f"{W}tcPr/{W}gridSpan", 1)
            merge = tc.find(f"{W}tcPr/{W}vMerge")
            if merge is not None and merge.get(W + "val", "continue") == "continue" and col in open_merges:
                open_merges[col].rowspan += 1
            else:
                inner = Document(filename="")
                _word_blocks(tc, inner, "cell", styles)
                cell = Cell(text="\n".join(x.text for x in inner.lines), colspan=span)
                row[col] = cell
                for nested in inner.tables:
                    nested.place = f"inside table {doc.tables.index(table) + 1}"
                    doc.tables.append(nested)
                open_merges.pop(col, None)
                if merge is not None:
                    open_merges[col] = cell
            col += span
        table.rows.append(row)


# ---------- Excel ----------

def _value(v) -> str:
    if v is None:
        return ""
    if isinstance(v, dt.datetime) and v.time() == dt.time():
        v = v.date()
    return str(v)


def _excel(data: bytes, doc: Document) -> None:
    wb = openpyxl.load_workbook(io.BytesIO(data), data_only=True)
    for ws in wb.worksheets:
        spans = {(r.min_row, r.min_col): r for r in ws.merged_cells.ranges}
        table = Table(place=ws.title)
        for cells in ws.iter_rows():
            row = {}
            for c in cells:
                if c.value is None:
                    continue
                r = spans.get((c.row, c.column))
                row[c.column - 1] = Cell(text=_value(c.value),
                                         rowspan=r.max_row - r.min_row + 1 if r else 1,
                                         colspan=r.max_col - r.min_col + 1 if r else 1)
            table.rows.append(row)
        while table.rows and not table.rows[-1]:
            table.rows.pop()
        if table.rows:
            doc.tables.append(table)


# ---------- PDF and images ----------

# Persian letters, not the digits and the percent, decimal and thousands signs of a number
RTL = re.compile(r"[\u0590-\u065F\u066D-\u06EF\u06FA-\u08FF\uFB1D-\uFEFC]")
PERSIAN_NUMBERS = re.compile(r"[۰-۹][^A-Za-z]* [^A-Za-z]*[۰-۹][^A-Za-z]*")  # "۱۰ - ۲۰" is read from the right


class _Char(NamedTuple):
    ch: str
    left: float
    right: float
    y: float
    size: float

    @property
    def x(self) -> float:
        return (self.left + self.right) / 2


def _pdf_lines(tp) -> list[list[_Char | str]]:
    """The page's characters in pdfium's order, line by line. A space that pdfium adds itself
    has no place on the page and stays a plain string."""
    raw, lines = pypdfium2.raw, [[]]
    for i in range(tp.count_chars()):
        ch = chr(raw.FPDFText_GetUnicode(tp, i))
        if ch == "\n":
            lines.append([])
        elif ch in "\x02\ufffe":  # hyphen at the end of a line
            ch = "-"
        elif "\ue000" <= ch <= "\uf8ff":  # symbol font, nearly always a bullet
            ch = "•"
        if ch < " ":
            continue
        if raw.FPDFText_IsGenerated(tp, i) == 1:
            lines[-1].append(ch)
        else:
            left, bottom, right, top = tp.get_charbox(i, loose=True)  # with the space around the letter
            lines[-1].append(_Char(ch, left, right, (bottom + top) / 2, raw.FPDFText_GetFontSize(tp, i) or top - bottom))
    return lines


def _is_rtl(line) -> bool:
    return any(RTL.match(c if isinstance(c, str) else c.ch) for c in line)


def _line_text(chars, rtl: bool) -> str:
    """Text of one line. In a Persian line pdfium turns some words and codes around (AISPC-10 came
    out as 10AISPC-), so those lines are read again from where each character is on the page."""
    if not rtl:
        return "".join(c if isinstance(c, str) else c.ch for c in chars).strip()
    # A space without width is not on the page either; real ones are seen again as a gap
    placed = [c for c in chars if not isinstance(c, str) and (c.ch != " " or c.right - c.left > 0.01)]
    at = {id(c): i for i, c in enumerate(chars)}
    base = [c for c in placed if not unicodedata.combining(c.ch)]
    if not base:
        return ""
    marks: dict[int, str] = {}
    for m in placed:
        if unicodedata.combining(m.ch):
            i = min(range(len(base)), key=lambda i: abs(base[i].x - m.x))
            marks[i] = marks.get(i, "") + m.ch
    order = sorted(range(len(base)), key=lambda i: -base[i].x)
    # Right to left, with a space wherever there is a gap
    seq: list[tuple[str, bool]] = []  # text, is it Persian
    for n, i in enumerate(order):
        c = base[i]
        before = base[order[n - 1]] if n else c
        # In some fonts (B Nazanin) the digits stand far apart; two that pdfium gives together are one number.
        # The Persian decimal sign often comes from another font, and pdfium adds a space beside it
        together = (all(x.ch.isdigit() or x.ch in ".,/٫٬" for x in (before, c))
                    and (abs(at[id(before)] - at[id(c)]) == 1 or before.ch in "٫٬" or c.ch in "٫٬"))
        if n and before.left - c.right > 0.15 * c.size and not together:
            seq.append((" ", False))
        seq.append((c.ch + marks.get(i, ""), bool(RTL.match(c.ch))))
    out, run = [], []
    for item in [*seq, ("", True)]:
        if not item[1]:
            run.append(item[0])
            continue
        out += _left_to_right(run)
        run = []
        out.append(item[0])
    return re.sub(" {2,}", " ", "".join(out)).strip()


def _left_to_right(run: list[str]) -> list[str]:
    """Turns codes and numbers around; the punctuation outside them belongs to the Persian sentence."""
    solid = [i for i, t in enumerate(run) if t[0].isalnum()]
    if not solid:
        return run
    a, b = solid[0], solid[-1] + 1
    middle = run[a:b]
    if any(t[0].isalpha() for t in middle):
        middle.reverse()
    else:  # separate numbers are read right to left, each one left to right
        middle = [ch for word in re.split("( +)", "".join(middle)) for ch in reversed(word)]
    return run[:a] + middle + run[b:]


def pdf_page(tp, grid) -> tuple[list[Table], list[str]]:
    """Tables of one PDF page from top to bottom, and the text around them: texts[0] is above the
    first table, texts[1] comes after it, and so on. In a Persian table column 0 is the right one."""
    found = []
    for t in sorted(grid.find_tables(), key=lambda t: t.bbox[1]):
        if not found or t.bbox[1] >= found[-1].bbox[3] - 1 or t.bbox[0] >= found[-1].bbox[2] - 1:
            found.append(t)  # not a table drawn inside the previous one
    h = grid.height
    cells: dict[tuple, list[str]] = {}
    texts: list[list[str]] = [[] for _ in range(len(found) + 1)]
    for line in _pdf_lines(tp):
        parts: dict = {}
        key, rtl = None, _is_rtl(line)
        for c in line:
            if not isinstance(c, str):
                key = _place(found, c.x, h - c.y)
            if key is not None:
                parts.setdefault(key, []).append(c)
        for key, chars in parts.items():
            numbers = PERSIAN_NUMBERS.fullmatch("".join(c if isinstance(c, str) else c.ch for c in chars).strip())
            if text := _line_text(chars, rtl or bool(numbers)):
                (texts[key] if isinstance(key, int) else cells.setdefault(key, [])).append(text)
    tables = []
    for n, t in enumerate(found):
        table = Table(rows=[{i: Cell(text="\n".join(cells.get((n, r, i), []))) for i, box in enumerate(row.cells) if box}
                            for r, row in enumerate(t.rows)])
        joined = "".join(c.text for row in table.rows for c in row.values())
        if len(RTL.findall(joined)) * 2 > sum(ch.isalpha() for ch in joined):
            last = max(i for row in table.rows for i in row)
            table.rows = [{last - i: row[i] for i in sorted(row, reverse=True)} for row in table.rows]
        tables.append(table)
    return tables, ["\n".join(t) for t in texts]


def _place(found, x: float, y: float):
    """(table, row, column) of a point, or how many tables start above it."""
    for n, t in enumerate(found):
        x0, top, x1, bottom = t.bbox
        if x0 <= x <= x1 and top <= y <= bottom:
            for r, row in enumerate(t.rows):
                for i, box in enumerate(row.cells):
                    if box and box[0] <= x <= box[2] and box[1] <= y <= box[3]:
                        return n, r, i
    return sum(t.bbox[1] < y for t in found)


def _pdf(data: bytes, doc: Document, langs: str, max_pages: int, only: set[int] | None) -> None:
    # pdfplumber finds the table grid; pdfium reads the text, because it returns
    # Persian in reading order.
    pages = pypdfium2.PdfDocument(data)
    scanned = skipped = 0
    with pdfplumber.open(io.BytesIO(data)) as grid:
        for n, page in enumerate(pages, 1):
            if only is not None and n not in only:
                continue
            place = f"page {n}"
            tp = page.get_textpage()
            if not tp.get_text_range().strip():
                if not any(True for _ in page.get_objects()):
                    continue
                if scanned >= max_pages:
                    skipped += 1
                    continue
                scanned += 1
                _add_text(doc, _ocr(_render(page), langs), place, "OCR")
                continue
            _add_text(doc, "\n".join(_line_text(x, _is_rtl(x)) for x in _pdf_lines(tp)), place)
            for table in pdf_page(tp, grid.pages[n - 1])[0]:
                if any(c.text for r in table.rows for c in r.values()):
                    table.place = place
                    doc.tables.append(table)
    if scanned:
        doc.warnings.append(f"{scanned} صفحهٔ اسکن‌شده با OCR خوانده شد؛ حتماً با اصل سند مقایسه شود. "
                            "جدول‌های این صفحه‌ها فقط به صورت متن آمده‌اند.")
    if skipped:
        doc.warnings.append(f"{skipped} صفحهٔ اسکن‌شده خوانده نشد (حد مجاز {max_pages} صفحه است).")


def _render(page) -> Image.Image:
    # Enlarging a scan beyond its own resolution makes Tesseract misread digits
    # (505 came out as 5), so the scan's resolution is the limit, up to 300 dpi.
    scale = 300 / 72
    native = []
    for obj in page.get_objects(filter=[pypdfium2.raw.FPDF_PAGEOBJ_IMAGE]):
        left, _, right, _ = obj.get_bounds()
        if right - left > page.get_width() / 2:
            native.append(obj.get_px_size()[0] / (right - left))
    if native:
        scale = min(scale, max(native))
    w, h = page.get_size()
    scale = min(scale, (60_000_000 / (w * h)) ** 0.5)  # memory limit for very large drawings
    return page.render(scale=scale).to_pil()


def _ocr(image: Image.Image, langs: str) -> str:
    import pytesseract
    try:
        return pytesseract.image_to_string(image.convert("RGB"), lang=langs, timeout=120)
    except (pytesseract.TesseractError, pytesseract.TesseractNotFoundError, RuntimeError) as exc:
        raise ParseError(f"OCR انجام نشد: {str(exc)[:200]}") from exc


# ---------- "Label: value" pairs ----------

PAIR = re.compile(r"^([^:：\n]{1,50}?)\s*[:：](?!//)\s*(\S.*)$")


def _pair(text: str):
    m = PAIR.match(text.strip())
    # 12:30 is a time, not a label
    if m and re.search(r"[^\W\d_]", m.group(1)):
        return m.group(1).strip(), m.group(2).strip()
    return None


def _fields(doc: Document) -> list[KeyValue]:
    out: list[KeyValue] = []

    def add(place, label, value):
        kv = KeyValue(place=place, label=label, value=value)
        if kv not in out:
            out.append(kv)

    for line in doc.lines:
        for part in line.text.splitlines():
            if p := _pair(part):
                add(line.place, *p)
    for i, t in enumerate(doc.tables, 1):
        place = f"table {i}"
        for row in t.rows:
            cells = [row[c].text.strip() for c in sorted(row)]
            for text in cells:
                for part in text.splitlines():
                    if p := _pair(part):
                        add(place, *p)
            # A label cell ending in ":" followed by its value cell
            for a, b in zip(cells, cells[1:]):
                if a[-1:] in (":", "：") and len(a) <= 51 and b and b[-1:] not in (":", "："):
                    add(place, a[:-1].strip(), b)
    return out
