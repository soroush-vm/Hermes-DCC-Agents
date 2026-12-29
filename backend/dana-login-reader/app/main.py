"""HTTP API for the Open WebUI tool."""

import hmac
import os
import time
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Header, HTTPException
from pydantic import BaseModel, Field

from .browser import Reader
from .config import ReaderError, load_sites

API_KEY = os.environ.get("READER_API_KEY", "")
if len(API_KEY) < 24:
    raise SystemExit("Set READER_API_KEY in .env to a random value (openssl rand -hex 32).")

CACHE_SECONDS = 300  # lets the model read a long page in parts without opening it again
reader = Reader(load_sites())
cache: dict[tuple, tuple[float, dict]] = {}


@asynccontextmanager
async def lifespan(_: FastAPI):
    await reader.browser()  # Fail at start, not at the first question, if the browser cannot run.
    yield
    await reader.close()


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


def authorized(authorization: str = Header(default="")) -> None:
    if not hmac.compare_digest(authorization.encode(), f"Bearer {API_KEY}".encode()):
        raise HTTPException(401)


class ReadRequest(BaseModel):
    url: str = Field(max_length=4000)
    offset: int = Field(default=0, ge=0)
    max_chars: int = Field(default=40_000, ge=1000, le=200_000)
    full_page: bool = False
    include_links: bool = False
    scroll: bool = False


@app.get("/health")
async def health():
    await reader.browser()
    return {"ok": True}


@app.get("/sites", dependencies=[Depends(authorized)])
async def sites():
    return {"ok": True, "sites": [{"name": s.name, "hosts": s.hosts} for s in reader.sites.values()]}


@app.post("/read", dependencies=[Depends(authorized)])
async def read(request: ReadRequest):
    url = request.url.strip()
    key = (url, request.full_page, request.include_links, request.scroll)
    now = time.monotonic()
    for old in [k for k, (saved, _) in cache.items() if now - saved > CACHE_SECONDS]:
        del cache[old]
    try:
        if request.offset and key in cache:
            page = cache[key][1]
        else:
            page = await reader.read(url, request.full_page, request.include_links, request.scroll)
            cache[key] = (time.monotonic(), page)
    except ReaderError as exc:
        return {"ok": False, "code": exc.code, "detail": exc.detail}

    text = page["text"]
    end = request.offset + request.max_chars
    return {
        "ok": True,
        **page,
        "text": text[request.offset : end],
        "total_chars": len(text),
        "next_offset": end if end < len(text) else None,
    }
