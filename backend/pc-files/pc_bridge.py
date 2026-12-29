"""pc-bridge: connects the chat of a user to the small program (DanaPC) on that user's own computer.

The program calls this service and waits for work ("long polling"), so no port is opened on any PC:

  Hermes tool --POST /call--> pc-bridge --answer to GET /agent/next--> DanaPC on the user's PC
  file-tools <--POST /files-- pc-bridge <--POST /agent/jobs/<id>/file-- DanaPC

Connections are kept in memory, so run it with one worker (the Dockerfile does).
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import io
import logging
import secrets
import sqlite3
import time
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import unquote

import httpx
from fastapi import Depends, FastAPI, Header, HTTPException, Request
from PIL import Image, ImageOps
from pillow_heif import register_heif_opener
from pydantic import BaseModel, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

log = logging.getLogger("uvicorn.error")
register_heif_opener()  # the photos of phones (.heic)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    api_key: str = ""                              # Hermes sends this
    file_tools_url: str = "http://excel-tools:8013"
    file_tools_key: str = ""                       # API_KEY of file-tools
    data_dir: str = "/data"
    max_file_mb: int = 50                          # not more than MAX_UPLOAD_MB of file-tools
    code_minutes: int = 10                         # how long a connection code works
    poll_seconds: float = 25                       # how long one GET /agent/next waits
    pickup_seconds: float = 10                     # a PC that is on takes a job at once
    job_seconds: float = 120                       # how long the chat waits for the PC


settings = Settings()
# Pictures that file-tools does not take; they are stored there as PNG
OTHER_IMAGES = {".gif", ".bmp", ".tif", ".tiff", ".webp", ".heic", ".heif", ".avif", ".jfif"}
IMAGES = {".png", ".jpg", ".jpeg"} | OTHER_IMAGES
app = FastAPI(title="pc-bridge", version="0.1.0")


# ---------- What we remember ----------

@dataclass
class Job:
    kind: str
    args: dict
    done: asyncio.Future
    for_model: bool = False                        # a picture the model wants to see, not a file for file-tools
    id: str = field(default_factory=lambda: secrets.token_hex(16))


@dataclass
class Pc:
    """The live state of one user's computer."""
    jobs: list[Job] = field(default_factory=list)  # unfinished, oldest first
    last_seen: float = 0
    poll: int = 0                                  # number of the newest GET /agent/next
    wake: asyncio.Event = field(default_factory=asyncio.Event)


pcs: dict[str, Pc] = {}
codes: dict[str, tuple[str, float]] = {}           # connection code -> (user, expiry)


def db() -> sqlite3.Connection:
    Path(settings.data_dir).mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(Path(settings.data_dir) / "pc-bridge.db", isolation_level=None)
    # One PC per user; connecting another one replaces it. Only a hash of the PC's key is stored.
    con.execute("CREATE TABLE IF NOT EXISTS pcs (user TEXT PRIMARY KEY, key_hash TEXT UNIQUE, name TEXT, connected_at TEXT)")
    return con


def digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


# ---------- Who is calling ----------

def hermes(authorization: str = Header(default="")):
    if not settings.api_key:
        raise HTTPException(503, "API_KEY در فایل .env تنظیم نشده است.")
    if not secrets.compare_digest(authorization.encode(), f"Bearer {settings.api_key}".encode()):
        raise HTTPException(401, "کلید دسترسی درست نیست.")


def pc_user(authorization: str = Header(default="")) -> str:
    row = db().execute("SELECT user FROM pcs WHERE key_hash = ?",
                       (digest(authorization.removeprefix("Bearer ")),)).fetchone()
    if not row:
        raise HTTPException(401, "این کامپیوتر وصل نیست.")
    return row[0]


# ---------- For Hermes ----------

class CodeRequest(BaseModel):
    user: str = Field(min_length=1)


class CallRequest(CodeRequest):
    kind: str = Field(pattern="^(list|get|image)$")
    args: dict = {}


@app.get("/health")
def health():
    return {"ok": True}


@app.post("/code", dependencies=[Depends(hermes)])
async def new_code(req: CodeRequest):
    """A one-time code. The PC program that enters it is connected to this user."""
    now = time.time()
    for code, (user, expiry) in list(codes.items()):
        if user == req.user or expiry < now:
            del codes[code]
    letters = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"  # without the look-alikes I, O, 0 and 1
    code = "".join(secrets.choice(letters) for _ in range(8))
    codes[code] = (req.user, now + settings.code_minutes * 60)
    return {"code": f"{code[:4]}-{code[4:]}", "minutes": settings.code_minutes}


@app.post("/call", dependencies=[Depends(hermes)])
async def call(req: CallRequest):
    """Gives a job to the user's PC and waits for the result."""
    row = db().execute("SELECT name FROM pcs WHERE user = ?", (req.user,)).fetchone()
    if not row:
        raise HTTPException(409, "هنوز کامپیوتری به حساب این کاربر وصل نشده است. با pc_connect برایش کد بگیر.")
    pc = pcs.setdefault(req.user, Pc())
    offline = HTTPException(409, f"کامپیوتر «{row[0]}» الان آنلاین نیست. باید روشن باشد و برنامهٔ DanaPC روی آن اجرا شده باشد.")
    # A PC that is busy with a job does not poll, so unfinished jobs also count as online
    if not pc.jobs and time.time() - pc.last_seen > settings.poll_seconds + 15:
        raise offline
    see = req.kind == "image"  # for the PC this is the same as "get"
    if see and Path(str(req.args.get("path") or "").strip().strip("\"'")).suffix.lower() not in IMAGES:
        raise HTTPException(422, "این فایل تصویری نیست که بشود دید. برای فایل‌های دیگر از pc_get_file استفاده کن.")
    job = Job("get" if see else req.kind, req.args, asyncio.get_running_loop().create_future(), see)
    asked = time.time()
    pc.jobs.append(job)
    pc.wake.set()
    try:
        await asyncio.wait([job.done], timeout=settings.pickup_seconds)
        if not job.done.done() and pc.jobs[0] is job and pc.last_seen < asked:
            raise offline  # it was switched off a moment ago: nobody came for the job
        return await asyncio.wait_for(job.done, settings.job_seconds)
    except asyncio.TimeoutError:
        raise HTTPException(504, f"کامپیوتر «{row[0]}» به‌موقع جواب نداد. شاید خاموش شده یا فایل خیلی بزرگ است.")
    finally:
        if job in pc.jobs:
            pc.jobs.remove(job)


# ---------- For DanaPC ----------

class PairRequest(BaseModel):
    code: str
    name: str = Field(default="PC", max_length=100)


def forget(user: str) -> None:
    """Lets the waiting request of a removed PC return empty-handed."""
    if old := pcs.pop(user, None):
        old.poll += 1
        old.wake.set()


@app.post("/agent/pair")
async def pair(req: PairRequest):
    code = "".join(c for c in req.code.upper() if c.isalnum())
    user, expiry = codes.pop(code, ("", 0))
    if expiry < time.time():
        raise HTTPException(400, "کد درست نیست یا وقتش تمام شده است. در چت یک کد جدید بگیرید.")
    key = secrets.token_urlsafe(32)
    db().execute("INSERT OR REPLACE INTO pcs VALUES (?, ?, ?, datetime('now'))", (user, digest(key), req.name))
    forget(user)  # the previous PC of this user
    log.info("PC %r connected to user %s", req.name, user)
    return {"key": key}


@app.post("/agent/unpair")
async def unpair(user: str = Depends(pc_user)):
    db().execute("DELETE FROM pcs WHERE user = ?", (user,))
    forget(user)
    return {"ok": True}


@app.get("/agent/next")
async def next_job(request: Request, wait: bool = True, user: str = Depends(pc_user)):
    """Waits for a job (wait=false: answers at once, to test the connection). The program does one job at a time, so a job that is still unfinished when it
    asks again was lost on the way and is simply given again (jobs only read, so that is harmless)."""
    pc = pcs.setdefault(user, Pc())
    pc.poll += 1
    mine = pc.poll
    pc.wake.set()  # an older request that is still waiting (e.g. the PC slept) must not take the job
    pc.wake = asyncio.Event()
    pc.last_seen = time.time()
    if wait and not pc.jobs:
        try:
            await asyncio.wait_for(pc.wake.wait(), settings.poll_seconds)
        except asyncio.TimeoutError:
            pass
    if pc.poll != mine or not pc.jobs or await request.is_disconnected():
        return {"job": None}
    pc.last_seen = time.time()
    job = pc.jobs[0]
    return {"job": {"id": job.id, "kind": job.kind, "args": job.args, "max_mb": settings.max_file_mb}}


def find_job(job_id: str, user: str) -> Job:
    for job in pcs[user].jobs if user in pcs else []:
        if job.id == job_id and not job.done.done():
            pcs[user].last_seen = time.time()
            return job
    raise HTTPException(404, "این درخواست دیگر منتظر جواب نیست.")


def finish(job: Job, result: dict | None = None, error: str = "") -> None:
    if not job.done.done():
        if error:
            job.done.set_exception(HTTPException(422, error))
        else:
            job.done.set_result(result)


@app.post("/agent/jobs/{job_id}/result")
async def job_result(job_id: str, body: dict, user: str = Depends(pc_user)):
    finish(find_job(job_id, user), body.get("result") or {}, str(body.get("error") or ""))
    return {"ok": True}


def convert(data: bytes, form: str, max_side: int = 0) -> bytes:
    """The (first page of the) picture in another format, upright, and not larger than max_side."""
    with Image.open(io.BytesIO(data)) as img:
        if max_side:
            img.draft("RGB", (max_side, max_side))  # reads a large JPEG faster
        img = ImageOps.exif_transpose(img).convert("RGBA")
        if max_side:
            img.thumbnail((max_side, max_side))
        page = Image.new("RGB", img.size, "white")  # white behind transparent parts
        page.paste(img, mask=img.getchannel("A"))
    out = io.BytesIO()
    page.save(out, form, quality=88)
    return out.getvalue()


@app.post("/agent/jobs/{job_id}/file")
async def job_file(job_id: str, request: Request, x_file_name: str = Header(), user: str = Depends(pc_user)):
    """The PC sends the file here; it goes on to file-tools and the chat gets the file_id."""
    job = find_job(job_id, user)
    if job.kind != "get":
        raise HTTPException(400, "این درخواست فایل نمی‌خواهد.")
    name = unquote(x_file_name)
    data = bytearray()
    async for chunk in request.stream():
        data += chunk
        if len(data) > settings.max_file_mb * 1024 * 1024:
            finish(job, error=f"{name}: حجم فایل بیشتر از {settings.max_file_mb} مگابایت است.")
            raise HTTPException(413, "حجم فایل زیاد است.")
    size_kb, source = round(len(data) / 1024), hashlib.sha256(data).hexdigest()
    try:
        if job.for_model:
            small = await asyncio.to_thread(convert, bytes(data), "JPEG", 2048)
            finish(job, {"filename": name, "size_kb": size_kb, "jpeg": base64.b64encode(small).decode()})
            return {"ok": True}
        if Path(name).suffix.lower() in OTHER_IMAGES:
            data, name = await asyncio.to_thread(convert, bytes(data), "PNG"), name + ".png"
    except Exception as exc:  # Pillow raises many kinds for a damaged or huge picture
        log.info("picture %r: %r", name, exc)
        finish(job, error=f"تصویر «{name}» باز نشد. شاید خراب یا خیلی بزرگ است.")
        return {"ok": True}
    try:
        async with httpx.AsyncClient(timeout=60, trust_env=False) as client:
            r = await client.post(
                f"{settings.file_tools_url.rstrip('/')}/files",
                headers={"Authorization": f"Bearer {settings.file_tools_key}"},
                files={"file": (name, bytes(data))},
                # the same unchanged file of the same user keeps the same file_id
                data={"source_id": f"pc:{user}:{name}:{source}"})
        r.raise_for_status()
        saved = r.json()
    except httpx.HTTPStatusError as exc:
        finish(job, error=f"سرویس فایل‌ها «{name}» را قبول نکرد: {exc.response.status_code} {exc.response.text[:200]}")
    except (httpx.HTTPError, ValueError) as exc:
        finish(job, error=f"سرویس فایل‌ها جواب نداد: {type(exc).__name__}")
    else:
        finish(job, {"file_id": saved["file_id"], "filename": saved["filename"], "size_kb": size_kb})
        log.info("user %s: file %s from PC", user, saved["file_id"])
    return {"ok": True}
