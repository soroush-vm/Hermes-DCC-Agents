"""The tool for Hermes (MCP), the HTTP API for the Open WebUI tool, and the login page for people."""

import asyncio
import hmac
import json
import os
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated, Literal

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.responses import HTMLResponse, JSONResponse, Response
from mcp.server import MCPServer
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import BaseModel, Field

from .browser import Reader
from .config import ReaderError, load_sites
from .login import LoginDesk
from .messages import WARNING, explain
from .parsnamad import DASHBOARD, daily_file

API_KEY = os.environ.get("READER_API_KEY", "")
if len(API_KEY) < 24:
    raise SystemExit("Set READER_API_KEY in .env to a random value (openssl rand -hex 32).")

CACHE_SECONDS = 300  # lets the model read a long page in parts without opening it again
PUBLIC_URL = os.environ.get("PUBLIC_URL", "").rstrip("/")
LOGIN_HTML = Path(__file__).with_name("login.html").read_text(encoding="utf-8")
# After these a person can help by signing in on the login page.
PERSON_CAN_HELP = {
    "manual_login_needed", "captcha", "otp_needed", "no_credentials", "form_not_found",
    "login_blocked", "login_not_kept", "page_error", "site_check",
}  # fmt: skip

reader = Reader(load_sites())
desk = LoginDesk(reader)
cache: dict[tuple, tuple[float, dict]] = {}


@asynccontextmanager
async def lifespan(_: FastAPI):
    await reader.browser()  # Fail at start, not at the first question, if the browser cannot run.
    tidy = asyncio.create_task(desk.tidy())
    async with mcp.session_manager.run():
        yield
    tidy.cancel()
    await reader.close()


app = FastAPI(lifespan=lifespan, docs_url=None, redoc_url=None, openapi_url=None)


def has_key(authorization: bytes) -> bool:
    return hmac.compare_digest(authorization, f"Bearer {API_KEY}".encode())


def authorized(authorization: str = Header(default="")) -> None:
    if not has_key(authorization.encode()):
        raise HTTPException(401)


class ReadRequest(BaseModel):
    url: str = Field(max_length=4000)
    offset: int = Field(default=0, ge=0)
    max_chars: int = Field(default=40_000, ge=1000, le=200_000)
    full_page: bool = False
    include_links: bool = False
    scroll: bool = False


def login_link(site) -> str:
    return f"{PUBLIC_URL}/login/{desk.link_token(site)}"


async def read_page(request: ReadRequest) -> dict:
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
        answer = {"ok": False, "code": exc.code, "detail": exc.detail}
        link = login_link(reader.site_for(url)) if exc.code in PERSON_CAN_HELP and PUBLIC_URL else ""
        if link:
            answer["login_link"] = link
        return {**answer, "message_for_user": explain(exc.code, link)}

    text = page["text"]
    end = request.offset + request.max_chars
    return {
        "warning": WARNING,
        "ok": True,
        **page,
        "text": text[request.offset : end],
        "total_chars": len(text),
        "next_offset": end if end < len(text) else None,
    }


@app.get("/health")
async def health():
    await reader.browser()
    return {"ok": True}


@app.get("/sites", dependencies=[Depends(authorized)])
async def sites():
    return {"ok": True, "sites": [{"name": s.name, "hosts": s.hosts} for s in reader.sites.values()]}


@app.post("/read", dependencies=[Depends(authorized)])
async def read(request: ReadRequest):
    return await read_page(request)


class DayRequest(BaseModel):
    date: str = Field(pattern=r"^1[34]\d\d/\d\d/\d\d$")


@app.post("/parsnamad/daily", dependencies=[Depends(authorized)])
async def parsnamad_daily(request: DayRequest):
    """The zip that the panel of Pars Namad offers for one day, or JSON that says what went wrong."""
    try:
        data = await daily_file(reader, request.date)
    except ReaderError as exc:
        answer = {"ok": False, "code": exc.code, "detail": exc.detail, "form": getattr(exc, "form", "")}
        link = login_link(reader.site_for(DASHBOARD)) if exc.code in PERSON_CAN_HELP and PUBLIC_URL else ""
        return {**answer, "login_link": link, "message_for_user": explain(exc.code)}
    return Response(data, media_type="application/zip")


class LinkRequest(BaseModel):
    site: str


@app.post("/login-link", dependencies=[Depends(authorized)])
async def new_login_link(request: LinkRequest):
    site = reader.sites.get(request.site)
    if site is None:
        return {"ok": False, "code": "site_not_configured"}
    if not PUBLIC_URL:
        return {"ok": False, "code": "no_public_url"}
    return {"ok": True, "login_link": login_link(site)}


# ---------- the login page; the secret token in the address is the permission ----------


class Event(BaseModel):
    type: Literal["click", "wheel", "text", "key"]
    x: float = Field(default=0, ge=0, le=1)
    y: float = Field(default=0, ge=-5000, le=5000)
    text: str = Field(default="", max_length=500)


class Events(BaseModel):
    events: list[Event] = Field(max_length=50)


@app.get("/login/{token}")
async def login_page(token: str):
    return HTMLResponse(
        LOGIN_HTML,
        headers={
            "Cache-Control": "no-store",
            "Referrer-Policy": "no-referrer",
            "X-Frame-Options": "DENY",
            "Content-Security-Policy": "default-src 'none'; img-src data:; connect-src 'self'; "
            "style-src 'unsafe-inline'; script-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'",
        },
    )


@app.post("/login/{token}/look")
async def login_look(token: str):
    return await desk.look(token)


@app.post("/login/{token}/act")
async def login_act(token: str, request: Events):
    await desk.act(token, [event.model_dump() for event in request.events])
    return {"ok": True}


class Code(BaseModel):
    code: str = Field(min_length=1, max_length=30)


@app.post("/login/{token}/code")
async def login_code(token: str, request: Code):
    await desk.send_code(token, request.code)
    return {"ok": True}


@app.post("/login/{token}/reload")
async def login_reload(token: str):
    await desk.reload(token)
    return {"ok": True}


@app.post("/login/{token}/confirm")
async def login_confirm(token: str):
    return await desk.confirm(token)


# ---------- the tool for Hermes, over MCP ----------

mcp = MCPServer("login-reader", instructions="خواندن صفحه‌های سایت‌هایی که login لازم دارند.")
_HOSTS = ", ".join(host for site in reader.sites.values() for host in site.hosts)


@mcp.tool(
    structured_output=False,
    description=f"""Read a page of a website that needs a login. Always use this, not the web or browser tools, for: {_HOSTS}.
It signs in by itself when it can. Never ask the user for a password.
If the result has login_link, show the user message_for_user with the full link, exactly as it is, and stop. When they say that they signed in, call this again with the same url.
It only reads: it cannot click, fill in forms or download files.""",
)
async def read_login_page(
    url: Annotated[str, Field(description="Full address of the page.", max_length=4000)],
    offset: Annotated[int, Field(description="To continue a long page, pass next_offset of the last result.", ge=0)] = 0,
    full_page: Annotated[bool, Field(description="Include menus and footers, if expected content is missing.")] = False,
    include_links: Annotated[bool, Field(description="Include link addresses, to find the next page to read.")] = False,
    scroll: Annotated[bool, Field(description="Scroll down first, for lists that load while scrolling.")] = False,
) -> str:
    request = ReadRequest(url=url, offset=offset, full_page=full_page, include_links=include_links, scroll=scroll)
    return json.dumps(await read_page(request), ensure_ascii=False)


# /mcp asks for the key (see McpKey), so the library's localhost-only Host check is not needed.
mcp_app = mcp.streamable_http_app(
    stateless_http=True,
    json_response=True,
    transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
)


class McpKey:
    """Asks for the API key on /mcp, which is mounted and so not covered by Depends."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope["path"].startswith("/mcp"):
            if not has_key(dict(scope["headers"]).get(b"authorization", b"")):
                await JSONResponse({"detail": "Unauthorized"}, status_code=401)(scope, receive, send)
                return
        await self.app(scope, receive, send)


app.add_middleware(McpKey)
app.mount("/", mcp_app)
