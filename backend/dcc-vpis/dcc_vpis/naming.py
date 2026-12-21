"""Names used in project 921-Andimeshk (same rules as dcc-filing).

Document number: AISPC-10-<Section>-VP-<Vendor>-<Discipline>-<PO>-<Type>-<Serial>
Our transmittal:   AISPC-10-VPIS-DTA_PSM-TR-0001 (inside the Word file it is DTA/PSM)
Their transmittal: AISPC-10-VPIS-PSM_DTA-TR-0001
"""

from __future__ import annotations

import re

DOC_NO = r"AISPC-10-\d{3,4}-VP-[A-Z]{2,4}-[A-Z]{2}-\d{4}-[A-Z]{2,3}-\d{4}"
REV = r"[A-Z]\d"

DOC_RE = re.compile(DOC_NO, re.IGNORECASE)
DOC_REV_RE = re.compile(rf"(?P<doc>{DOC_NO})(?:-(?P<rev>{REV}))?(?![A-Z0-9])", re.IGNORECASE)
TR_OUT_RE = re.compile(r"AISPC-10-VPIS-DTA[_/]PSM-TR-(\d{4})", re.IGNORECASE)
TR_IN_RE = re.compile(r"AISPC-10-VPIS-PSM[_/]DTA-TR-(\d{4})", re.IGNORECASE)
TR_ANY_RE = re.compile(r"AISPC-10-VPIS-(?:DTA|PSM)[_/](?:PSM|DTA)-TR-\d{4}", re.IGNORECASE)
CODE_RE = re.compile(r"\bCODE[\s_\-:]*([1-4])\b", re.IGNORECASE)

IGNORED_NAMES = {"thumbs.db", "desktop.ini", ".ds_store"}


def is_ignored(name: str) -> bool:
    n = name.lower()
    return n in IGNORED_NAMES or n.startswith("~$") or n.startswith(".")


def tr_out_name(number: int) -> str:
    return f"AISPC-10-VPIS-DTA_PSM-TR-{number:04d}"


def tr_in_name(number: int) -> str:
    return f"AISPC-10-VPIS-PSM_DTA-TR-{number:04d}"


def tr_out_number(name: str) -> int | None:
    m = re.fullmatch(TR_OUT_RE.pattern, name.strip(), re.IGNORECASE)
    return int(m.group(1)) if m else None


def tr_in_number(name: str) -> int | None:
    m = re.fullmatch(TR_IN_RE.pattern, name.strip(), re.IGNORECASE)
    return int(m.group(1)) if m else None


def normalize_tr(text: str) -> str:
    """'AISPC-10-VPIS-DTA/PSM-TR-0007' -> 'AISPC-10-VPIS-DTA_PSM-TR-0007' (as in the Excel)."""
    return text.strip().upper().replace("/", "_")


def discipline(doc_no: str) -> str:
    """AISPC-10-910-VP-DTA-PR-0043-DBA-0123 -> PR"""
    parts = doc_no.split("-")
    return parts[5] if len(parts) >= 9 else ""


def code_label(n: str | int) -> str:
    return f"CODE {n}"
