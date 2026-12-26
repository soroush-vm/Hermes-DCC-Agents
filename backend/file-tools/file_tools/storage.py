"""The file store shared by the three services: <data_dir>/files/<file_id>/<filename>.

A file is never changed after it is saved; every edit makes a new file with a new id.
The id is random and long, so knowing it is what gives access to the file.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import shutil
import time
import uuid
from pathlib import Path

from .config import get_settings

FILE_ID = re.compile(r"[0-9a-f]{32}")
ALLOWED = {".xlsx", ".xlsm", ".xls", ".csv", ".docx", ".doc", ".txt", ".md", ".pdf", ".png", ".jpg", ".jpeg"}


class FileError(Exception):
    """A problem the user can act on; the message is shown to the agent."""


def clean_name(name: str) -> str:
    name = name.replace("\\", "/").rsplit("/", 1)[-1]
    name = re.sub(r'[\x00-\x1f<>:"|?*]', "_", name).strip(" .") or "file"
    stem, dot, ext = name.rpartition(".")
    # File systems allow 255 bytes; a Persian letter takes two
    while len(name.encode()) > 200:
        stem = stem[:-1]
        name = stem + dot + ext
    return name


def with_ext(name: str, ext: str) -> str:
    """'report' or 'report.docx' -> 'report.pdf'"""
    p = Path(clean_name(name))
    return (p.stem if p.suffix.lower() in ALLOWED else p.name) + ext


def _root() -> Path:
    root = Path(get_settings().data_dir) / "files"
    root.mkdir(parents=True, exist_ok=True)
    return root


def _clean_old(root: Path) -> None:
    days = get_settings().keep_days
    if days > 0:
        for d in root.iterdir():
            try:
                if d.is_dir() and d.stat().st_mtime < time.time() - days * 86400:
                    shutil.rmtree(d, ignore_errors=True)
            except FileNotFoundError:  # another service removed it first
                pass


def save(name: str, data: bytes, source_id: str = "") -> str:
    """Stores the file and returns its id. The same source_id always gives the same id, so a
    chat attachment that is sent again with every message is stored once."""
    root = _root()
    _clean_old(root)
    if source_id:
        file_id = hmac.new(get_settings().api_key.encode(), source_id.encode(), hashlib.sha256).hexdigest()[:32]
    else:
        file_id = uuid.uuid4().hex
    folder = root / file_id
    if folder.is_dir() and any(folder.iterdir()):
        folder.touch()  # still in use, so do not expire it
        return file_id
    folder.mkdir(exist_ok=True)
    tmp = root / f"{uuid.uuid4().hex}.tmp"
    tmp.write_bytes(data)
    tmp.rename(folder / clean_name(name))
    return file_id


def path_of(file_id: str) -> Path:
    file_id = file_id.strip().lower()
    if FILE_ID.fullmatch(file_id):
        folder = _root() / file_id
        if folder.is_dir():
            for p in folder.iterdir():
                return p
    raise FileError(f"فایلی با شناسهٔ «{file_id[:40]}» پیدا نشد یا پاک شده است. "
                    "شناسه را عیناً از پیام کاربر یا خروجی ابزار قبلی بردار، یا از کاربر بخواه فایل را دوباره بفرستد.")


def load(file_id: str, *exts: str, hint: str = "") -> tuple[str, bytes]:
    p = path_of(file_id)
    if exts and p.suffix.lower() not in exts:
        raise FileError(f"«{p.name}» از نوع {' یا '.join(exts)} نیست. {hint}".strip())
    return p.name, p.read_bytes()
