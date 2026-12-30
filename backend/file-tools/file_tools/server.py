"""What the three services have in common: the /mcp endpoint for Hermes, upload and download."""

from __future__ import annotations

import functools
import secrets
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import quote

from fastapi import Depends, FastAPI, File, Form, Header, HTTPException, UploadFile
from fastapi.responses import FileResponse, JSONResponse
from mcp.server import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from mcp.server.transport_security import TransportSecuritySettings

from . import office, storage
from .config import get_settings
from .parser import ParseError


OFFICE = (".docx", ".doc", ".xlsx", ".xlsm", ".xls")


def check_key(authorization: str) -> tuple[int, str] | None:
    key = get_settings().api_key
    if not key:
        return 503, "API_KEY در فایل .env تنظیم نشده است."
    if not secrets.compare_digest(authorization.encode(), f"Bearer {key}".encode()):
        return 401, "کلید دسترسی درست نیست."
    return None


def auth(authorization: str = Header(default="")):
    if problem := check_key(authorization):
        raise HTTPException(*problem)


def tool(mcp: MCPServer):
    """Registers a function as an MCP tool. Expected problems reach the agent as a readable message."""
    def register(fn):
        @functools.wraps(fn)
        def run(*args, **kwargs):
            try:
                return fn(*args, **kwargs)
            except (storage.FileError, ParseError) as exc:
                raise ToolError(str(exc)) from exc
        return mcp.tool(structured_output=False)(run)
    return register


def saved(name: str, data: bytes, warnings: list[str] | None = None, **extra) -> dict:
    """Stores a result and describes it to the agent."""
    file_id = storage.save(name, data)
    name = storage.path_of(file_id).name
    out = {"file_id": file_id, "filename": name,
           "download_url": f"{get_settings().public_url.rstrip('/')}/download/{file_id}/{quote(name)}", **extra}
    if warnings:
        out["warnings"] = warnings
    return out


class McpAuth:
    """Asks for the API key on /mcp (the MCP app is mounted, so FastAPI's Depends does not reach it)."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope["path"].startswith("/mcp"):
            header = dict(scope["headers"]).get(b"authorization", b"").decode("latin-1")
            if problem := check_key(header):
                await JSONResponse({"detail": problem[1]}, status_code=problem[0])(scope, receive, send)
                return
        await self.app(scope, receive, send)


def make_app(mcp: MCPServer, title: str) -> FastAPI:
    # The key protects /mcp, so the localhost-only Host check of the library is not needed
    mcp_app = mcp.streamable_http_app(stateless_http=True, json_response=True,
                                      transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False))

    @asynccontextmanager
    async def lifespan(_: FastAPI):
        async with mcp.session_manager.run():
            yield

    app = FastAPI(title=title, version="0.1.0", lifespan=lifespan)
    app.add_middleware(McpAuth)

    @app.get("/health", include_in_schema=False)
    def health():
        return {"ok": True}

    @app.post("/files", dependencies=[Depends(auth)], summary="آپلود فایل؛ خروجی file_id است")
    def upload(file: UploadFile = File(), source_id: str = Form(default="")):
        name = storage.clean_name(file.filename or "file")
        if Path(name).suffix.lower() not in storage.ALLOWED:
            raise HTTPException(415, f"{name}: این نوع فایل پشتیبانی نمی‌شود.")
        limit = get_settings().max_upload_mb
        data = file.file.read(limit * 1024 * 1024 + 1)
        if len(data) > limit * 1024 * 1024:
            raise HTTPException(413, f"{name}: حجم فایل بیشتر از {limit} مگابایت است.")
        file_id = storage.save(name, data, source_id)
        return {"file_id": file_id, "filename": storage.path_of(file_id).name}

    # No key here: the user opens this link in the browser. The random file_id protects it.
    @app.get("/download/{file_id}/{name}", summary="دانلود فایل")
    def download(file_id: str, name: str):
        try:
            path = storage.path_of(file_id)
            # The agent sometimes changes the end of a Word or Excel link to .pdf; give what the link says
            if name.lower().endswith(".pdf") and path.suffix.lower() in OFFICE:
                source = f"pdf of {file_id}"
                try:
                    path = storage.path_of(storage.source_file_id(source))
                except storage.FileError:
                    pdf = office.convert(path.name, path.read_bytes(), "pdf")
                    path = storage.path_of(storage.save(storage.with_ext(path.name, ".pdf"), pdf, source))
        except storage.FileError as exc:
            raise HTTPException(404, str(exc))
        return FileResponse(path, filename=path.name)

    app.mount("/", mcp_app)
    return app
