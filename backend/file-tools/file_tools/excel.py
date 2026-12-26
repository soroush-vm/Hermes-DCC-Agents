"""Excel service. Hermes connects to /mcp and gets four tools: excel_read, excel_create, excel_edit, convert_to_excel."""

from __future__ import annotations

import csv
import datetime as dt
import io
import re
import zipfile
from copy import copy
from pathlib import Path
from typing import Annotated, Literal

import openpyxl
from mcp.server import MCPServer
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter, range_boundaries
from pydantic import BaseModel, Field

from . import excel_build, office, parser, storage
from .config import get_settings
from .server import make_app, saved, tool
from .storage import FileError, with_ext

EXCEL = (".xlsx", ".xlsm")
MAX_CHARS = 40_000  # one answer to the agent
NOT_EXCEL = "اول با convert_to_excel آن را به اکسل تبدیل کن."

Value = str | int | float | bool | None
FileId = Annotated[str, Field(description="شناسهٔ ۳۲ حرفی فایل، از پیام کاربر یا خروجی ابزار قبلی")]

mcp = MCPServer("excel", instructions="خواندن، ساختن، ویرایش و تبدیل فایل‌های اکسل (xlsx).")


def _open(name: str, data: bytes, **kw):
    try:
        return openpyxl.load_workbook(io.BytesIO(data), keep_vba=name.lower().endswith(".xlsm"), **kw)
    except Exception as exc:
        raise FileError(f"«{name}» باز نشد؛ شاید خراب یا رمزدار باشد.") from exc


def _sheet(wb, name: str):
    if not name:
        return wb.worksheets[0]
    if name not in wb.sheetnames:
        raise FileError(f"شیت «{name}» نیست. شیت‌ها: {'، '.join(wb.sheetnames)}")
    if wb[name] not in wb.worksheets:
        raise FileError(f"«{name}» شیت نمودار است و خانه ندارد.")
    return wb[name]


def _plain(v):
    if isinstance(v, dt.datetime) and v.time() == dt.time():
        v = v.date()
    return v if isinstance(v, (str, int, float, bool)) else str(v)


@tool(mcp)
def excel_read(
    file_id: FileId,
    sheet: Annotated[str, Field(description="نام شیت؛ خالی = شیت اول")] = "",
    cell_range: Annotated[str, Field(description="محدوده مثل A1:F50؛ خالی = همهٔ شیت")] = "",
    max_rows: Annotated[int, Field(ge=1, le=1000, description="حداکثر تعداد ردیف پر در این خروجی")] = 200,
) -> dict:
    """محتوای یک فایل اکسل را می‌خواند: فهرست شیت‌ها و مقدار خانه‌ها با آدرس ستون و ردیف.

    کی استفاده شود: کاربر دربارهٔ محتوای یک فایل اکسل (xlsx) سؤال دارد، یا قبل از excel_edit برای پیدا کردن آدرس خانه‌ها.
    کی استفاده نشود: فایل Word (word_read) یا PDF (pdf_read) است؛ یا کاربر فقط تبدیل فایل را می‌خواهد (convert_to_excel).
    اگر next_row در خروجی بود، بقیهٔ ردیف‌ها را با cell_range از همان ردیف بخوان."""
    name, data = storage.load(file_id, *EXCEL, hint=NOT_EXCEL)
    values, formulas = _open(name, data, data_only=True), _open(name, data)
    ws = _sheet(formulas, sheet)
    shown = values[ws.title]
    c1, r1, c2, r2 = 1, 1, ws.max_column, ws.max_row
    if cell_range:
        try:
            a, b, c, d = range_boundaries(cell_range.replace("$", "").upper())
        except ValueError:
            raise FileError(f"محدودهٔ «{cell_range}» درست نیست؛ نمونه: A1:F50")
        c1, r1, c2, r2 = a or 1, b or 1, min(c or c2, c2), min(d or r2, r2)
    rows, size, next_row = [], 0, None
    for r in range(r1, r2 + 1):
        row = {}
        for c in range(c1, c2 + 1):
            raw = ws.cell(r, c).value
            if raw is None:
                continue
            v = shown.cell(r, c).value
            # A formula that Excel has not calculated yet has no value; show the formula itself
            row[get_column_letter(c)] = _plain(raw if v is None else v)
        if not row:
            continue
        size += len(str(row))
        if len(rows) >= max_rows or (rows and size > MAX_CHARS):
            next_row = r
            break
        rows.append({"row": r, **row})
    out = {"filename": name, "sheets": [{"name": s.title, "size": s.dimensions} for s in formulas.worksheets],
           "sheet": ws.title, "rows": rows}
    if merged := [str(m) for m in ws.merged_cells.ranges][:50]:
        out["merged_cells"] = merged
    if next_row:
        out["next_row"] = next_row
    return out


class NewSheet(BaseModel):
    name: str = Field(description="نام شیت، حداکثر ۳۱ حرف")
    rows: list[list[Value]] = Field(description="ردیف‌ها از بالا به پایین؛ ردیف اول سرستون‌هاست. متنی که با = شروع شود فرمول است")


SHEET_BAD = re.compile(r"[\[\]:*?/\\]")


def _title(name: str) -> str:
    return SHEET_BAD.sub("-", name).strip("' ")[:31] or "Sheet"


def _put(cell, v) -> None:
    if isinstance(v, str):
        v = excel_build.ILLEGAL_CHARACTERS_RE.sub("", v)
        if len(v) > 32767:
            raise FileError("متن یک خانهٔ اکسل نمی‌تواند بیشتر از ۳۲۷۶۷ حرف باشد.")
    cell.value = v


@tool(mcp)
def excel_create(
    filename: Annotated[str, Field(description="نام فایل خروجی، مثل گزارش.xlsx")],
    sheets: Annotated[list[NewSheet], Field(min_length=1, description="شیت‌ها و محتوای آن‌ها")],
) -> dict:
    """یک فایل اکسل جدید از داده‌هایی که خودت داری (از گفتگو یا خروجی ابزارهای دیگر) می‌سازد و لینک دانلود می‌دهد. download_url را در پاسخ به کاربر بنویس.

    کی استفاده شود: کاربر می‌گوید «این‌ها را در اکسل بگذار» یا «یک جدول اکسل بساز».
    کی استفاده نشود: کاربر یک فایل Word یا PDF یا عکس داده و اکسل آن را می‌خواهد (convert_to_excel)؛ یا فایل اکسل موجود باید عوض شود (excel_edit)."""
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for s in sheets:
        ws = wb.create_sheet(_title(s.name))
        widths: dict[int, int] = {}
        for r, values in enumerate(s.rows, 1):
            for c, v in enumerate(values, 1):
                cell = ws.cell(r, c)
                _put(cell, v)
                if r == 1:
                    cell.font, cell.fill = Font(bold=True, color="FFFFFF"), PatternFill("solid", fgColor="1F4E78")
                widths[c] = max(widths.get(c, 0), len(str(v if v is not None else "")))
        excel_build._finish(ws, widths, " ".join(str(v) for row in s.rows for v in row if isinstance(v, str)))
        ws.freeze_panes = "A2"
    return saved(with_ext(filename, ".xlsx"), _dump(wb))


def _dump(wb) -> bytes:
    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()


class ExcelChange(BaseModel):
    action: Literal["set_cells", "append_rows", "delete_rows", "replace_text",
                    "add_sheet", "rename_sheet", "delete_sheet"] = Field(description=(
        "set_cells: نوشتن خانه‌ها (cells) | append_rows: افزودن ردیف به آخر جدول (rows) | "
        "delete_rows: حذف count ردیف از row | replace_text: جایگزینی find با replace در متن خانه‌ها | "
        "add_sheet: شیت جدید به نام sheet | rename_sheet: تغییر نام sheet به new_name | delete_sheet: حذف sheet"))
    sheet: str = Field(default="", description="نام شیت؛ خالی = شیت اول (در replace_text یعنی همهٔ شیت‌ها)")
    cells: dict[str, Value] = Field(default_factory=dict, description='برای set_cells، مثل {"B2": 120, "C2": "=B2*2", "D2": null}')
    rows: list[list[Value]] = Field(default_factory=list, description="برای append_rows؛ هر ردیف از ستون A شروع می‌شود")
    row: int = Field(default=0, description="برای delete_rows: شمارهٔ اولین ردیف")
    count: int = Field(default=1, ge=1, description="برای delete_rows: تعداد ردیف")
    find: str = ""
    replace: str = ""
    new_name: str = ""


CELL = re.compile(r"[A-Z]{1,3}[1-9]\d{0,6}")


def _last_row(ws) -> int:
    """The last row that has a value; ws.max_row also counts rows that only have borders."""
    return next((r for r in range(ws.max_row, 0, -1) if any(c.value is not None for c in ws[r])), 0)


def _append(ws, rows) -> None:
    last = _last_row(ws)
    for i, values in enumerate(rows, last + 1):
        for c, v in enumerate(values, 1):
            cell = ws.cell(i, c)
            _put(cell, v)
            if last > 1 and not cell.has_style:  # look like the row above, but not like a header
                src = ws.cell(last, c)
                cell._style = copy(src._style)
    for t in ws.tables.values():
        c1, r1, c2, r2 = range_boundaries(t.ref)
        if r2 == last and not t.totalsRowCount:
            t.ref = f"{get_column_letter(c1)}{r1}:{get_column_letter(c2)}{last + len(rows)}"
            if t.autoFilter:
                t.autoFilter.ref = t.ref


def _delete_rows(wb, ws, row: int, count: int) -> None:
    if row < 1:
        raise FileError("برای delete_rows شمارهٔ ردیف (row) لازم است.")
    # openpyxl moves the values only. Formulas, merged cells and the like would point to the wrong rows.
    if any(c.data_type == "f" for s in wb.worksheets for r in s.iter_rows() for c in r):
        raise FileError("این فایل فرمول دارد و حذف ردیف آدرس فرمول‌ها را خراب می‌کند. "
                        "به‌جایش خانه‌های ردیف را با set_cells و مقدار null خالی کن، یا از کاربر بخواه ردیف را در Excel حذف کند.")
    if (ws.tables or ws.conditional_formatting or ws.data_validations.dataValidation or wb.defined_names
            or ws.auto_filter.ref or ws._images or ws._charts or any(m.max_row >= row for m in ws.merged_cells.ranges)):
        raise FileError("این شیت خانهٔ ادغام‌شده، جدول، فیلتر، عکس یا نمودار دارد و حذف ردیف آن را به هم می‌ریزد. "
                        "به‌جایش خانه‌ها را با set_cells و مقدار null خالی کن.")
    ws.delete_rows(row, count)


def _change(wb, ch: ExcelChange) -> str:
    if ch.action == "add_sheet":
        if not ch.sheet or _title(ch.sheet) in wb.sheetnames:
            raise FileError("برای add_sheet یک نام جدید در sheet بنویس.")
        ws = wb.create_sheet(_title(ch.sheet))
        for r in ch.rows:
            ws.append(r)
        return f"شیت «{ws.title}» اضافه شد"
    if ch.action == "replace_text":
        if not ch.find:
            raise FileError("برای replace_text متن find لازم است.")
        n = 0
        for ws in [_sheet(wb, ch.sheet)] if ch.sheet else wb.worksheets:
            for row in ws.iter_rows():
                for c in row:
                    if isinstance(c.value, str) and c.data_type != "f" and ch.find in c.value:
                        _put(c, c.value.replace(ch.find, ch.replace))
                        n += 1
        if not n:
            raise FileError(f"متن «{ch.find}» در هیچ خانه‌ای نبود.")
        return f"متن در {n} خانه جایگزین شد"
    if ch.action in ("rename_sheet", "delete_sheet") and not ch.sheet:
        raise FileError("نام شیت (sheet) لازم است.")
    ws = _sheet(wb, ch.sheet)
    if ch.action == "set_cells":
        if not ch.cells:
            raise FileError("برای set_cells خانه‌ها (cells) لازم است.")
        for ref, v in ch.cells.items():
            ref = ref.replace("$", "").upper()
            if not CELL.fullmatch(ref):
                raise FileError(f"آدرس خانهٔ «{ref}» درست نیست.")
            for m in ws.merged_cells.ranges:
                if ref in m and ref != m.coord.split(":")[0]:
                    raise FileError(f"{ref} داخل خانهٔ ادغام‌شدهٔ {m.coord} است؛ در {m.coord.split(':')[0]} بنویس.")
            _put(ws[ref], v)
        return f"{len(ch.cells)} خانه در «{ws.title}» نوشته شد"
    if ch.action == "append_rows":
        if not ch.rows:
            raise FileError("برای append_rows ردیف‌ها (rows) لازم است.")
        _append(ws, ch.rows)
        return f"{len(ch.rows)} ردیف به «{ws.title}» اضافه شد"
    if ch.action == "delete_rows":
        _delete_rows(wb, ws, ch.row, ch.count)
        return f"{ch.count} ردیف از ردیف {ch.row} حذف شد"
    if any(c.data_type == "f" and ws.title in str(c.value) for s in wb.worksheets for r in s.iter_rows() for c in r):
        raise FileError(f"فرمول‌هایی به شیت «{ws.title}» اشاره می‌کنند و با این تغییر خراب می‌شوند.")
    if ch.action == "rename_sheet":
        if not ch.new_name or _title(ch.new_name) in wb.sheetnames:
            raise FileError("یک نام جدید در new_name بنویس.")
        old, ws.title = ws.title, _title(ch.new_name)
        return f"نام «{old}» شد «{ws.title}»"
    if len(wb.worksheets) == 1:
        raise FileError("تنها شیت فایل را نمی‌شود حذف کرد.")
    wb.remove(ws)
    return f"شیت «{ws.title}» حذف شد"


def _losses(data: bytes) -> list[str]:
    """Things openpyxl does not write back."""
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        names = z.namelist()
        shapes = any(b"<xdr:sp" in z.read(n) or b"<xdr:cxnSp" in z.read(n) or b"<xdr:grpSp" in z.read(n)
                     for n in names if n.startswith("xl/drawings/drawing"))
    lost = [label for found, label in (
        (shapes, "شکل و کادر متن"),
        (any(n.lower().endswith((".emf", ".wmf")) for n in names), "عکس‌های EMF/WMF"),
        (any("slicer" in n.lower() for n in names), "Slicer")) if found]
    return [f"این موارد در نسخهٔ ویرایش‌شده نمی‌مانند: {'، '.join(lost)}. به کاربر بگو."] if lost else []


@tool(mcp)
def excel_edit(
    file_id: FileId,
    changes: Annotated[list[ExcelChange], Field(min_length=1, description="تغییرها به ترتیب اجرا می‌شوند")],
) -> dict:
    """یک فایل اکسل موجود را ویرایش می‌کند: نوشتن خانه و فرمول، افزودن یا حذف ردیف، جایگزینی متن، افزودن/تغییر نام/حذف شیت.
    فایل اصلی دست نمی‌خورد؛ یک نسخهٔ جدید با file_id و لینک دانلود جدید ساخته می‌شود. download_url را در پاسخ به کاربر بنویس.

    کی استفاده شود: کاربر می‌خواهد چیزی در یک فایل اکسل عوض، اضافه یا حذف شود. اول با excel_read آدرس خانه‌ها را پیدا کن.
    کی استفاده نشود: فایل Word است (word_edit)؛ فایل PDF است (pdf_edit)؛ فایل جدید لازم است (excel_create)؛
    یا موضوع، به‌روزرسانی اکسل جامع VPIS پروژه است (آن کار سرویس dcc-vpis است)."""
    name, data = storage.load(file_id, *EXCEL, hint=NOT_EXCEL)
    wb = _open(name, data)
    done = [_change(wb, ch) for ch in changes]
    return saved(name, _dump(wb), _losses(data), done=done)


def _csv(name: str, data: bytes) -> bytes:
    for enc in ("utf-8-sig", "cp1256"):
        try:
            text = data.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise FileError(f"نویسه‌های «{name}» خوانده نشد؛ آن را با UTF-8 ذخیره کنید.")
    try:
        dialect = csv.Sniffer().sniff(text[:5000], ",;\t|")
    except csv.Error:
        dialect = csv.excel
    wb = openpyxl.Workbook()
    ws, widths = wb.active, {}
    for r, row in enumerate(csv.reader(io.StringIO(text), dialect), 1):
        for c, v in enumerate(row, 1):
            excel_build._put(ws, r, c, v, numbers=True)
            widths[c] = max(widths.get(c, 0), len(v))
    excel_build._finish(ws, widths, text[:5000])
    return _dump(wb)


@tool(mcp)
def convert_to_excel(file_id: FileId) -> dict:
    """یک فایل Word، PDF، عکس، CSV یا xls قدیمی را به اکسل (xlsx) تبدیل می‌کند و لینک دانلود می‌دهد. download_url را در پاسخ به کاربر بنویس.
    از Word، PDF و عکس: هر جدول در یک شیت جدا، فیلدهای «برچسب: مقدار» در شیت Fields و همهٔ متن در شیت Text.

    کی استفاده شود: خروجی‌ای که کاربر می‌خواهد «اکسل» است؛ مثل «این ورد را اکسل کن» یا «جدول‌های این PDF را در اکسل بده».
    کی استفاده نشود: خروجی خواسته‌شده Word است (convert_to_word) یا PDF است (convert_to_pdf)، حتی اگر فایل ورودی اکسل باشد."""
    name, data = storage.load(file_id)
    ext = Path(name).suffix.lower()
    if ext in EXCEL:
        raise FileError(f"«{name}» خودش اکسل است. برای تغییر، excel_edit را صدا بزن.")
    out_name = with_ext(name, ".xlsx")
    if ext == ".csv":
        return saved(out_name, _csv(name, data))
    if ext == ".xls":
        return saved(out_name, office.convert(name, data, "xlsx"))
    if ext == ".doc":
        name, data = with_ext(name, ".docx"), office.convert(name, data, "docx")
    s = get_settings()
    doc = parser.parse(name, data, s.ocr_langs, s.ocr_max_pages)
    return saved(out_name, excel_build.build([doc]), doc.warnings,
                 tables=len(doc.tables), fields=len(doc.fields), text_lines=len(doc.lines))


app = make_app(mcp, "excel-tools")
