from pathlib import Path

import pytest

from dcc_filing import executor, naming, planner
from dcc_filing.config import Settings
from dcc_filing.storage import LocalStorage

DOC = "AISPC-10-910-VP-DTA-PR-0043-DBA-0123"
SCH = "AISPC-10-910-VP-DTA-PM-0043-SCH-0001"
OUT = "921- Transmittal & Email"


def touch(root: Path, rel: str, data: bytes = b"x"):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(data)


@pytest.fixture
def env(tmp_path):
    root = tmp_path / "Test Agent DCC"
    for d in ("00-BASICS", "OURS-INPUTS", "VENDOR-INPUTS", OUT):
        (root / d).mkdir(parents=True)
    s = Settings(storage="local", local_root=str(root), plan_dir=str(tmp_path / "plans"),
                 _env_file=None)
    return root, s, LocalStorage(str(root))


def test_naming():
    f = naming.parse_our_file(f"{DOC}-A0.PDF")
    assert f and f.key == f"{DOC}-A0" and f.ext == "pdf" and not f.is_reply
    assert naming.parse_our_file(f"{DOC}-B1-reply.docx").is_reply
    assert naming.parse_our_file("DBA-0123-A0.pdf") is None
    assert naming.parse_our_file(f"{DOC}.pdf") is None
    assert naming.tr_out_number("AISPC-10-VPIS-DTA_PSM-TR-0007") == 7
    assert naming.tr_in_number("AISPC-10-VPIS-PSM_DTA-TR-0012 comments") == 12


def test_ours_new_transmittals(env):
    root, s, st = env
    touch(root, f"{OUT}/AISPC-10-VPIS-DTA_PSM-TR-0001/{DOC}-A0/{DOC}-A0.pdf")
    touch(root, f"OURS-INPUTS/{DOC}-A1.pdf", b"pdf")
    touch(root, f"OURS-INPUTS/{DOC}-A1.docx", b"word")
    touch(root, f"OURS-INPUTS/{SCH}-A0.pdf")
    touch(root, f"OURS-INPUTS/{SCH}-A0.xer")
    touch(root, f"OURS-INPUTS/{SCH}-A0.xlsx")
    touch(root, "OURS-INPUTS/bad name.pdf")
    touch(root, "OURS-INPUTS/Thumbs.db")

    plan = planner.plan_ours(st, s)
    trs = {g["key"]: g["tr"] for g in plan.groups}
    assert sorted(trs.values()) == ["AISPC-10-VPIS-DTA_PSM-TR-0002", "AISPC-10-VPIS-DTA_PSM-TR-0003"]
    assert [p["path"] for p in plan.problems] == ["OURS-INPUTS/bad name.pdf"]
    planner.save_plan(plan, s)

    done = executor.apply(planner.load_plan(plan.id, s), st, s)
    assert done.status == "applied"
    tr2 = root / OUT / trs[f"{DOC}-A1"] / f"{DOC}-A1"
    assert (tr2 / f"{DOC}-A1.pdf").read_bytes() == b"pdf"
    assert (tr2 / f"{DOC}-A1.docx").exists()
    tr3 = root / OUT / trs[f"{SCH}-A0"] / f"{SCH}-A0"
    assert sorted(p.name for p in tr3.iterdir()) == [f"{SCH}-A0.pdf", f"{SCH}-A0.xer", f"{SCH}-A0.xlsx"]
    assert (root / "OURS-INPUTS/bad name.pdf").exists()
    log = (root / "_LOG/filing-log.csv").read_text()
    assert log.count("\n") == 6  # header + 5 files

    with pytest.raises(executor.PlanError):  # same plan cannot run twice
        executor.apply(planner.load_plan(plan.id, s), st, s)


def test_ours_rules(env):
    root, s, st = env
    touch(root, f"{OUT}/AISPC-10-VPIS-DTA_PSM-TR-0001/{DOC}-A0/{DOC}-A0.pdf")
    touch(root, f"OURS-INPUTS/{DOC}-A0.pdf")        # already sent
    touch(root, f"OURS-INPUTS/{SCH}-A0.xer")        # no pdf
    plan = planner.plan_ours(st, s)
    assert plan.ops == [] and len(plan.problems) == 2

    s2 = s.model_copy(update={"tr_start": 503})
    plan = planner.plan_ours(st, s2, allow_duplicate=True)
    assert plan.groups[0]["tr"] == "AISPC-10-VPIS-DTA_PSM-TR-0503"


def test_stale_plan(env):
    root, s, st = env
    touch(root, f"OURS-INPUTS/{DOC}-A0.pdf", b"1")
    plan = planner.plan_ours(st, s)
    (root / f"OURS-INPUTS/{DOC}-A0.pdf").write_bytes(b"changed")
    with pytest.raises(executor.PlanError):
        executor.apply(plan, st, s)
    assert (root / f"OURS-INPUTS/{DOC}-A0.pdf").exists()


def test_vendor(env):
    root, s, st = env
    pkg = "VENDOR-INPUTS/AISPC-10-VPIS-PSM_DTA-TR-0005"
    touch(root, f"{pkg}/AISPC-10-VPIS-PSM_DTA-TR-0005.pdf")
    touch(root, f"{pkg}/comments/{DOC}-A0 CRS.xlsx")
    touch(root, "VENDOR-INPUTS/AISPC-10-VPIS-PSM_DTA-TR-0006.pdf")
    touch(root, "VENDOR-INPUTS/any file.pdf")
    plan = planner.plan_vendor(st, s)
    assert not plan.problems
    executor.apply(plan, st, s)
    rec = root / "921- Received"
    assert (rec / "AISPC-10-VPIS-PSM_DTA-TR-0005/comments" / f"{DOC}-A0 CRS.xlsx").exists()
    assert (rec / "AISPC-10-VPIS-PSM_DTA-TR-0006/any file.pdf").exists()
    assert list((root / "VENDOR-INPUTS").iterdir()) == []


def test_vendor_existing_target_keeps_both(env):
    root, s, st = env
    touch(root, "921- Received/AISPC-10-VPIS-PSM_DTA-TR-0005/a.pdf", b"old")
    touch(root, "VENDOR-INPUTS/AISPC-10-VPIS-PSM_DTA-TR-0005/a.pdf", b"new")
    plan = planner.plan_vendor(st, s)
    done = executor.apply(plan, st, s)
    files = sorted(p.name for p in (root / "921- Received/AISPC-10-VPIS-PSM_DTA-TR-0005").iterdir())
    assert len(files) == 2 and "a.pdf" in files
    assert (root / "921- Received/AISPC-10-VPIS-PSM_DTA-TR-0005/a.pdf").read_bytes() == b"old"
    assert done.result["renamed"]


def test_vendor_loose_without_tr(env):
    root, s, st = env
    touch(root, "VENDOR-INPUTS/x.pdf")
    plan = planner.plan_vendor(st, s)
    assert plan.ops == [] and plan.problems


def test_api(env, monkeypatch):
    root, s, st = env
    from fastapi.testclient import TestClient
    from dcc_filing import api
    s = s.model_copy(update={"api_key": "k"})
    api.app.dependency_overrides[api.get_settings] = lambda: s
    monkeypatch.setattr(api, "_storage", st)
    c = TestClient(api.app)
    touch(root, f"OURS-INPUTS/{DOC}-A0.pdf")
    assert c.post("/plans", json={"source": "ours"}).status_code == 401
    h = {"Authorization": "Bearer k"}
    r = c.post("/plans", json={"source": "ours"}, headers=h).json()
    assert r["moves"] == 1 and "TR-0001" in r["summary"]
    r2 = c.post(f"/plans/{r['plan_id']}/apply", headers=h).json()
    assert r2["status"] == "applied"
    ops = {op["operationId"] for p in c.get("/openapi.json").json()["paths"].values() for op in p.values()}
    assert ops == {"inputs_list", "filing_plan", "filing_apply"}


def test_smb_paths(monkeypatch):
    import smbclient
    from dcc_filing.storage import SmbStorage
    seen = {}
    monkeypatch.setattr(smbclient, "register_session", lambda server, **kw: seen.update(server=server, **kw))
    st = SmbStorage("192.168.1.2", "pskda-1", "PUBLIC FOLDERS/New/Test Agent DCC", "dcc-agent", "pw", "DTA")
    assert seen["username"] == "DTA\\dcc-agent"
    assert st._unc("OURS-INPUTS/a b.pdf") == r"\\192.168.1.2\pskda-1\PUBLIC FOLDERS\New\Test Agent DCC\OURS-INPUTS\a b.pdf"
    with pytest.raises(ValueError):
        st._unc("../secret")
