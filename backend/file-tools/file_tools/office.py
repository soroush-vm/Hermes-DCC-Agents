"""LibreOffice conversions (Word/Excel to PDF, old .doc/.xls files to the new formats)."""

from __future__ import annotations

import io
import subprocess
import tempfile
import zipfile
from pathlib import Path

from .config import get_settings
from .storage import FileError


def convert(name: str, data: bytes, to: str) -> bytes:
    """to: 'pdf', 'docx' or 'xlsx'"""
    # LibreOffice opens a broken file as plain text and "succeeds", so check first
    if Path(name).suffix.lower() in (".docx", ".xlsx", ".xlsm") and not zipfile.is_zipfile(io.BytesIO(data)):
        raise FileError(f"«{name}» باز نشد؛ شاید خراب یا رمزدار باشد.")
    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / f"in{Path(name).suffix.lower()}"
        src.write_bytes(data)
        # A profile of its own lets two conversions run at the same time
        cmd = ["soffice", f"-env:UserInstallation=file://{tmp}/profile", "--headless", "--norestore",
               "--convert-to", to, "--outdir", f"{tmp}/out", str(src)]
        try:
            subprocess.run(cmd, capture_output=True, timeout=get_settings().office_timeout, check=True)
        except FileNotFoundError:
            raise FileError("LibreOffice روی این سرویس نصب نیست.")
        except subprocess.TimeoutExpired:
            raise FileError(f"تبدیل «{name}» بیش از حد طول کشید.")
        except subprocess.CalledProcessError:
            pass  # reported below: no output file
        out = Path(tmp) / "out" / f"in.{to}"
        if not out.is_file():
            raise FileError(f"«{name}» تبدیل نشد؛ شاید فایل خراب یا رمزدار باشد.")
        return out.read_bytes()
