"""Runs the real bridge and the real PC program together; only file-tools is a stand-in."""

import base64
import importlib.util
import io
import json
import os
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path

import httpx
import pytest
import uvicorn
from fastapi import FastAPI, File, Form, UploadFile
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import pc_bridge  # noqa: E402

HERMES = {"Authorization": "Bearer hermes-key"}
stored = {}
fake_file_tools = FastAPI()


@fake_file_tools.post("/files")
def files(file: UploadFile = File(), source_id: str = Form()):
    stored[source_id] = (file.filename, file.file.read())
    return {"file_id": f"id{list(stored).index(source_id)}", "filename": file.filename}


def serve(app):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(app, port=port, log_level="error"))
    threading.Thread(target=server.run, daemon=True).start()
    while not server.started:
        time.sleep(0.02)
    return f"http://127.0.0.1:{port}"


@pytest.fixture(scope="module")
def server():
    return serve(pc_bridge.app)


@pytest.fixture(autouse=True)
def settings(tmp_path, server, monkeypatch):
    if not hasattr(settings, "files"):
        settings.files = serve(fake_file_tools)
    stored.clear(), pc_bridge.pcs.clear(), pc_bridge.codes.clear()
    monkeypatch.setattr(pc_bridge, "settings", pc_bridge.Settings(
        _env_file=None, api_key="hermes-key", file_tools_url=settings.files, file_tools_key="f",
        data_dir=str(tmp_path / "bridge"), poll_seconds=1, pickup_seconds=2, job_seconds=8, max_file_mb=1))


class Computer:
    """One installation of the program with its own home folder."""

    def __init__(self, home, server):
        self.server, self.work = server, home / "کارها"
        (self.work / "sub").mkdir(parents=True)
        self.env = {**os.environ, "HOME": str(home), "APPDATA": str(home), "USERPROFILE": str(home)}
        self.dir = home / "DanaPC" if os.name == "nt" else home / ".config" / "danapc"
        self.dir.mkdir(parents=True)
        self.process = None

    def connect(self, user, folders=None):
        code = httpx.post(f"{self.server}/code", headers=HERMES, json={"user": user}).json()["code"]
        self.key = httpx.post(f"{self.server}/agent/pair", json={"code": code.lower(), "name": "PC"}).json()["key"]
        self.write(server=self.server, key=self.key, folders=[str(self.work)] if folders is None else folders)
        self.process = subprocess.Popen([sys.executable, str(ROOT / "pc-app/dana_pc.py"), "--background"], env=self.env)
        self.wait_for("online")

    def write(self, **cfg):
        (self.dir / "config.json").write_text(json.dumps(cfg), "utf-8")

    def status(self):
        try:
            return json.loads((self.dir / "status.json").read_text("utf-8"))
        except (OSError, ValueError):
            return {}

    def wait_for(self, state):
        for _ in range(200):
            if self.status().get("state") == state:
                return
            time.sleep(0.05)
        raise AssertionError(self.status())


@pytest.fixture
def make(tmp_path, server):
    made = []

    def new(name="pc"):
        made.append(Computer(tmp_path / name, server))
        return made[-1]

    yield new
    for c in made:
        if c.process:
            c.process.kill()
            c.process.wait()


def call(server, user, kind, **args):
    r = httpx.post(f"{server}/call", headers=HERMES, json={"user": user, "kind": kind, "args": args}, timeout=30)
    return r.json() if r.status_code == 200 else (r.status_code, r.json()["detail"])


def test_get_and_list(make, server):
    pc = make()
    (pc.work / "گزارش.docx").write_bytes(b"word")
    (pc.work / "sub" / "كنترل پروژه_1403.xlsx").write_bytes(b"x" * 5000)  # Arabic kaf, as on many PCs
    (pc.work / "~$گزارش.docx").write_bytes(b"lock")
    (pc.work / "a.exe").write_bytes(b"no")
    pc.connect("mah")
    path = str(pc.work / "گزارش.docx")
    got = call(server, "mah", "get", path=f'"{path}"')
    assert got == {"file_id": "id0", "filename": "گزارش.docx", "size_kb": 0}
    assert list(stored.values()) == [("گزارش.docx", b"word")]
    assert call(server, "mah", "get", path=path)["file_id"] == "id0"          # unchanged: same id
    (pc.work / "گزارش.docx").write_bytes(b"new")
    assert call(server, "mah", "get", path="گزارش.docx")["file_id"] == "id1"   # changed, relative path
    assert call(server, "mah", "list") == {"allowed_folders": [str(pc.work)]}
    listed = call(server, "mah", "list", path=str(pc.work))
    assert [f["path"] for f in listed["files"]] == [path] and listed["folders"] == [str(pc.work / "sub")]
    found = call(server, "mah", "list", search="1403 کنترل")["files"]
    assert len(found) == 1 and call(server, "mah", "get", path=found[0]["path"])["size_kb"] == 5
    assert pc.status()["last_file"] == found[0]["path"]


def test_only_allowed_folders(make, server, tmp_path):
    pc = make()
    secret = tmp_path / "secret.txt"
    secret.write_text("no")
    (tmp_path / "pc" / "کارها2").mkdir()
    (tmp_path / "pc" / "کارها2" / "a.txt").write_text("no")
    bad = [str(secret), str(pc.work / ".." / ".." / "secret.txt"), str(tmp_path / "pc" / "کارها2" / "a.txt"),
           "../../secret.txt", "/etc/passwd"]
    if os.name == "nt":
        bad += [r"\\evil\share\a.docx"]
    else:
        (pc.work / "link.txt").symlink_to(secret)
        (pc.work / "linkdir").symlink_to(tmp_path)
        bad += [str(pc.work / "link.txt"), str(pc.work / "linkdir" / "secret.txt")]
    pc.connect("mah")
    for path in bad:
        status, message = call(server, "mah", "get", path=path)
        assert status == 422 and "مجاز نیست" in message, path
    assert call(server, "mah", "list", path=str(tmp_path))[0] == 422
    assert not stored
    pc.write(server=server, key=pc.key, folders=[])      # the user removes the folder: works at once
    time.sleep(1.2)
    assert "پوشه‌ای را مجاز" in call(server, "mah", "get", path=str(secret))[1]


def test_bad_files(make, server):
    pc = make()
    (pc.work / "big.pdf").write_bytes(b"x" * (1024 * 1024 + 1))
    (pc.work / "a.exe").write_bytes(b"x")
    pc.connect("mah")
    for path, expect in (("big.pdf", "حجم"), ("a.exe", "پشتیبانی"), ("nope.pdf", "پیدا نشد"), ("sub", "پوشه است")):
        status, message = call(server, "mah", "get", path=str(pc.work / path))
        assert status == 422 and expect in message


def picture(form, size=(3000, 1500)):
    out = io.BytesIO()
    Image.new("RGB", size, "red").save(out, form)
    return out.getvalue()


def test_pictures(make, server):
    pc = make()
    data = {"a.png": picture("PNG"), "b.JPG": picture("JPEG"), "c.webp": picture("WEBP"), "d.TIFF": picture("TIFF", (90, 40)),
            "e.svg": b"<svg/>", "f.gif": picture("GIF"), "g.bmp": picture("BMP", (90, 40)), "h.avif": picture("AVIF"),
            "نقشه سایت.heic": picture("HEIF")}
    for name, content in data.items():
        (pc.work / name).write_bytes(content)
    (pc.work / "bad.png").write_bytes(b"x")
    (pc.work / "a.txt").write_text("x")
    pc.connect("mah")
    listed = [Path(f["path"]).name for f in call(server, "mah", "list", path=str(pc.work))["files"]]
    assert sorted(listed) == sorted([*data, "bad.png", "a.txt"])
    assert len(call(server, "mah", "list", search="نقشه")["files"]) == 1
    for name in data:
        seen = call(server, "mah", "image", path=str(pc.work / name))
        if name == "e.svg":
            assert seen[0] == 422
            continue
        with Image.open(io.BytesIO(base64.b64decode(seen["jpeg"]))) as img:
            assert img.format == "JPEG" and max(img.size) <= 2048 and img.getpixel((5, 5))[0] > 200, name
    assert not stored                                                    # looking stores nothing
    assert call(server, "mah", "get", path="b.JPG")["filename"] == "b.JPG"
    assert call(server, "mah", "get", path="c.webp")["filename"] == "c.webp.png"
    assert Image.open(io.BytesIO(list(stored.values())[-1][1])).size == (3000, 1500)
    assert "باز نشد" in call(server, "mah", "image", path="bad.png")[1]
    assert "تصویری نیست" in call(server, "mah", "image", path="a.txt")[1]
    assert "مجاز نیست" in call(server, "mah", "image", path="/etc/x.png")[1]
    for i in range(250):
        (pc.work / f"0{i}.webp").write_bytes(b"x")
    (pc.work / "z.docx").write_bytes(b"x")
    listed = call(server, "mah", "list", path=str(pc.work))
    assert len(listed["files"]) == 200 and "note" in listed
    assert "z.docx" in [Path(f["path"]).name for f in listed["files"]]


def test_each_user_gets_own_pc(make, server):
    a, b = make("a"), make("b")
    for pc, text in ((a, "A"), (b, "B")):
        (pc.work / "x.txt").write_text(text)
    a.connect("ali"), b.connect("sara")
    call(server, "ali", "get", path="x.txt")
    call(server, "sara", "get", path="x.txt")
    assert [v[1] for v in stored.values()] == [b"A", b"B"]
    assert call(server, "sara", "get", path=str(a.work / "x.txt"))[0] == 422
    assert call(server, "nobody", "list")[0] == 409


def test_jobs_at_the_same_time(make, server):
    pc = make()
    for i in range(6):
        (pc.work / f"{i}.txt").write_text(str(i))
    pc.connect("mah")
    out = {}
    threads = [threading.Thread(target=lambda i=i: out.update({i: call(server, "mah", "get", path=f"{i}.txt")})) for i in range(6)]
    [t.start() for t in threads], [t.join() for t in threads]
    assert all(out[i]["filename"] == f"{i}.txt" for i in range(6))


def test_lost_job_is_given_again_and_old_poll_does_not_take_it(server):
    code = httpx.post(f"{server}/code", headers=HERMES, json={"user": "mah"}).json()["code"]
    key = {"Authorization": "Bearer " + httpx.post(f"{server}/agent/pair", json={"code": code}).json()["key"]}
    polls = []
    old = threading.Thread(target=lambda: polls.append(httpx.get(f"{server}/agent/next", headers=key).json()))
    old.start(), time.sleep(0.2)
    assert httpx.get(f"{server}/agent/next?wait=false", headers=key).json() == {"job": None}
    old.join()
    assert polls == [{"job": None}]
    answer = []
    caller = threading.Thread(target=lambda: answer.append(call(server, "mah", "list")))
    caller.start()
    first = httpx.get(f"{server}/agent/next", headers=key).json()["job"]
    again = httpx.get(f"{server}/agent/next", headers=key).json()["job"]
    assert first["id"] == again["id"]
    httpx.post(f"{server}/agent/jobs/{first['id']}/result", headers=key, json={"result": {"ok": 1}})
    caller.join()
    assert answer == [{"ok": 1}]
    assert httpx.post(f"{server}/agent/jobs/{first['id']}/result", headers=key, json={}).status_code == 404


def test_codes_keys_and_replacing(make, server):
    assert httpx.post(f"{server}/code", json={"user": "mah"}).status_code == 401
    assert httpx.post(f"{server}/call", headers={"Authorization": "Bearer x"}, json={"user": "m", "kind": "list"}).status_code == 401
    assert httpx.get(f"{server}/agent/next").status_code == 401
    assert httpx.post(f"{server}/agent/pair", json={"code": "WRONG"}).status_code == 400
    code = httpx.post(f"{server}/code", headers=HERMES, json={"user": "mah"}).json()["code"]
    assert httpx.post(f"{server}/agent/pair", json={"code": code}).status_code == 200
    assert httpx.post(f"{server}/agent/pair", json={"code": code}).status_code == 400  # one time only
    first, second = make("1"), make("2")
    first.connect("mah")
    second.connect("mah")
    first.wait_for("removed")
    assert first.process.wait(5) == 0
    assert json.loads((first.dir / "config.json").read_text("utf-8"))["key"] == ""
    second.write(server=server, key="", folders=[])                                   # "disconnect" in the window
    httpx.post(f"{server}/agent/unpair", headers={"Authorization": f"Bearer {second.key}"})
    assert second.process.wait(5) == 0 and call(server, "mah", "list")[0] == 409


def test_offline(make, server):
    pc = make()
    pc.connect("mah")
    pc.process.kill()
    pc.process.wait()
    start = time.time()
    status, message = call(server, "mah", "list")        # switched off just now: not known yet, but no long wait
    assert status == 409 and "آنلاین نیست" in message and time.time() - start < 4
    pc_bridge.pcs["mah"].last_seen -= 60
    status, message = call(server, "mah", "list")
    assert status == 409 and "آنلاین نیست" in message
