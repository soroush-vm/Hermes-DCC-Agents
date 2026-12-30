"""Word service. Hermes connects to /mcp and gets four tools: word_read, word_create, word_edit, convert_to_word."""

from __future__ import annotations

import io
from pathlib import Path
from typing import Annotated, Literal

import docx
import pdfplumber
import pypdfium2
from docx.oxml.ns import qn
from docx.text.paragraph import Paragraph
from mcp.server import MCPServer
from pydantic import BaseModel, Field

from . import office, parser, storage, word_build
from .config import get_settings
from .server import make_app, saved, tool
from .storage import FileError, with_ext

MAX_CHARS = 40_000
NOT_WORD = "اول با convert_to_word آن را به Word تبدیل کن."
FileId = Annotated[str, Field(description="شناسهٔ ۳۲ حرفی فایل، از پیام کاربر یا خروجی ابزار قبلی")]
MARKDOWN = "متن با Markdown ساده: # عنوان، - فهرست، | جدول |، **پررنگ**"

mcp = MCPServer("word", instructions="خواندن، ساختن، ویرایش و تبدیل فایل‌های Word (docx).")


def _open(name: str, data: bytes):
    try:
        return docx.Document(io.BytesIO(data))
    except Exception as exc:
        raise FileError(f"«{name}» باز نشد؛ شاید خراب یا رمزدار باشد.") from exc


def _blocks(parent) -> list:
    """Paragraphs and tables of the body in order, also inside content controls."""
    out = []
    for el in parent:
        if el.tag in (qn("w:p"), qn("w:tbl")):
            out.append(el)
        elif el.tag in (qn("w:sdt"), qn("w:sdtContent"), qn("w:customXml"), qn("w:ins")):
            out += _blocks(el)
    return out


def _table_rows(d, tbl) -> list[list[str]]:
    t, seen, rows = word_build.word_table(d, tbl), set(), []
    for line in t.rows:
        row = []
        for tc in (cell._tc for cell in line.cells):
            # A merged cell comes back for every place it covers; show its text once
            row.append("" if tc in seen else "\n".join(parser._para_text(p) for p in tc.iter(qn("w:p"))).strip())
            seen.add(tc)
        rows.append(row)
    return rows


@tool(mcp)
def word_read(
    file_id: FileId,
    start: Annotated[int, Field(ge=1, description="از کدام بلوک خوانده شود")] = 1,
) -> dict:
    """متن و جدول‌های یک فایل Word را به ترتیب سند می‌خواند. هر پاراگراف یا جدول یک شمارهٔ block دارد که word_edit از آن استفاده می‌کند.

    کی استفاده شود: کاربر دربارهٔ محتوای یک فایل Word سؤال یا خلاصه می‌خواهد، یا قبل از word_edit.
    کی استفاده نشود: فایل اکسل (excel_read) یا PDF (pdf_read) است.
    اگر next_block در خروجی بود، بقیه را با start برابر همان عدد بخوان."""
    name, data = storage.load(file_id, ".docx", hint=NOT_WORD)
    d = _open(name, data)
    out: dict = {"filename": name, "blocks": []}
    if start == 1:
        full = parser.parse(name, data)
        for place in ("header", "footer", "text box"):
            if lines := [x.text for x in full.lines if x.place == place]:
                out[place.replace(" ", "_")] = lines
    size = 0
    styles = {s.style_id: s.name for s in d.styles}
    for n, el in enumerate(_blocks(d.element.body), 1):
        if n < start:
            continue
        if el.tag == qn("w:tbl"):
            block = {"block": n, "table": _table_rows(d, el)}
        else:
            text = parser._para_text(el).strip()
            if not text:
                continue
            block = {"block": n, "text": text}
            style = styles.get(el.style or "", "")
            if style and style != "Normal":
                block["style"] = style
        size += len(str(block))
        if out["blocks"] and size > MAX_CHARS:
            out["next_block"] = n
            break
        out["blocks"].append(block)
    return out


@tool(mcp)
def word_create(
    filename: Annotated[str, Field(description="نام فایل خروجی، مثل نامه.docx؛ اگر کاربر PDF می‌خواهد نامه.pdf")],
    content: Annotated[str, Field(min_length=1, description=MARKDOWN)],
) -> dict:
    """یک فایل Word یا PDF جدید از متنی که خودت نوشته‌ای می‌سازد (راست‌به‌چپ برای فارسی) و لینک دانلود می‌دهد. download_url را عیناً و بدون تغییر در پاسخ به کاربر بنویس.
    اگر filename به .pdf ختم شود، خروجی واقعاً PDF است و word_file_id نسخهٔ Word آن برای ویرایش بعدی با word_edit است.

    کی استفاده شود: کاربر نامه، گزارش یا متنی را به شکل فایل Word یا PDF می‌خواهد.
    کی استفاده نشود: کاربر یک فایل PDF یا اکسل داده و Word آن را می‌خواهد (convert_to_word)؛ یا فایل Word موجود باید عوض شود (word_edit)."""
    d = word_build.new_document()
    word_build.add_markdown(d, content)
    name, data = with_ext(filename, ".docx"), word_build.dump(d)
    if filename.strip().lower().endswith(".pdf"):
        pdf = office.convert(name, data, "pdf")
        return saved(with_ext(filename, ".pdf"), pdf, word_file_id=storage.save(name, data))
    return saved(name, data)


class WordChange(BaseModel):
    action: Literal["replace_text", "set_paragraph", "delete_block", "insert_after", "append",
                    "set_table_cell", "add_table_row"] = Field(description=(
        "replace_text: جایگزینی find با text در همهٔ سند، با هدر و فوتر | set_paragraph: متن پاراگراف block بشود text | "
        "delete_block: حذف پاراگراف یا جدول block | insert_after: افزودن text بعد از block (0 = اول سند) | append: افزودن text به آخر سند | "
        "set_table_cell: متن خانهٔ row و column از جدول block بشود text | add_table_row: افزودن ردیف values به آخر جدول block"))
    block: int = Field(default=-1, description="شمارهٔ block از خروجی word_read. شماره‌ها مال فایل اولیه‌اند و با تغییرهای همین درخواست جابه‌جا نمی‌شوند")
    find: str = Field(default="", description="برای replace_text: متن دقیق فعلی")
    text: str = Field(default="", description="متن جدید. در insert_after و append: " + MARKDOWN)
    row: int = Field(default=0, description="برای set_table_cell؛ از 1 شروع می‌شود")
    column: int = Field(default=0, description="برای set_table_cell؛ از 1 شروع می‌شود، به ترتیب خروجی word_read")
    values: list[str] = Field(default_factory=list, description="برای add_table_row")


def _texts(p) -> list:
    """The w:t elements of this paragraph, without those of a text box inside it."""
    return [t for t in p.iter(qn("w:t")) if next(t.iterancestors(qn("w:p"))) is p]


def _write(t, text: str) -> None:
    t.text = word_build.XML_BAD.sub("", text)
    t.set("{http://www.w3.org/XML/1998/namespace}space", "preserve")


def _replace_in(p, find: str, new: str) -> int:
    """Replaces text even when Word has split it over several runs. The first run keeps its format."""
    parts = _texts(p)
    full = "".join(t.text or "" for t in parts)
    starts, at = [], full.find(find)
    while at >= 0:
        starts.append(at)
        at = full.find(find, at + len(find))
    for at in reversed(starts):
        end, pos, first = at + len(find), 0, True
        for t in parts:
            old = t.text or ""
            a, b = max(at - pos, 0), min(end - pos, len(old))
            if a < b:
                _write(t, old[:a] + (new if first else "") + old[b:])
                first = False
            pos += len(old)
    return len(starts)


def _parts(d) -> list:
    roots = [d.element.body]
    for s in d.sections:
        for part in (s.header, s.first_page_header, s.even_page_header, s.footer, s.first_page_footer, s.even_page_footer):
            if not part.is_linked_to_previous and part._element not in roots:
                roots.append(part._element)
    return roots


def _set_text(d, p, text: str) -> None:
    parts = _texts(p)
    para = Paragraph(p, d)
    if parts:
        for t in parts[1:]:
            _write(t, "")
        _write(parts[0], text)
        for br in [e for r in para.runs for e in r._r if e.tag in (qn("w:br"), qn("w:tab"))]:
            br.getparent().remove(br)
        word_build.set_direction(para)
    else:
        word_build.fill(para, text)


def _change(d, blocks: list, ch: WordChange) -> str:
    if ch.action == "replace_text":
        if not ch.find:
            raise FileError("برای replace_text متن find لازم است.")
        n = sum(_replace_in(p, ch.find, ch.text) for root in _parts(d) for p in root.iter(qn("w:p")))
        if not n:
            raise FileError(f"متن «{ch.find[:80]}» در سند نبود. متن دقیق را با word_read ببین.")
        return f"{n} مورد جایگزین شد"
    if ch.action == "append":
        if not ch.text.strip():
            raise FileError("متن (text) لازم است.")
        return f"{len(word_build.add_markdown(d, ch.text))} بلوک به آخر سند اضافه شد"

    if ch.action == "insert_after" and ch.block == 0:
        el = None
    elif 1 <= ch.block <= len(blocks):
        el = blocks[ch.block - 1]
        if el.getparent() is None:
            raise FileError(f"block {ch.block} در همین درخواست حذف شده است.")
    else:
        raise FileError(f"block {ch.block} نیست؛ سند {len(blocks)} بلوک دارد. شماره را از word_read بردار.")

    if ch.action == "insert_after":
        new = word_build.add_markdown(d, ch.text)
        if not new:
            raise FileError("متن (text) لازم است.")
        if el is None:
            for i, x in enumerate(new):
                d.element.body.insert(i, x)
        for x in new if el is not None else ():
            el.addnext(x)
            el = x
        return f"{len(new)} بلوک بعد از block {ch.block} اضافه شد"
    if ch.action == "delete_block":
        if el.find(f"{qn('w:pPr')}/{qn('w:sectPr')}") is not None:
            raise FileError(f"block {ch.block} مرز یک بخش (Section) سند است و حذفش صفحه‌بندی را خراب می‌کند. با set_paragraph متنش را خالی کن.")
        el.getparent().remove(el)
        return f"block {ch.block} حذف شد"
    is_table = el.tag == qn("w:tbl")
    if ch.action == "set_paragraph":
        if is_table:
            raise FileError(f"block {ch.block} جدول است؛ از set_table_cell استفاده کن.")
        _set_text(d, el, ch.text)
        return f"متن block {ch.block} عوض شد"

    if not is_table:
        raise FileError(f"block {ch.block} جدول نیست.")
    t = word_build.word_table(d, el)
    if ch.action == "set_table_cell":
        cells = t.rows[ch.row - 1].cells if 1 <= ch.row <= len(t.rows) else ()
        if not 1 <= ch.column <= len(cells):
            raise FileError(f"جدول {len(t.rows)} ردیف و {len(t.columns)} ستون دارد.")
        paras = cells[ch.column - 1].paragraphs
        _set_text(d, paras[0]._p, ch.text)
        if word_build.is_rtl_table(t):
            word_build.align_cell(paras[0])
        for p in paras[1:]:
            p._p.getparent().remove(p._p)
        return f"خانهٔ ({ch.row}, {ch.column}) عوض شد"
    if len(ch.values) > len(t.columns):
        raise FileError(f"جدول {len(t.columns)} ستون دارد، ولی {len(ch.values)} مقدار داده شده است.")
    cells = t.add_row().cells
    for cell, v in zip(cells, ch.values):
        word_build.fill(cell.paragraphs[0], v)
        if word_build.is_rtl_table(t):
            word_build.align_cell(cell.paragraphs[0])
    return "یک ردیف به جدول اضافه شد"


@tool(mcp)
def word_edit(
    file_id: FileId,
    changes: Annotated[list[WordChange], Field(min_length=1, description="تغییرها به ترتیب اجرا می‌شوند")],
) -> dict:
    """یک فایل Word موجود را ویرایش می‌کند و قالب آن را نگه می‌دارد: جایگزینی متن، عوض کردن یا حذف پاراگراف، افزودن متن، تغییر جدول.
    فایل اصلی دست نمی‌خورد؛ یک نسخهٔ جدید با file_id و لینک دانلود جدید ساخته می‌شود. download_url را در پاسخ به کاربر بنویس.

    کی استفاده شود: کاربر می‌خواهد متن یا جدول یک فایل Word عوض شود. اول با word_read شمارهٔ block یا متن دقیق را پیدا کن.
    کی استفاده نشود: فایل اکسل است (excel_edit)؛ فایل جدید لازم است (word_create)؛
    فایل PDF است: اول convert_to_word، بعد word_edit، و اگر کاربر PDF خواست آخر convert_to_pdf."""
    name, data = storage.load(file_id, ".docx", hint=NOT_WORD)
    d = _open(name, data)
    blocks = _blocks(d.element.body)
    done = [_change(d, blocks, ch) for ch in changes]
    return saved(name, word_build.dump(d), done=done)


def _pdf_page(d, page, grid) -> bool:
    """One PDF page in reading order: text above a table, the table, text below it. False = no text layer."""
    tp = page.get_textpage()
    if not tp.get_text_range().strip():
        return False
    tables, texts = parser.pdf_page(tp, grid)
    for n, text in enumerate(texts):
        for line in text.splitlines():
            word_build.fill(d.add_paragraph(), line)
        if n < len(tables) and any(c.text for r in tables[n].rows for c in r.values()):
            word_build.add_parsed_table(d, tables[n])
            d.add_paragraph()
    return True


@tool(mcp)
def convert_to_word(file_id: FileId) -> dict:
    """یک فایل PDF، اکسل، عکس، متن (txt/md) یا doc قدیمی را به Word (docx) تبدیل می‌کند و لینک دانلود می‌دهد. download_url را در پاسخ به کاربر بنویس.
    از PDF، متن و جدول‌ها منتقل می‌شوند؛ عکس‌ها و چیدمان دقیق صفحه نه. این را به کاربر بگو.

    کی استفاده شود: خروجی‌ای که کاربر می‌خواهد «ورد» است؛ مثل «این PDF را ورد کن» یا «این اکسل را در ورد بده».
    کی استفاده نشود: خروجی خواسته‌شده اکسل است (convert_to_excel) یا PDF است (convert_to_pdf)، حتی اگر فایل ورودی Word باشد."""
    name, data = storage.load(file_id)
    ext, out_name, warnings = Path(name).suffix.lower(), with_ext(name, ".docx"), []
    if ext == ".docx":
        raise FileError(f"«{name}» خودش Word است. برای تغییر، word_edit را صدا بزن.")
    if ext == ".doc":
        return saved(out_name, office.convert(name, data, "docx"))
    s = get_settings()
    d = word_build.new_document()
    if ext in (".txt", ".md", ".csv"):
        if ext == ".csv":
            raise FileError("برای CSV اول convert_to_excel و بعد convert_to_word را صدا بزن.")
        try:
            text = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            text = data.decode("cp1256", errors="replace")
        if ext == ".md":
            word_build.add_markdown(d, text)
        else:
            for line in text.splitlines():
                word_build.fill(d.add_paragraph(), line)
    elif ext == ".pdf":
        try:
            pages, grid = pypdfium2.PdfDocument(data), pdfplumber.open(io.BytesIO(data))
        except Exception as exc:
            raise FileError(f"«{name}» باز نشد؛ شاید خراب یا رمزدار باشد.") from exc
        with grid:
            for n, page in enumerate(pages, 1):
                if n > 1:
                    d.add_page_break()
                if not _pdf_page(d, page, grid.pages[n - 1]):
                    doc = parser.parse(name, data, s.ocr_langs, s.ocr_max_pages, {n}) if n <= s.ocr_max_pages else None
                    for line in doc.lines if doc else ():
                        word_build.fill(d.add_paragraph(), line.text)
                    if doc is None:
                        warnings.append(f"صفحهٔ {n} اسکن است و خوانده نشد (OCR فقط تا صفحهٔ {s.ocr_max_pages}).")
                    elif doc.lines:
                        warnings.append(f"صفحهٔ {n} با OCR خوانده شد؛ با اصل سند مقایسه شود.")
    else:
        if ext == ".xls":
            name, data = with_ext(name, ".xlsx"), office.convert(name, data, "xlsx")
        doc = parser.parse(name, data, s.ocr_langs, s.ocr_max_pages)
        warnings = doc.warnings
        for line in doc.lines:
            word_build.fill(d.add_paragraph(), line.text)
        for t in doc.tables:
            word_build.fill(d.add_paragraph(style="Heading 1"), t.place)
            word_build.add_parsed_table(d, t)
    return saved(out_name, word_build.dump(d), warnings)


app = make_app(mcp, "word-tools")
