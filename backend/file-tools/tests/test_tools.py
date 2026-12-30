import io
import os
import shutil
import time

import docx
import openpyxl
import pytest
from docx.oxml.ns import qn
from fastapi.testclient import TestClient
from mcp.server.mcpserver.exceptions import ToolError
from PIL import Image
from pypdf import PdfReader, PdfWriter

from file_tools import config, excel, pdf, storage, word, word_build
from file_tools.excel import ExcelChange as X
from file_tools.word import WordChange as W

office = pytest.mark.skipif(not shutil.which("soffice"), reason="LibreOffice not installed")
KEY = {"Authorization": "Bearer k"}


@pytest.fixture(autouse=True)
def settings(tmp_path, monkeypatch):
    s = config.Settings(_env_file=None, api_key="k", data_dir=str(tmp_path), public_url="http://srv:8013")
    for m in (storage, excel, word, pdf, word_build):
        monkeypatch.setattr(m, "get_settings", lambda: s)
    monkeypatch.setattr("file_tools.server.get_settings", lambda: s)
    monkeypatch.setattr("file_tools.office.get_settings", lambda: s)
    return s


def dump(x) -> bytes:
    out = io.BytesIO()
    x.save(out)
    return out.getvalue()


def book(res):
    return openpyxl.load_workbook(io.BytesIO(storage.load(res["file_id"])[1]))


def paper(res):
    return docx.Document(io.BytesIO(storage.load(res["file_id"])[1]))


@pytest.fixture
def xlsx():
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "داده"
    for r in (["نام", "تعداد"], ["پمپ", 3], ["شیر", 5]):
        ws.append(r)
    return storage.save("فهرست.xlsx", dump(wb))


@pytest.fixture
def word_file():
    d = docx.Document()
    d.sections[0].header.paragraphs[0].text = "شماره: REV-A"
    d.add_heading("گزارش", 1)
    p = d.add_paragraph("پروژهٔ ")
    p.add_run("اندی").bold = True   # one word split over two runs
    p.add_run("مشک است")
    t = d.add_table(2, 2)
    t.cell(0, 0).merge(t.cell(0, 1)).text = "عنوان"
    t.cell(1, 0).text, t.cell(1, 1).text = "0042", "REV-A"
    d.add_paragraph("آخر")
    return storage.save("نامه.docx", dump(d))


# ---------- Excel ----------

def test_excel_read(xlsx):
    r = excel.excel_read(xlsx)
    assert r["rows"][1] == {"row": 2, "A": "پمپ", "B": 3}
    assert excel.excel_read(xlsx, cell_range="B2:B3")["rows"] == [{"row": 2, "B": 3}, {"row": 3, "B": 5}]
    assert excel.excel_read(xlsx, max_rows=1)["next_row"] == 2
    with pytest.raises(ToolError, match="داده"):
        excel.excel_read(xlsx, sheet="x")


def test_excel_edit_keeps_original(xlsx):
    r = excel.excel_edit(xlsx, [X(action="set_cells", cells={"b2": 7, "C2": "=B2*2", "C3": "0042"}),
                                X(action="append_rows", rows=[["لوله", 9]]),
                                X(action="replace_text", find="شیر", replace="ولو"),
                                X(action="add_sheet", sheet="دوم")])
    ws = book(r)["داده"]
    assert [c.value for c in ws[2]] == ["پمپ", 7, "=B2*2"] and ws["C3"].value == "0042"
    assert ws["A3"].value == "ولو" and ws["A4"].value == "لوله"
    assert r["file_id"] != xlsx and excel.excel_read(xlsx)["rows"][1]["B"] == 3
    assert excel.excel_read(r["file_id"])["rows"][1]["C"] == "=B2*2"


def test_excel_delete_rows(xlsx):
    r = excel.excel_edit(xlsx, [X(action="delete_rows", row=2)])
    assert [c.value for c in book(r)["داده"][2]] == ["شیر", 5]
    f = excel.excel_edit(xlsx, [X(action="set_cells", cells={"C1": "=B2"})])["file_id"]
    with pytest.raises(ToolError, match="فرمول"):
        excel.excel_edit(f, [X(action="delete_rows", row=2)])


def test_excel_append_skips_empty_bordered_rows_and_grows_table():
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.append(["a", "b"]), ws.append([1, 2])
    ws["A50"].border = openpyxl.styles.Border(left=openpyxl.styles.Side(style="thin"))
    ws.add_table(openpyxl.worksheet.table.Table(displayName="T", ref="A1:B2"))
    r = excel.excel_edit(storage.save("a.xlsx", dump(wb)), [X(action="append_rows", rows=[[3, 4]])])
    assert book(r).active["A3"].value == 3 and book(r).active.tables["T"].ref == "A1:B3"


def test_excel_merged_and_bad_cells():
    wb = openpyxl.Workbook()
    wb.active.merge_cells("A1:B1")
    f = storage.save("a.xlsx", dump(wb))
    with pytest.raises(ToolError, match="A1"):
        excel.excel_edit(f, [X(action="set_cells", cells={"B1": 1})])
    with pytest.raises(ToolError):
        excel.excel_edit(f, [X(action="set_cells", cells={"1B": 1})])


def test_excel_keeps_picture():
    wb = openpyxl.Workbook()
    wb.active.add_image(openpyxl.drawing.image.Image(io.BytesIO(png(Image.new("RGB", (9, 9), "red")))), "D4")
    r = excel.excel_edit(storage.save("a.xlsx", dump(wb)), [X(action="set_cells", cells={"A1": 1})])
    assert len(book(r).active._images) == 1 and "warnings" not in r


def test_excel_create():
    r = excel.excel_create("گزارش", [excel.NewSheet(name="a/b", rows=[["کد", "نام"], ["0042", "پمپ"]])])
    ws = book(r)["a-b"]
    assert r["filename"] == "گزارش.xlsx" and ws["A2"].value == "0042" and ws.sheet_view.rightToLeft
    assert r["download_url"].startswith("http://srv:8013/download/")


def test_word_and_csv_to_excel(word_file):
    r = excel.convert_to_excel(word_file)
    wb = book(r)
    assert r["tables"] == 1 and wb["Table 1"]["A2"].value == "0042"
    c = excel.convert_to_excel(storage.save("a.csv", "کد;نام\n0042;پمپ\n7;شير\n".encode("cp1256")))
    ws = book(c).active
    assert ws["A2"].value == "0042" and ws["A3"].value == 7 and ws["B2"].value == "پمپ"


# ---------- Word ----------

def test_word_read(word_file):
    r = word.word_read(word_file)
    assert r["header"] == ["شماره: REV-A"]
    assert [b["block"] for b in r["blocks"]] == [1, 2, 3, 4]
    assert r["blocks"][1]["text"] == "پروژهٔ اندیمشک است"
    assert r["blocks"][2]["table"] == [["عنوان", ""], ["0042", "REV-A"]]


def test_word_edit(word_file):
    r = word.word_edit(word_file, [
        W(action="replace_text", find="اندیمشک", text="ابن‌سینا"),
        W(action="replace_text", find="REV-A", text="REV-B"),
        W(action="delete_block", block=4),
        W(action="insert_after", block=1, text="پاراگراف **مهم**\n- مورد"),
        W(action="set_table_cell", block=3, row=2, column=1, text="0043"),
        W(action="add_table_row", block=3, values=["x", "y"]),
        W(action="append", text="| الف | ب |\n|---|---|\n| 1 | 2 |")])
    b = word.word_read(r["file_id"])
    assert b["header"] == ["شماره: REV-B"]
    assert [x.get("text", x.get("table")) for x in b["blocks"]] == [
        "گزارش", "پاراگراف مهم", "مورد", "پروژهٔ ابن‌سینا است",
        [["عنوان", ""], ["0043", "REV-B"], ["x", "y"]], [["الف", "ب"], ["1", "2"]]]
    runs = paper(r).paragraphs[3].runs
    assert runs[1].text == "ابن‌سینا" and runs[1].bold
    assert "اندیمشک" in word.word_read(word_file)["blocks"][1]["text"]


def test_word_edit_errors(word_file):
    for ch in (W(action="replace_text", find="نیست"), W(action="set_paragraph", block=3, text="x"),
               W(action="delete_block", block=99), W(action="set_table_cell", block=3, row=9, column=1)):
        with pytest.raises(ToolError):
            word.word_edit(word_file, [ch])


def test_word_create_is_rtl():
    r = word.word_create("نامه.docx", "# عنوان\nمتن **پررنگ** فارسی\nEnglish text")
    p = paper(r).paragraphs
    assert p[0].style.name == "Heading 1" and p[1]._p.pPr.find(qn("w:bidi")) is not None
    assert p[2]._p.pPr is None or p[2]._p.pPr.find(qn("w:bidi")) is None
    assert [x.text for x in p[1].runs if x.bold] == ["پررنگ"]


def test_new_word_look(settings):
    d = paper(word.word_create("a", "کار با LLMها و Rev. B0 (نسخه Word)\n\n| ردیف | مبلغ | کد |\n|---|---|---|\n"
                                    "| ۱ | -5 | Rev. (A) |\n| 2 | ۱۰ - ۲۰ | پمپ |"))
    runs = d.paragraphs[0].runs
    assert [r.text for r in runs if not r.font.rtl] == ["LLM", "Rev. B0", "Word"]
    fonts = d.styles.element.find(f"{qn('w:docDefaults')}//{qn('w:rFonts')}")
    assert (fonts.get(qn("w:cs")), fonts.get(qn("w:ascii"))) == ("B Nazanin", "Times New Roman")
    spacing = d.styles.element.find(f"{qn('w:docDefaults')}//{qn('w:spacing')}")
    assert spacing.get(qn("w:line")) == str(round(settings.word_line_spacing * 240))
    t = d.tables[0]
    assert word_build.is_rtl_table(t)
    for cell in (c for r in t.rows for c in r.cells):  # every cell starts at the right
        p = cell.paragraphs[0]
        assert p._p.pPr.find(qn("w:bidi")) is not None or p.alignment == 2, cell.text
    assert t.cell(1, 0).paragraphs[0].runs[0].font.name == "B Nazanin"


def test_edit_keeps_fonts_and_aligns_numbers():
    d = docx.Document()
    t = d.add_table(1, 2)
    t.table_direction = 1
    t.cell(0, 0).text, t.cell(0, 1).text = "نام", "7"
    f = storage.save("a.docx", dump(d))
    t = paper(word.word_edit(f, [W(action="add_table_row", block=1, values=["پمپ", "12"]),
                                 W(action="set_table_cell", block=1, row=1, column=2, text="8")])).tables[0]
    for r in t.rows:
        p = r.cells[1].paragraphs[0]
        assert p.alignment == 2 and p.runs[0].font.name is None


def test_excel_to_word(xlsx):
    t = paper(word.convert_to_word(xlsx)).tables[0]
    assert [c.text for c in t.rows[1].cells] == ["پمپ", "3"]


# ---------- PDF ----------

def blank_pdf(*widths):
    w = PdfWriter()
    for x in widths:
        w.add_blank_page(x, 100)
    return storage.save("p.pdf", dump_pdf(w))


def dump_pdf(w):
    out = io.BytesIO()
    w.write(out)
    return out.getvalue()


def pages(res):
    return PdfReader(io.BytesIO(storage.load(res["file_id"])[1])).pages


def test_pdf_edit_and_merge():
    f = blank_pdf(101, 102, 103, 104)
    assert [p.mediabox.width for p in pages(pdf.pdf_edit(f, keep_pages="3,1-2"))] == [103, 101, 102]
    r = pages(pdf.pdf_edit(f, delete_pages="۴", rotate=90, rotate_pages="2"))
    assert [p.rotation for p in r] == [0, 90, 0]
    assert len(pages(pdf.pdf_merge([f, f]))) == 8
    for kw in ({}, {"keep_pages": "9"}, {"delete_pages": "1-4"}, {"keep_pages": "a"}):
        with pytest.raises(ToolError):
            pdf.pdf_edit(f, **kw)


def test_pdf_locked():
    w = PdfWriter()
    w.add_blank_page(100, 100)
    w.encrypt("secret")
    with pytest.raises(ToolError, match="رمز"):
        pdf.pdf_read(storage.save("a.pdf", dump_pdf(w)))


@office
def test_word_to_pdf_and_back():
    f = word.word_create("a", "# گزارش\nمتن فارسی پروژه\n\n| کد | نام |\n|---|---|\n| 0042 | پمپ |\n\nپایان")["file_id"]
    p = pdf.convert_to_pdf(f)
    assert p["pages"] == 1
    r = pdf.pdf_read(p["file_id"])
    assert "متن فارسی پروژه" in r["pages"][0]["text"] and "0042" in str(r["pages"][0]["tables"])
    back = word.word_read(word.convert_to_word(p["file_id"])["file_id"])["blocks"]
    kinds = ["table" if "table" in b else b["text"] for b in back]
    assert kinds.index("table") < kinds.index("پایان") and kinds[0] == "گزارش"
    assert book(excel.convert_to_excel(p["file_id"]))["Table 1"].max_row == 2


@office
def test_codes_and_columns_survive_pdf():
    f = word.word_create("a", "مدرک AISPC-10-910-VP با Rev. B0 در 1405/09/16 رسید.\n\n"
                              "| شماره مدرک | عنوان | وضعیت |\n|---|---|---|\n| SCH-0042 | نقشهٔ پمپ | CODE 1 |")["file_id"]
    f = pdf.convert_to_pdf(f)["file_id"]
    page = pdf.pdf_read(f)["pages"][0]
    for code in ("مدرک AISPC-10-910-VP با Rev. B0 در 1405/09/16 رسید.",):
        assert code in page["text"]
    head, row = page["tables"][0]
    assert head[0] == "شماره مدرک" and row[0] == "SCH-0042" and row[1:] == ["نقشهٔ پمپ", "CODE 1"]
    f2 = word.word_create("a", "| شرح | بازه | مبلغ |\n|---|---|---|\n| پمپ | ۱۰ - ۲۰ | ۱۲٫۵۰۰ |")["file_id"]
    row = pdf.pdf_read(pdf.convert_to_pdf(f2)["file_id"])["pages"][0]["tables"][0][1]
    assert row == ["پمپ", "۱۰ - ۲۰", "۱۲٫۵۰۰"]
    ws = book(excel.convert_to_excel(f))["Table 1"]
    assert ws["A2"].value == "SCH-0042" and ws.sheet_view.rightToLeft


@office
def test_pdf_name_gives_a_real_pdf():
    r = word.word_create("گزارش.pdf", "# گزارش\nمتن")
    assert r["filename"] == "گزارش.pdf" and storage.load(r["file_id"])[1].startswith(b"%PDF")
    assert word.word_read(r["word_file_id"])["blocks"][0]["text"] == "گزارش"
    # A Word link whose end was changed to .pdf
    f = word.word_create("گزارش", "متن")["file_id"]
    c = TestClient(word.app)
    for _ in range(2):
        d = c.get(f"/download/{f}/x.pdf")
        assert d.content.startswith(b"%PDF") and d.headers["content-type"] == "application/pdf"
        assert ".pdf" in d.headers["content-disposition"]
    assert c.get(f"/download/{f}/x.docx").content.startswith(b"PK")


def test_open_webui_id(word_file):
    chat = "fcf1637e-6e4b-4a1d-b43e-f265af276dd8"
    with pytest.raises(ToolError, match="Open WebUI"):
        word.word_read(chat)
    storage.save("a.docx", storage.load(word_file)[1], chat)
    assert word.word_read(chat)["filename"] == "a.docx"
    assert TestClient(word.app).get(f"/download/{chat}/a.docx").status_code == 404  # only for the agent


@office
def test_wide_excel_fits_one_page():
    wb = openpyxl.Workbook()
    wb.active.append([f"column {i}" for i in range(40)])
    f = storage.save("a.xlsx", dump(wb))
    assert pdf.convert_to_pdf(f)["pages"] > 1 and pdf.convert_to_pdf(f, fit_width=True)["pages"] == 1


@office
def test_old_formats(xlsx):
    import pathlib
    import subprocess
    import tempfile
    with tempfile.TemporaryDirectory() as t:
        pathlib.Path(t, "a.xlsx").write_bytes(storage.load(xlsx)[1])
        subprocess.run(["soffice", f"-env:UserInstallation=file://{t}/p", "--headless", "--convert-to", "xls",
                        "--outdir", t, f"{t}/a.xlsx"], check=True, capture_output=True)
        old = storage.save("a.xls", pathlib.Path(t, "a.xls").read_bytes())
    assert book(excel.convert_to_excel(old)).active["A2"].value == "پمپ"
    with pytest.raises(ToolError):
        pdf.convert_to_pdf(storage.save("bad.docx", b""))


@pytest.mark.skipif(not shutil.which("tesseract"), reason="tesseract not installed")
def test_scan():
    from PIL import ImageDraw, ImageFont
    im = Image.new("RGB", (900, 160), "white")
    ImageDraw.Draw(im).text((20, 40), "TRANSMITTAL 505", fill="black", font=ImageFont.load_default(60))
    f = pdf.convert_to_pdf(storage.save("a.png", png(im)))["file_id"]
    assert "505" in pdf.pdf_read(f)["pages"][0]["text"]
    w = word.convert_to_word(f)
    assert "505" in str(word.word_read(w["file_id"])) and w["warnings"]


def png(im):
    b = io.BytesIO()
    im.save(b, "PNG")
    return b.getvalue()


# ---------- upload, download, keys ----------

def test_wrong_type_says_what_to_do(word_file, xlsx):
    with pytest.raises(ToolError, match="convert_to_excel"):
        excel.excel_read(word_file)
    with pytest.raises(ToolError, match="convert_to_word"):
        word.word_read(xlsx)
    for bad in ("../../etc/passwd", "0" * 32, ""):
        with pytest.raises(ToolError, match="شناسه"):
            pdf.pdf_read(bad)


def test_upload_download_auth(settings):
    c = TestClient(excel.app)
    assert c.post("/files", files={"file": ("a.csv", b"x")}).status_code == 401
    r = c.post("/files", headers=KEY, files={"file": ("../../گزارش.csv", b"a,b")}, data={"source_id": "chat1"}).json()
    again = c.post("/files", headers=KEY, files={"file": ("گزارش.csv", b"a,b")}, data={"source_id": "chat1"}).json()
    assert r == again and r["filename"] == "گزارش.csv"
    d = c.get(f"/download/{r['file_id']}/x")
    assert d.content == b"a,b" and "attachment" in d.headers["content-disposition"]
    assert c.get(f"/download/{'0' * 32}/x").status_code == 404
    assert c.post("/files", headers=KEY, files={"file": ("a.exe", b"x")}).status_code == 415
    settings.max_upload_mb = 0
    assert c.post("/files", headers=KEY, files={"file": ("a.csv", b"x")}).status_code == 413
    settings.api_key = ""
    assert c.post("/files", headers=KEY, files={"file": ("a.csv", b"x")}).status_code == 503


@pytest.mark.parametrize("path", ["/mcp", "/mcp/", "//mcp"])
def test_mcp_needs_key(path):
    body = {"jsonrpc": "2.0", "id": 1, "method": "tools/list"}
    assert TestClient(excel.app, raise_server_exceptions=False).post(path, json=body).status_code in (401, 404)


def test_old_files_removed(settings, xlsx):
    os.utime(storage.path_of(xlsx).parent, (time.time() - 8 * 86400,) * 2)
    storage.save("b.csv", b"x")
    with pytest.raises(storage.FileError):
        storage.path_of(xlsx)
