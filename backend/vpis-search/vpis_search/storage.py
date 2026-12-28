"""Reads one file from the file server (SMB) or from a local folder. There is no write method."""

from __future__ import annotations

import errno
from pathlib import Path

from smbprotocol.exceptions import LogonFailure


class LocalReader:
    def __init__(self, root: str):
        self.root = Path(root)

    def stamp(self, rel: str) -> tuple[float, int]:
        """(modified time, size): changes whenever the file is saved."""
        st = (self.root / rel).stat()
        return st.st_mtime, st.st_size

    def read(self, rel: str) -> bytes:
        return (self.root / rel).read_bytes()

    def describe(self) -> str:
        return str(self.root)


class SmbReader:
    def __init__(self, server: str, share: str, base_path: str, username: str,
                 password: str, domain: str = "", port: int = 445):
        import smbclient

        self._smb = smbclient
        base = base_path.replace("/", "\\").strip("\\")
        self.root = f"\\\\{server}\\{share}" + (f"\\{base}" if base else "")
        # Sent with every call, so a dropped connection is opened again by itself
        if username:
            self._login = {"username": f"{domain}\\{username}" if domain else username,
                           "password": password, "port": port}
        else:  # guest sessions cannot sign
            self._login = {"username": "Guest", "password": "", "port": port,
                           "auth_protocol": "ntlm", "require_signing": False}

    def _unc(self, rel: str) -> str:
        return self.root + "\\" + rel.strip("/").replace("/", "\\")

    def _call(self, func):
        try:
            return func()
        except Exception as exc:
            if getattr(exc, "errno", None) == errno.ENOENT:
                raise FileNotFoundError(str(exc)) from exc
            if isinstance(exc, LogonFailure):  # a second try could lock the account
                raise
            # The server closes idle connections; start a new one and try once more
            self._smb.reset_connection_cache(fail_on_error=False)
            return func()

    def stamp(self, rel: str) -> tuple[float, int]:
        st = self._call(lambda: self._smb.stat(self._unc(rel), **self._login))
        return st.st_mtime, st.st_size

    def read(self, rel: str) -> bytes:
        def read():
            # share_access: works while someone has the file open in Excel, and does not block them
            with self._smb.open_file(self._unc(rel), mode="rb", share_access="rwd", **self._login) as f:
                return f.read()
        return self._call(read)

    def describe(self) -> str:
        return self.root


def make_reader(s):
    if s.storage == "local":
        return LocalReader(s.local_root)
    if s.storage == "smb":
        return SmbReader(s.smb_server, s.smb_share, s.smb_base_path, s.smb_username,
                         s.smb_password, s.smb_domain, s.smb_port)
    raise RuntimeError(f"unknown STORAGE: {s.storage}")
