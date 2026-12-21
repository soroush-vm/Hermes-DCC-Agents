"""Tests on a local folder; no file share needed."""

from __future__ import annotations

import io
import os
import time
import zipfile
from datetime import date

import docx
import openpyxl
import pytest
from openpyxl.drawing.image import Image as XLImage

from dcc_vpis import executor, planner
from dcc_vpis.config import Settings
from dcc_vpis.jalali import jalali_number
from dcc_vpis.storage import LocalStorage

DOC1 = "AISPC-10-910-VP-DTA-PM-0043-SCH-0001"
DOC2 = "AISPC-10-910-VP-DTA-PR-0043-DBA-0123"
NEW = "AISPC-10-910-VP-DTA-ME-0043-DSH-0999"
TQ = "AISPC-TQ-DTA-0001"
OUT = "921- Transmittal & Email"
REC = "921- Received"
MASTER = "921- VPIS.xlsx"  # the working file, in the project root

HEAD = ["No.", None, "DOCUMENT NO.", "DOCUMENT TITLE", None, None, None, "DISCIPLINE",
        "PLANNED ISSUE DATE(FIRST)\n(DD/MM/YYYY)", "PLANNED ISSUE DATE(FINAL)\n(DD/MM/YYYY)",
        "P.O.I (PSM )\n FINAL ISSUE", "P.O.I (PSM)\n FIRST ISSUE", "Weight Factor", "Class", None, None,
        "Doc. Rev.", "DTA~PSM", "ST."]
TRIP = ["DTA. TR", "Date", "PSM-COMMENTS", " Date", "ST."]


def _png() -> bytes:
    from PIL import Image
    buf = io.BytesIO()
    Image.new("RGB", (20, 20), "red").save(buf, "PNG")
    return buf.getvalue()


def make_master(path: str) -> None:
    wb = openpyxl.Workbook()
    cover = wb.active
    cover.title = "Cover"
    cover["L1"] = "ANDIMESHK IBN SINA PETROCHEMICAL COMPANY"
    cover.add_image(XLImage(io.BytesIO(_png())), "B2")  # the logo must survive
    ws = wb.create_sheet("VPIS")
    for i, h in enumerate(HEAD, start=2):
        ws.cell(2, i, h)
    c = 2 + len(HEAD)
    for _ in range(4):
        for h in TRIP:
            ws.cell(2, c, h)
            c += 1
    ws["A3"], ws["B3"], ws["D3"], ws["E3"], ws["I3"] = "مهندس الف", 1, DOC1, "TIME SCHEDULE FOR WTP", "PM"
    ws["R3"], ws["S3"], ws["T3"] = "A1", "DTA", "CODE 4"
    ws["U3"], ws["V3"], ws["W3"], ws["X3"], ws["Y3"] = "AISPC-10-VPIS-DTA_PSM-TR-0007", 14031214, "AISPC-10-VPIS-PSM_DTA-TR-0006", 14031220, "CODE 4"
    ws["B4"], ws["D4"], ws["E4"], ws["I4"], ws["O4"] = 2, DOC2, "Basis of design FOR WTP", "PR", "1A"
    # row 5 and 6 empty, then the TQ list
    ws["B7"], ws["D7"], ws["E7"] = 3, TQ, "Lamella"
    ws["U4"].fill = openpyxl.styles.PatternFill("solid", fgColor="FFFF00")
    if os.path.dirname(path):
        os.makedirs(os.path.dirname(path), exist_ok=True)
    wb.save(path)


def make_transmittal(path: str, tr: str, when: str, rows: list[tuple]) -> None:
    d = docx.Document()
    h = d.sections[0].header
    t = h.add_table(rows=2, cols=2, width=docx.shared.Cm(10))
    t.cell(0, 0).text, t.cell(0, 1).text = "Transmittal No.:", tr.replace("DTA_PSM", "DTA/PSM")
    t.cell(1, 0).text, t.cell(1, 1).text = "Transmittal Date:", when
    body = d.add_table(rows=1, cols=7)
    for i, x in enumerate(["Item", "Document No.", "Document Title", "Rev.", "*POI", "Size", "Sheet"]):
        body.rows[0].cells[i].text = x
    for n, (doc, title, rev, poi) in enumerate(rows, start=1):
        cells = body.add_row().cells
        for i, x in enumerate([str(n), doc, title, rev, poi, "A4", "3"]):
            cells[i].text = x
    os.makedirs(os.path.dirname(path), exist_ok=True)
    d.save(path)


@pytest.fixture
def env(tmp_path):
    root = tmp_path / "root"
    make_master(str(root / MASTER))
    s = Settings(storage="local", local_root=str(root), plan_dir=str(tmp_path / "plans"), _env_file=None)
    return root, s, LocalStorage(str(root))


def sheet(root):
    return openpyxl.load_workbook(root / MASTER, data_only=True)["VPIS"]


def test_jalali():
    assert jalali_number(date(2025, 3, 4)) == 14031214
    assert jalali_number(date(2026, 3, 21)) == 14050101
    assert jalali_number(date(2026, 12, 20)) == 14050929


def test_sent_existing_and_new_document(env):
    root, s, st = env
    tr = "AISPC-10-VPIS-DTA_PSM-TR-0503"
    make_transmittal(str(root / OUT / tr / f"{tr}.docx"), tr, "2026-12-20 10:15:00",
                     [(DOC1, "TIME SCHEDULE FOR WTP", "A2", "IFA")])
    tr2 = "AISPC-10-VPIS-DTA_PSM-TR-0504"
    make_transmittal(str(root / OUT / tr2 / f"{tr2}.docx"), tr2, "2026-12-20 11:00:00",
                     [(NEW, "MEMBRANE DATASHEET FOR WTP", "A0", "IFR")])

    plan = planner.plan_update(st, s)
    assert [g["doc_no"] for g in plan.groups] == [DOC1, NEW]
    planner.save_plan(plan, s)
    plan = executor.apply(plan, st, s)
    assert plan.status == "applied", plan.result

    ws = sheet(root)
    assert ws["R3"].value == "A2" and ws["S3"].value == "PSM"
    assert ws["Z3"].value == tr and ws["AA3"].value == 14050929  # second round trip
    assert ws["T3"].value == "CODE 4"  # row status is left until PSM answers
    # new document goes in the first empty row after the last VP document, not after the TQs
    assert ws["D5"].value == NEW and ws["E5"].value == "MEMBRANE DATASHEET FOR WTP"
    assert ws["I5"].value == "ME" and ws["M5"].value == "IFR" and ws["R5"].value == "A0"
    assert ws["U5"].value == tr2 and ws["V5"].value == 14050929
    assert ws["A5"].value is None and ws["B5"].value is None and ws["N5"].value is None  # left for people
    assert ws["D7"].value == TQ

    # the logo on the Cover sheet is still there, and only the VPIS sheet changed
    z = zipfile.ZipFile(root / MASTER)
    assert any(n.startswith("xl/media/") for n in z.namelist())
    backups = list((root / "_BACKUP" / "VPIS").iterdir())
    assert len(backups) == 1
    old = zipfile.ZipFile(backups[0])
    assert [n for n in z.namelist() if z.read(n) != old.read(n)] == ["xl/worksheets/sheet2.xml"]
    assert (root / "_LOG" / "vpis-log.csv").exists()

    # running again finds nothing new
    again = planner.plan_update(st, s)
    assert not again.groups and again.already == 2


def test_existing_cells_are_not_overwritten(env):
    root, s, st = env
    tr = "AISPC-10-VPIS-DTA_PSM-TR-0510"
    make_transmittal(str(root / OUT / tr / f"{tr}.docx"), tr, "2026-12-20 10:15:00",
                     [(DOC2, "ANOTHER TITLE", "B1", "IFA")])
    plan = planner.plan_update(st, s)
    fields = {c["ref"]: c["new"] for c in plan.changes()}
    assert "E4" not in fields and "O4" not in fields  # title and class already there
    assert fields["Q4"] == "B1"  # B revisions go in the column left of Doc. Rev.
    assert fields["M4"] == "IFA"  # P.O.I first issue was empty
    assert fields["U4"] == tr


def test_received_comment_with_code(env):
    root, s, st = env
    tr = "AISPC-10-VPIS-DTA_PSM-TR-0503"
    make_transmittal(str(root / OUT / tr / f"{tr}.docx"), tr, "2026-12-20 10:15:00",
                     [(DOC1, "TIME SCHEDULE FOR WTP", "A2", "IFA")])
    rec = root / REC / "AISPC-10-VPIS-PSM_DTA-TR-0450"
    rec.mkdir(parents=True)
    f = rec / f"{DOC1}-A2-CODE 2.pdf"
    f.write_bytes(b"%PDF-1.4")
    later = time.time() + 3 * 86400
    os.utime(f, (later, later))

    plan = planner.plan_update(st, s)
    assert [g["kind"] for g in plan.groups] == ["sent", "received"]
    plan = executor.apply(plan, st, s)
    ws = sheet(root)
    assert ws["Z3"].value == tr
    assert ws["AB3"].value == "AISPC-10-VPIS-PSM_DTA-TR-0450"
    assert ws["AD3"].value == "CODE 2" and ws["T3"].value == "CODE 2" and ws["S3"].value == "DTA"
    assert isinstance(ws["AC3"].value, int)


def test_received_without_open_round_trip_is_a_problem(env):
    root, s, st = env
    rec = root / REC / "AISPC-10-VPIS-PSM_DTA-TR-0451"
    rec.mkdir(parents=True)
    (rec / f"{DOC2}-A0.pdf").write_bytes(b"x")
    plan = planner.plan_update(st, s)
    assert not plan.groups
    assert "پاسخ PSM" in plan.problems[0]["reason"]


def test_apply_refuses_when_excel_is_open_or_changed(env):
    root, s, st = env
    tr = "AISPC-10-VPIS-DTA_PSM-TR-0503"
    make_transmittal(str(root / OUT / tr / f"{tr}.docx"), tr, "2026-12-20 10:15:00",
                     [(DOC1, "TIME SCHEDULE FOR WTP", "A2", "IFA")])
    plan = planner.plan_update(st, s)
    lock = root / "~$921- VPIS.xlsx"
    lock.write_bytes(b"")
    with pytest.raises(executor.PlanError):
        executor.apply(plan, st, s)
    lock.unlink()
    wb = openpyxl.load_workbook(root / MASTER)
    wb["VPIS"]["A10"] = "edited by hand"
    wb.save(root / MASTER)
    with pytest.raises(executor.PlanError):
        executor.apply(plan, st, s)


def test_transmittal_without_word_file_uses_file_names(env):
    root, s, st = env
    folder = root / OUT / "AISPC-10-VPIS-DTA_PSM-TR-0520"
    folder.mkdir(parents=True)
    (folder / f"{DOC2}-A1.pdf").write_bytes(b"not a real pdf")
    plan = planner.plan_update(st, s, "sent")
    g = plan.groups[0]
    assert g["doc_no"] == DOC2 and g["rev"] == "A1" and g["date"]


def test_old_transmittals_can_be_skipped(env):
    root, s, st = env
    tr = "AISPC-10-VPIS-DTA_PSM-TR-0100"
    make_transmittal(str(root / OUT / tr / f"{tr}.docx"), tr, "2025-06-01 10:00:00",
                     [(DOC2, "x", "A0", "IFA")])
    s2 = s.model_copy(update={"tr_out_from": 503})
    assert not planner.plan_update(st, s2).groups
    assert planner.plan_update(st, s2, tr=tr).groups  # asking for one by name still works


def test_blank_client_vpis_gets_tracking_columns(tmp_path):
    """The client's blank VPIS: header in row 9, no Doc. Rev. / DTA. TR columns, empty grid."""
    root = tmp_path / "root"
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "VPIS"
    for col, h in zip("ABELMNOPQRST", ["No.", "DOCUMENT NO.", "DOCUMENT TITLE", "DISCIPLINE",
                                        "PLANNED ISSUE DATE(FIRST)", "PLANNED ISSUE DATE(FINAL)",
                                        "P.O.I (PSM ) FINAL ISSUE", "P.O.I (PSM) FIRST ISSUE",
                                        "P.O.I (MC )\n FINAL ISSUE", "P.O.I (MC)\n FIRST ISSUE",
                                        "Weight Factor", "Class"]):
        ws[f"{col}9"] = h
    thin = openpyxl.styles.Side(style="thin")
    for r in range(10, 15):
        ws[f"T{r}"].border = openpyxl.styles.Border(left=thin, right=thin, top=thin, bottom=thin)
    path = root / "00-BASICS" / "921- Andimeshk Report-1405 09 16.xlsx"
    path.parent.mkdir(parents=True)
    wb.save(path)
    s = Settings(storage="local", local_root=str(root), plan_dir=str(tmp_path / "plans"), _env_file=None)
    template_bytes = path.read_bytes()
    st = LocalStorage(str(root))
    tr = "AISPC-10-VPIS-DTA_PSM-TR-0503"
    make_transmittal(str(root / OUT / tr / f"{tr}.docx"), tr, "2026-12-20 10:15:00",
                     [(DOC2, "Basis of design FOR WTP", "A0", "IFA")])
    plan = planner.plan_update(st, s)
    assert plan.create and plan.base.endswith("1405 09 16.xlsx")
    plan = executor.apply(plan, st, s)
    assert plan.status == "applied", plan.result
    assert path.read_bytes() == template_bytes  # 00-BASICS is only read
    work = root / "921- VPIS.xlsx"
    ws = openpyxl.load_workbook(work)["VPIS"]
    assert [ws.cell(9, c).value for c in range(21, 29)] == \
        ["Doc. Rev.", "DTA~PSM", "ST.", "DTA. TR", "Date", "PSM-COMMENTS", "Date", "ST."]
    assert ws["A10"].value == 1 and ws["B10"].value == DOC2 and ws["L10"].value == "PR"
    assert ws["P10"].value == "IFA" and ws["U10"].value == "A0" and ws["X10"].value == tr
    assert ws["Z12"].border.left.style == "thin"  # grid continues into the new columns

    # later changes go into the working file, not the template
    tr2 = "AISPC-10-VPIS-DTA_PSM-TR-0504"
    make_transmittal(str(root / OUT / tr2 / f"{tr2}.docx"), tr2, "2026-12-21 09:00:00",
                     [(DOC2, "Basis of design FOR WTP", "A1", "IFA")])
    plan = planner.plan_update(st, s)
    assert not plan.create and plan.base == "921- VPIS.xlsx"
    assert executor.apply(plan, st, s).status == "applied"
    ws = openpyxl.load_workbook(work)["VPIS"]
    assert ws["U10"].value == "A1" and ws["AC10"].value == tr2  # second round trip block added
    assert path.read_bytes() == template_bytes


def test_master_inside_basics_is_refused(env):
    root, s, st = env
    s2 = s.model_copy(update={"vpis_master": "00-BASICS/x.xlsx"})
    plan = planner.plan_update(st, s2)
    assert "00-BASICS" in plan.problems[0]["reason"]
