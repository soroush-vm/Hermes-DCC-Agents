"""Tests on a local folder; no file share needed."""

from datetime import date, datetime

import openpyxl
import pytest
from fastapi.testclient import TestClient

from vpis_search import api, check, jalali, search
from vpis_search.config import Settings
from vpis_search.register import read_register
from vpis_search.service import VpisFile

TODAY = date(2026, 12, 28)  # 1405/10/07
FILE = "921- VPIS.xlsx"
DOC = "AISPC-10-910-VP-DTA-{}-0043-{}"
HEAD = [None, "No.", "DOCUMENT NO.", "DOCUMENT TITLE", "DISCIPLINE", "PLANNED ISSUE DATE(FIRST)\n(DD/MM/YYYY)",
        "PLANNED ISSUE DATE(FINAL)\n(DD/MM/YYYY)", "P.O.I (PSM )\n FINAL ISSUE", "P.O.I (PSM)\n FIRST ISSUE",
        "Weight Factor", "Class", None, None, "Doc. Rev.", "DTA~PSM", "ST."]
TRIP = ["DTA. TR", "Date", "PSM-COMMENTS", " Date", "ST."]


def ours(n):
    return f"AISPC-10-VPIS-DTA_PSM-TR-{n:04d}"


def theirs(n):
    return f"AISPC-10-VPIS-PSM_DTA-TR-{n:04d}"


def row(disc, serial, title, *, who="مهندس قادری", planned=None, void=None, rev=None, holder=None, st=None, trips=()):
    cells = [who, None, DOC.format(disc, serial), title, disc, planned, None, None, "IFA", None, "1A", void, None,
             rev, holder, st]
    return cells + [x for t in trips for x in t]


def good_rows():
    return [
        row("PM", "SCH-0001", "TIME SCHEDULE", rev="A1", holder="PSM", st="CODE 3",
            trips=[(ours(1), 14050501, theirs(1), 14050510, "CODE 3"), (ours(9), 14050820, None, None, None)]),
        row("ME", "DSH-0002", "MEMBRANE", who="مهندس مانی", rev="A0", holder="DTA", st="CODE 2",
            trips=[(ours(2), 14050601, theirs(2), 14050920, "CODE 2")]),
        row("PR", "PID-0003", "P&ID", rev="A0", st="CODE 1",
            trips=[(ours(3), 14050601, theirs(3), 14050620, "CODE 1")]),
        row("ST", "DWG-0004", "FOUNDATION", planned=datetime(2026, 1, 1)),
        row("ST", "DWG-0005", "OLD FOUNDATION", planned=datetime(2026, 1, 1), void="VOID"),
    ]


def save(folder, rows):
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "VPIS"
    ws.append([])
    ws.append([])
    for r, cells in enumerate([HEAD + TRIP * 2, *rows], start=2):
        for c, v in enumerate(cells, start=1):
            ws.cell(r, c, v)
    wb.save(folder / FILE)
    return (folder / FILE).read_bytes()


@pytest.fixture
def reg(tmp_path):
    return read_register(save(tmp_path, good_rows()), "VPIS")


def found(reg, **kw):
    return [d.doc_no[-8:] for d in search.search(reg, TODAY, **kw)]


def test_jalali_both_ways():
    for g, n in ((date(2025, 3, 4), 14031214), (date(2026, 3, 21), 14050101), (date(2025, 3, 20), 14031230)):
        assert jalali.to_number(g) == n and jalali.to_date(n) == g
    for bad in (14041230, 14050732, 140550718, "1404 05 08", "-", None, 14051301):
        assert jalali.to_date(bad) is None


@pytest.mark.parametrize("kw, want", [
    ({"state": "with_psm"}, ["SCH-0001"]),
    ({"state": "with_psm", "min_days": 31}, ["SCH-0001"]),
    ({"state": "with_psm", "min_days": 60}, []),
    ({"state": "with_dta"}, ["DSH-0002"]),
    ({"state": "approved"}, ["PID-0003"]),
    ({"state": "not_sent"}, ["DWG-0004"]),
    ({"state": "void"}, ["DWG-0005"]),
    ({"late": True}, ["DWG-0004"]),
    ({"status": "CODE 3"}, ["SCH-0001"]),
    ({"query": "foundation"}, ["DWG-0004", "DWG-0005"]),
    ({"query": "TR-0009"}, ["SCH-0001"]),
    ({"query": "DTA/PSM-TR-0002"}, ["DSH-0002"]),
    ({"query": "ماني"}, ["DSH-0002"]),  # Arabic ي
    ({"responsible": "قادری", "discipline": "pr"}, ["PID-0003"]),
    ({"sent_from": 14050801, "sent_to": 14050830}, ["SCH-0001"]),
])
def test_search(reg, kw, want):
    assert found(reg, **kw) == want


def test_good_file_has_no_issue(reg):
    assert check.check(reg, TODAY) == []
    assert check.left_empty(reg)["Weight Factor"] == 4  # counted, not a mistake


def test_check_finds_each_mistake(tmp_path):
    rows = good_rows()
    rows[1][4], rows[1][13], rows[1][14] = "PR", "X1", "PSM"   # E4, N4, O4
    rows[2][17], rows[2][20] = 14050732, "CODE 9"              # R5, U5
    rows[2][15] = "CODE 1"
    rows[3][5], rows[3][10] = 45837, "9"                       # F6, K6
    rows.append(row("PM", "SCH-0001", "AGAIN"))                # C8
    rows.append(row("PM", "SCH-1", "BAD NUMBER"))              # C9
    rows.append(row("PM", "SCH-0010", "ORDER", holder="DTA", st="CODE 3",
                    trips=[(theirs(5), 14050601, ours(5), 14050520, "CODE 3")]))
    got = {(i.rule, i.cell) for i in check.check(read_register(save(tmp_path, rows), "VPIS"), TODAY)}
    assert got == {
        ("discipline", "E4"), ("revision", "N4"), ("holder", "O4"), ("date", "R5"), ("status", "U5"),
        ("status_match", "P5"), ("planned_date", "F6"), ("value", "K6"), ("duplicate", "C8"), ("doc_number", "C9"),
        ("transmittal", "Q10"), ("transmittal", "S10"), ("date_order", "T10"),
    }


def test_file_made_by_dcc_vpis(tmp_path):
    """The client's blank form has No. in column A and no column for B revisions."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "VPIS"
    for _ in range(8):
        ws.append(["form"])
    ws.append(["No.", "DOCUMENT NO.", "DOCUMENT TITLE", "DISCIPLINE", "PLANNED ISSUE DATE(FIRST)", "Weight Factor",
               "Class", "Doc. Rev.", "DTA~PSM", "ST.", *TRIP])
    ws.append([1, DOC.format("ME", "DSH-0999"), "MEMBRANE", "ME", None, None, "1A", "B0", "PSM", None, ours(1), 14050929])
    wb.save(tmp_path / FILE)
    reg = read_register((tmp_path / FILE).read_bytes(), "VPIS")
    assert check.check(reg, TODAY) == [] and found(reg, state="with_psm") == ["DSH-0999"]
    assert "PLANNED" in search.empty_columns_fa(reg, True, "") and "مسئول" in search.empty_columns_fa(reg, False, "x")


def test_weight_only_when_all_filled(tmp_path):
    rows = good_rows()
    for r in rows:
        r[9] = 0.1
    issues = check.check(read_register(save(tmp_path, rows), "VPIS"), TODAY)
    assert [i.rule for i in issues] == ["weight"]


def test_api_and_reload(tmp_path, monkeypatch):
    save(tmp_path, good_rows())
    s = Settings(storage="local", local_root=str(tmp_path), api_key="k", _env_file=None)
    monkeypatch.setattr(api, "get_settings", lambda: s)
    f = VpisFile(s)
    api.app.dependency_overrides[api.vpis_file] = lambda: f
    try:
        c = TestClient(api.app)
        assert c.post("/search", json={}).status_code == 401
        c.headers["Authorization"] = "Bearer k"
        assert c.post("/search", json={}).json()["total"] == 5
        one = c.post("/search", json={"query": "sch-0001"}).json()
        assert "1405/05/01" in one["summary"] and FILE in one["source"]
        assert c.post("/check", json={}).json()["errors"] == 0
        assert c.post("/check", json={"rule": "nope"}).status_code == 422
        save(tmp_path, good_rows()[:2])  # saved again: the new content is read
        assert c.post("/search", json={}).json()["total"] == 2
        ops = {o["operationId"] for p in c.get("/openapi.json").json()["paths"].values() for o in p.values()}
        assert ops == {"vpis_search", "vpis_check"}
        (tmp_path / FILE).unlink()
        assert c.post("/search", json={}).status_code == 404
    finally:
        api.app.dependency_overrides.clear()
