"""Names used in project 921-Andimeshk.

Document number, from the client's title block (procedure AISPC-10-DE-000-PM-PRC-0001):
    AISPC-10-<Section>-VP-<Vendor>-<Discipline>-<PO>-<Type>-<Serial>
    e.g. AISPC-10-910-VP-DTA-PR-0043-DBA-0123
File of ours:  <DocNo>-<Rev>.<ext>          e.g. ...-DBA-0123-A0.pdf
Our reply:     <DocNo>-<Rev>-Reply.<ext>    e.g. ...-DBA-0123-A1-Reply.pdf
Our transmittal:    AISPC-10-VPIS-DTA_PSM-TR-0001  (inside the Word file it is DTA/PSM)
Their transmittal:  AISPC-10-VPIS-PSM_DTA-TR-0001
"""

from __future__ import annotations

import re
from dataclasses import dataclass

DOC_NO = r"AISPC-10-\d{3,4}-VP-[A-Z]{2,4}-[A-Z]{2}-\d{4}-[A-Z]{2,3}-\d{4}"
REV = r"[A-Z]\d"

OUR_FILE_RE = re.compile(
    rf"^(?P<doc>{DOC_NO})-(?P<rev>{REV})(?P<reply>-Reply)?\.(?P<ext>[A-Za-z0-9]+)$",
    re.IGNORECASE,
)
TR_OUT_RE = re.compile(r"AISPC-10-VPIS-DTA[_/]PSM-TR-(\d{4})", re.IGNORECASE)
TR_IN_RE = re.compile(r"AISPC-10-VPIS-PSM[_/]DTA-TR-(\d{4})", re.IGNORECASE)
DOC_FOLDER_RE = re.compile(rf"^(?P<doc>{DOC_NO})-(?P<rev>{REV})$", re.IGNORECASE)

# The document itself, best first. Each <DocNo>-<Rev> needs at least one of these.
MAIN_EXT = ("pdf", "docx", "txt")

IGNORED_NAMES = {"thumbs.db", "desktop.ini", ".ds_store"}


def is_ignored(name: str) -> bool:
    n = name.lower()
    return n in IGNORED_NAMES or n.startswith("~$") or n.startswith(".")


@dataclass(frozen=True)
class OurFile:
    doc_no: str
    rev: str
    is_reply: bool
    ext: str

    @property
    def key(self) -> str:
        return f"{self.doc_no}-{self.rev}"


def parse_our_file(name: str) -> OurFile | None:
    m = OUR_FILE_RE.match(name.strip())
    if not m:
        return None
    return OurFile(m["doc"].upper(), m["rev"].upper(), bool(m["reply"]), m["ext"].lower())


def tr_out_name(number: int) -> str:
    return f"AISPC-10-VPIS-DTA_PSM-TR-{number:04d}"


def tr_in_name(number: int) -> str:
    return f"AISPC-10-VPIS-PSM_DTA-TR-{number:04d}"


def tr_out_number(name: str) -> int | None:
    m = re.fullmatch(TR_OUT_RE.pattern, name.strip(), re.IGNORECASE)
    return int(m.group(1)) if m else None


def tr_in_number(name: str) -> int | None:
    """TR number of the client found anywhere in a name, or None."""
    found = {int(x) for x in TR_IN_RE.findall(name)}
    return found.pop() if len(found) == 1 else None


def explain_bad_name(name: str) -> str:
    """A short Persian hint for a file name in OURS-INPUTS that does not match."""
    n = name.strip()
    if "." not in n:
        return "پسوند فایل ندارد."
    stem = n.rsplit(".", 1)[0]
    if not re.match(rf"^{DOC_NO}", stem, re.IGNORECASE):
        return "با شماره مدرک کامل شروع نمی‌شود (مثل AISPC-10-910-VP-DTA-PR-0043-DBA-0123)."
    if not re.match(rf"^{DOC_NO}-{REV}", stem, re.IGNORECASE):
        return "بعد از شماره مدرک، ریویژن نیامده است (مثل -A0)."
    return "بعد از ریویژن فقط -Reply مجاز است."
