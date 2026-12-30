"""PDF service. Hermes connects to /mcp and gets four tools: pdf_read, pdf_edit, pdf_merge, convert_to_pdf."""

from __future__ import annotations

import io
import re
from pathlib import Path
from typing import Annotated, Literal

import openpyxl
from mcp.server import MCPServer
from PIL import Image, ImageOps
from pydantic import Field
from pypdf import PdfReader, PdfWriter

from . import office, parser, storage, word_build
from .config import get_settings
from .server import make_app, saved, tool
from .storage import FileError, with_ext

MAX_CHARS = 40_000
NOT_PDF = "اول با convert_to_pdf آن را به PDF تبدیل کن."
FileId = Annotated[str, Field(description="شناسهٔ ۳۲ حرفی فایل، از پیام کاربر یا خروجی ابزار قبلی")]
PAGES = "مثل «1-3,7»؛ شماره‌ها از 1"

mcp = MCPServer("pdf", instructions="خواندن فایل PDF، کار با صفحه‌های آن، ادغام و تبدیل به PDF.")


def _open(name: str, data: bytes) -> PdfReader:
    try:
        r = PdfReader(io.BytesIO(data))
        if r.is_encrypted and not r.decrypt(""):
            raise FileError(f"«{name}» رمز دارد. نسخهٔ بدون رمز لازم است.")
        len(r.pages)
        return r
    except FileError:
        raise
    except Exception as exc:
        raise FileError(f"«{name}» باز نشد؛ شاید خراب باشد.") from exc


def _pages(spec: str, total: int) -> list[int]:
    """'1-3,7' -> [1, 2, 3, 7], in the order that was written"""
    out: list[int] = []
    spec = spec.translate(str.maketrans("۰۱۲۳۴۵۶۷۸۹،", "0123456789,"))
    for part in filter(None, (x.strip() for x in spec.split(","))):
        m = re.fullmatch(r"(\d+)(?:\s*-\s*(\d+))?", part)
        if not m:
            raise FileError(f"«{part}» درست نیست؛ نمونه: 1-3,7")
        a, b = int(m[1]), int(m[2] or m[1])
        if not (1 <= a <= total and 1 <= b <= total):
            raise FileError(f"صفحهٔ «{part}» نیست؛ فایل {total} صفحه دارد.")
        out += range(a, b + 1) if a <= b else range(a, b - 1, -1)
    return out


def _dump(w: PdfWriter) -> bytes:
    out = io.BytesIO()
    w.write(out)
    return out.getvalue()


@tool(mcp)
def pdf_read(
    file_id: FileId,
    pages: Annotated[str, Field(description=PAGES + "؛ خالی = ۲۰ صفحهٔ اول")] = "",
) -> dict:
    """متن و جدول‌های یک فایل PDF را صفحه به صفحه می‌خواند. صفحه‌های اسکن‌شده با OCR فارسی و انگلیسی خوانده می‌شوند. عکس (png/jpg) را هم می‌خواند.

    کی استفاده شود: کاربر دربارهٔ محتوای یک PDF یا عکس سند سؤال یا خلاصه می‌خواهد.
    کی استفاده نشود: فایل Word (word_read) یا اکسل (excel_read) است؛ یا کاربر فایل خروجی می‌خواهد (convert_to_excel، convert_to_word).
    اگر next_page در خروجی بود، بقیه را با pages بخوان."""
    name, data = storage.load(file_id, ".pdf", ".png", ".jpg", ".jpeg", hint=NOT_PDF)
    s = get_settings()
    if not name.lower().endswith(".pdf"):
        doc = parser.parse(name, data, s.ocr_langs)
        return {"filename": name, "text": "\n".join(x.text for x in doc.lines), "warnings": doc.warnings}
    total = len(_open(name, data).pages)
    wanted = sorted(set(_pages(pages, total))) if pages.strip() else list(range(1, min(total, 20) + 1))
    doc = parser.parse(name, data, s.ocr_langs, s.ocr_max_pages, set(wanted))
    out: dict = {"filename": name, "total_pages": total, "pages": []}
    size, next_page = 0, None
    for n in wanted:
        place = f"page {n}"
        page = {"page": n, "text": "\n".join(x.text for x in doc.lines if x.place == place)}
        if tables := [[[row[c].text for c in sorted(row)] for row in t.rows] for t in doc.tables if t.place == place]:
            page["tables"] = tables
        size += len(str(page))
        if out["pages"] and size > MAX_CHARS:
            next_page = n
            break
        out["pages"].append(page)
    if next_page is None and not pages.strip() and total > wanted[-1]:
        next_page = wanted[-1] + 1
    if next_page:
        out["next_page"] = next_page
    if doc.warnings:
        out["warnings"] = doc.warnings
    return out


@tool(mcp)
def pdf_edit(
    file_id: FileId,
    keep_pages: Annotated[str, Field(description="فقط این صفحه‌ها بمانند، به همین ترتیب؛ " + PAGES + ". برای جابه‌جایی هم همین است، مثل «3,1,2»")] = "",
    delete_pages: Annotated[str, Field(description="این صفحه‌ها حذف شوند؛ " + PAGES)] = "",
    rotate: Annotated[Literal[0, 90, 180, 270], Field(description="چرخش ساعت‌گرد به درجه")] = 0,
    rotate_pages: Annotated[str, Field(description="کدام صفحه‌ها بچرخند (شماره در فایل اولیه)؛ خالی = همه")] = "",
) -> dict:
    """صفحه‌های یک PDF را ویرایش می‌کند: جدا کردن، حذف، جابه‌جایی و چرخاندن صفحه. فایل اصلی دست نمی‌خورد و نسخهٔ جدید ساخته می‌شود. download_url را در پاسخ به کاربر بنویس.

    کی استفاده شود: «صفحهٔ ۲ تا ۵ این PDF را جدا کن»، «صفحهٔ آخر را حذف کن»، «صفحه‌ها را بچرخان».
    کی استفاده نشود: متن داخل PDF باید عوض شود؛ آن کار با این ابزار شدنی نیست. به‌جایش: convert_to_word، بعد word_edit، بعد convert_to_pdf.
    برای چسباندن چند PDF به هم از pdf_merge استفاده کن."""
    name, data = storage.load(file_id, ".pdf", hint=NOT_PDF)
    reader = _open(name, data)
    total = len(reader.pages)
    if not (keep_pages.strip() or delete_pages.strip() or rotate):
        raise FileError("بگو کدام صفحه‌ها بمانند، حذف شوند یا بچرخند.")
    order = _pages(keep_pages, total) if keep_pages.strip() else list(range(1, total + 1))
    gone = set(_pages(delete_pages, total))
    turn = set(_pages(rotate_pages, total)) if rotate_pages.strip() else set(order)
    order = [n for n in order if n not in gone]
    if not order:
        raise FileError("با این تغییر هیچ صفحه‌ای نمی‌ماند.")
    w = PdfWriter()
    for n in order:
        page = w.add_page(reader.pages[n - 1])
        if rotate and n in turn:
            page.rotate(rotate)
    return saved(name, _dump(w), pages=len(order))


@tool(mcp)
def pdf_merge(
    file_ids: Annotated[list[str], Field(min_length=2, max_length=30, description="شناسهٔ فایل‌های PDF، به ترتیب قرار گرفتن")],
    filename: Annotated[str, Field(description="نام فایل خروجی")] = "merged.pdf",
) -> dict:
    """چند فایل PDF را به ترتیب به هم می‌چسباند و یک PDF می‌سازد. download_url را در پاسخ به کاربر بنویس.

    کی استفاده شود: «این PDFها را یکی کن».
    کی استفاده نشود: یکی از فایل‌ها Word، اکسل یا عکس است؛ اول هر کدام را با convert_to_pdf تبدیل کن."""
    w = PdfWriter()
    for fid in file_ids:
        w.append(_open(*storage.load(fid, ".pdf", hint=NOT_PDF)))
    return saved(with_ext(filename, ".pdf"), _dump(w), pages=len(w.pages))


def _fit_width(name: str, data: bytes) -> bytes:
    """A copy whose sheets print one page wide."""
    try:
        wb = openpyxl.load_workbook(io.BytesIO(data))
    except Exception as exc:
        raise FileError(f"«{name}» باز نشد؛ شاید خراب یا رمزدار باشد.") from exc
    for ws in wb.worksheets:
        ws.sheet_properties.pageSetUpPr = openpyxl.worksheet.properties.PageSetupProperties(fitToPage=True)
        ws.page_setup.fitToWidth, ws.page_setup.fitToHeight = 1, 0
        ws.page_setup.orientation = "landscape"
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


@tool(mcp)
def convert_to_pdf(
    file_id: FileId,
    fit_width: Annotated[bool, Field(description="فقط برای اکسل: هر شیت در عرض یک صفحهٔ افقی جا شود. اگر ستون‌ها بین چند صفحه پخش شدند روشن کن")] = False,
) -> dict:
    """یک فایل Word، اکسل، متن (txt/md) یا عکس را به PDF تبدیل می‌کند و لینک دانلود می‌دهد. download_url را در پاسخ به کاربر بنویس.

    کی استفاده شود: خروجی‌ای که کاربر می‌خواهد «پی‌دی‌اف» است؛ مثل «این ورد را PDF کن» یا «این اکسل را پی‌دی‌اف کن».
    کی استفاده نشود: خروجی خواسته‌شده Word (convert_to_word) یا اکسل (convert_to_excel) است، حتی اگر فایل ورودی PDF باشد.
    برای ساخت PDF از متن گفتگو: word_create با filename که به .pdf ختم شود."""
    name, data = storage.load(file_id)
    ext = Path(name).suffix.lower()
    out_name = with_ext(name, ".pdf")
    if ext == ".pdf":
        raise FileError(f"«{name}» خودش PDF است.")
    if ext in (".png", ".jpg", ".jpeg"):
        try:
            im = ImageOps.exif_transpose(Image.open(io.BytesIO(data)))
            if im.mode in ("RGBA", "LA", "P"):  # transparent parts become white, not black
                im = im.convert("RGBA")
                im = Image.alpha_composite(Image.new("RGBA", im.size, "white"), im)
            out = io.BytesIO()
            im.convert("RGB").save(out, "PDF", resolution=150)
        except Exception as exc:
            raise FileError(f"عکس «{name}» باز نشد.") from exc
        return saved(out_name, out.getvalue())
    if ext in (".txt", ".md"):
        d = word_build.new_document()
        try:
            word_build.add_markdown(d, data.decode("utf-8-sig"))
        except UnicodeDecodeError:
            word_build.add_markdown(d, data.decode("cp1256", errors="replace"))
        name, data = "text.docx", word_build.dump(d)
    elif ext == ".csv":
        raise FileError("برای CSV اول convert_to_excel و بعد convert_to_pdf را صدا بزن.")
    elif fit_width and ext in (".xlsx", ".xlsm"):
        data = _fit_width(name, data)
    pdf = office.convert(name, data, "pdf")
    return saved(out_name, pdf, pages=len(_open(out_name, pdf).pages))


app = make_app(mcp, "pdf-tools")
