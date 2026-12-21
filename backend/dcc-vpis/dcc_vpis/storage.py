"""File access behind one small interface (same as in dcc-filing, plus write_over).

All paths given to a Storage are relative to the project root and use "/".
SmbStorage talks to the Windows file server with the smbprotocol library, so the
container needs no kernel mount and no extra privileges. LocalStorage works on a
normal folder and is used by the tests.
"""

from __future__ import annotations

import os
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator, Protocol


@dataclass(frozen=True)
class Entry:
    path: str  # relative to the project root, "/" separated
    name: str
    is_dir: bool
    size: int
    mtime: float


class Storage(Protocol):
    def scandir(self, rel: str) -> list[Entry]: ...
    def exists(self, rel: str) -> bool: ...
    def isdir(self, rel: str) -> bool: ...
    def makedirs(self, rel: str) -> None: ...
    def stat(self, rel: str) -> Entry: ...
    def move(self, src: str, dst: str) -> None: ...
    def append_text(self, rel: str, text: str) -> None: ...
    def read_bytes(self, rel: str) -> bytes: ...
    def write_new(self, rel: str, data: bytes) -> None: ...
    def write_over(self, rel: str, data: bytes) -> None: ...
    def describe(self) -> str: ...


def join(*parts: str) -> str:
    return "/".join(p.strip("/") for p in parts if p and p.strip("/"))


def walk_files(storage: Storage, rel: str) -> Iterator[Entry]:
    """Every file under rel, depth first."""
    for entry in storage.scandir(rel):
        if entry.is_dir:
            yield from walk_files(storage, entry.path)
        else:
            yield entry


class LocalStorage:
    def __init__(self, root: str):
        self.root = Path(root)

    def _abs(self, rel: str) -> Path:
        path = (self.root / rel).resolve()
        if self.root.resolve() not in (path, *path.parents):
            raise ValueError(f"path outside project root: {rel}")
        return path

    def scandir(self, rel: str) -> list[Entry]:
        base = self._abs(rel)
        if not base.is_dir():
            return []
        out = []
        for child in sorted(base.iterdir(), key=lambda p: p.name):
            st = child.stat()
            out.append(Entry(join(rel, child.name), child.name, child.is_dir(), st.st_size, st.st_mtime))
        return out

    def exists(self, rel: str) -> bool:
        return self._abs(rel).exists()

    def isdir(self, rel: str) -> bool:
        return self._abs(rel).is_dir()

    def makedirs(self, rel: str) -> None:
        self._abs(rel).mkdir(parents=True, exist_ok=True)

    def stat(self, rel: str) -> Entry:
        p = self._abs(rel)
        st = p.stat()
        return Entry(rel, p.name, p.is_dir(), st.st_size, st.st_mtime)

    def move(self, src: str, dst: str) -> None:
        d = self._abs(dst)
        if d.exists():
            raise FileExistsError(dst)
        shutil.move(str(self._abs(src)), str(d))

    def append_text(self, rel: str, text: str) -> None:
        p = self._abs(rel)
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "a", encoding="utf-8", newline="") as f:
            f.write(text)

    def read_bytes(self, rel: str) -> bytes:
        return self._abs(rel).read_bytes()

    def write_new(self, rel: str, data: bytes) -> None:
        p = self._abs(rel)
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "xb") as f:  # fails if the file exists
            f.write(data)

    def write_over(self, rel: str, data: bytes) -> None:
        """Replace the content of an existing file (the master Excel)."""
        with open(self._abs(rel), "r+b") as f:  # fails if the file is missing
            f.truncate(0)
            f.write(data)

    def describe(self) -> str:
        return str(self.root)


class SmbStorage:
    """Direct SMB access: \\\\server\\share\\base_path\\..."""

    def __init__(self, server: str, share: str, base_path: str, username: str,
                 password: str, domain: str = "", port: int = 445):
        import smbclient  # imported here so tests do not need the library

        self._smb = smbclient
        self.server = server
        if username:
            user = f"{domain}\\{username}" if domain else username
            smbclient.register_session(server, username=user, password=password, port=port)
        else:
            # Guest access (share opens without a password). Guest sessions cannot sign.
            smbclient.register_session(server, username="Guest", password="", port=port,
                                       auth_protocol="ntlm", require_signing=False)
        base = base_path.replace("/", "\\").strip("\\")
        self.root = f"\\\\{server}\\{share}" + (f"\\{base}" if base else "")

    def _unc(self, rel: str) -> str:
        if ".." in rel.split("/"):
            raise ValueError(f"path outside project root: {rel}")
        rel_win = rel.strip("/").replace("/", "\\")
        return self.root + (f"\\{rel_win}" if rel_win else "")

    def scandir(self, rel: str) -> list[Entry]:
        if not self.isdir(rel):
            return []
        out = []
        for e in self._smb.scandir(self._unc(rel)):
            st = e.stat()
            out.append(Entry(join(rel, e.name), e.name, e.is_dir(), st.st_size, st.st_mtime))
        return sorted(out, key=lambda x: x.name)

    def exists(self, rel: str) -> bool:
        return self._smb.path.exists(self._unc(rel))

    def isdir(self, rel: str) -> bool:
        return self._smb.path.isdir(self._unc(rel))

    def makedirs(self, rel: str) -> None:
        self._smb.makedirs(self._unc(rel), exist_ok=True)

    def stat(self, rel: str) -> Entry:
        st = self._smb.stat(self._unc(rel))
        name = rel.rsplit("/", 1)[-1]
        return Entry(rel, name, self.isdir(rel), st.st_size, st.st_mtime)

    def move(self, src: str, dst: str) -> None:
        if self.exists(dst):
            raise FileExistsError(dst)
        # rename keeps the file on the server; nothing is copied over the network
        self._smb.rename(self._unc(src), self._unc(dst))

    def append_text(self, rel: str, text: str) -> None:
        parent = rel.rsplit("/", 1)[0] if "/" in rel else ""
        if parent:
            self.makedirs(parent)
        with self._smb.open_file(self._unc(rel), mode="a", encoding="utf-8", newline="") as f:
            f.write(text)

    def read_bytes(self, rel: str) -> bytes:
        with self._smb.open_file(self._unc(rel), mode="rb") as f:
            return f.read()

    def write_new(self, rel: str, data: bytes) -> None:
        parent = rel.rsplit("/", 1)[0] if "/" in rel else ""
        if parent:
            self.makedirs(parent)
        with self._smb.open_file(self._unc(rel), mode="xb") as f:  # fails if the file exists
            f.write(data)

    def write_over(self, rel: str, data: bytes) -> None:
        """Replace the content of an existing file. Fails with a sharing violation
        while someone has the file open in Excel, which is what we want."""
        if not self.exists(rel):
            raise FileNotFoundError(rel)
        with self._smb.open_file(self._unc(rel), mode="wb") as f:
            f.write(data)

    def describe(self) -> str:
        return self.root


def make_storage(settings) -> Storage:
    if settings.storage == "local":
        return LocalStorage(settings.local_root)
    if settings.storage == "smb":
        return SmbStorage(settings.smb_server, settings.smb_share, settings.smb_base_path,
                          settings.smb_username, settings.smb_password,
                          settings.smb_domain, settings.smb_port)
    raise RuntimeError(f"unknown STORAGE: {settings.storage}")
