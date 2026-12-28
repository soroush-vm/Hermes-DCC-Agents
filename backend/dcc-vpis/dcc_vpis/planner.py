"""Builds a VPIS update plan. Nothing is written here.

For every document of a transmittal folder that does not have that transmittal in its row yet:

Sent (DTA_PSM-TR) - per document in it:
    row found by DOCUMENT NO.; if the document is new, it goes in the first empty row after
    the last VP document, with DOCUMENT NO., TITLE, DISCIPLINE, Class and P.O.I (FIRST).
    Existing rows: TITLE, DISCIPLINE, Class and P.O.I (FIRST) are written only if empty.
    Doc. Rev. (or the B-rev column for B0, B1, ...) = this revision
    DTA~PSM = PSM (the document is now with the client)
    next empty round trip: DTA. TR = transmittal number, Date = Jalali date of the transmittal
Received (PSM_DTA-TR) - per document in it:
    the latest round trip that has a DTA. TR and no PSM answer gets
    PSM-COMMENTS = PSM transmittal number, Date, ST. = code (if found)
    row ST. = code; DTA~PSM = DTA (back with us), or empty for CODE 1.

Never filled by this service (left as they are, empty for new rows):
    responsible person (column A), No., PLANNED ISSUE DATE (FIRST/FINAL),
    P.O.I (PSM) FINAL ISSUE, Weight Factor.
"""

from __future__ import annotations

import hashlib
import json
import uuid
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from . import naming, sources
from .config import Settings
from .jalali import jalali_number
from .master import LABELS_FA, Master
from .storage import Storage, join

NEVER_FILLED = ["responsible", "no", "planned_first", "planned_final", "poi_final", "weight"]


@dataclass
class Plan:
    id: str
    created_at: str
    master: str
    master_sha: str
    sheet: str
    groups: list[dict] = field(default_factory=list)
    problems: list[dict] = field(default_factory=list)
    already: int = 0  # transmittal folders that are already in the Excel
    header_changes: list[dict] = field(default_factory=list)  # columns added to the sheet
    header_row: int = 0
    create: bool = False  # the working file does not exist yet; it is made from base
    base: str = ""  # the file the plan was read from (the working file, or the template)
    status: str = "pending"
    result: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return asdict(self)

    @staticmethod
    def from_dict(d: dict) -> "Plan":
        return Plan(**d)

    def changes(self) -> list[dict]:
        return list(self.header_changes) + [c for g in self.groups for c in g["changes"]]

    def summary_fa(self) -> str:
        lines = [f"اکسل: {self.master} (شیت {self.sheet})"]
        if self.create:
            lines.append(f"این فایل هنوز نیست و با اجرای این طرح از روی قالب {self.base} ساخته می‌شود. قالب دست نمی‌خورد.")
        if self.header_changes:
            cols = "، ".join(f"{c['ref']}: {c['new']}" for c in self.header_changes)
            lines.append(f"این سرستون‌ها به انتهای جدول اضافه می‌شوند: {cols}")
        if self.groups:
            lines.append("")
            lines.append("| ترنسمیتال | نوع | تاریخ | مدرک | ردیف | تغییرات |")
            lines.append("|---|---|---|---|---|---|")
            for g in self.groups:
                kind = "ارسال ما" if g["kind"] == "sent" else "پاسخ PSM"
                row = f"{g['row']} (جدید)" if g.get("new_row") else str(g["row"])
                ch = "، ".join(f"{c['field']} ({c['ref']}) = {c['new'] if c['new'] not in (None, '') else 'خالی'}"
                              for c in g["changes"])
                lines.append(f"| {g['tr'][-7:]} | {kind} | {g.get('date') or ''} | {g['doc_no']} | {row} | {ch} |")
            for g in self.groups:
                if g.get("left_empty"):
                    lines.append(f"- {g['doc_no']}: این ستون‌ها خالی ماند و باید دستی پر شود: {'، '.join(g['left_empty'])}")
                for w in g.get("warnings", []):
                    lines.append(f"- هشدار {g['tr'][-7:]}: {w}")
        else:
            lines.append("چیزی برای ثبت در اکسل پیدا نشد.")
        if self.already:
            lines.append(f"{self.already} ترنسمیتال قبلاً در اکسل ثبت شده بود و کنار گذاشته شد.")
        if self.problems:
            lines.append("")
            lines.append("این موارد ثبت نمی‌شوند:")
            for p in self.problems:
                lines.append(f"- {p['where']}: {p['reason']}")
        if self.changes() or self.create:
            lines.append("")
            lines.append(f"برای اجرا بنویس: «تأیید» (شناسه طرح: {self.id})")
        return "\n".join(lines)


def find_master(storage: Storage, s: Settings) -> str:
    """The working VPIS file, or "" if it has not been made yet."""
    return s.vpis_master if storage.exists(s.vpis_master) else ""


def in_basics(path: str, s: Settings) -> bool:
    return path.strip("/").lower().startswith(s.folder_basics.strip("/").lower() + "/")


def find_template(storage: Storage, s: Settings) -> str:
    if s.vpis_template and storage.exists(s.vpis_template):
        return s.vpis_template
    for e in storage.scandir(s.folder_basics):
        n = e.name.lower()
        if not e.is_dir and n.endswith((".xlsx", ".xlsm")) and not n.startswith("~$") and ("report" in n or "vpis" in n):
            return e.path
    return ""


def lock_files(master: str) -> list[str]:
    """Owner files Excel leaves next to a workbook while it is open."""
    folder, _, name = master.rpartition("/")
    return [join(folder, "~$" + name), join(folder, "~$" + name[2:])]


def _doc_numbers(storage: Storage, folder) -> set[str]:
    """Document numbers in the file names of a transmittal folder (nothing is opened)."""
    return {x.upper() for e in storage.scandir(folder.path) for x in naming.DOC_RE.findall(e.name)}


def _events(storage: Storage, s: Settings, source: str, tr: str | None, m: Master, plan: Plan):
    wanted = naming.normalize_tr(tr) if tr else None
    recorded = m.recorded_trs()
    out = []
    kinds = []
    if source in ("all", "sent"):
        kinds.append(("sent", s.folder_outgoing, naming.tr_out_number, s.tr_out_from, sources.read_sent))
    if source in ("all", "received"):
        kinds.append(("received", s.folder_received, naming.tr_in_number, s.tr_in_from, sources.read_received))
    for kind, folder, number_of, start, reader in kinds:
        for e in storage.scandir(folder):
            if not e.is_dir:
                continue
            n = number_of(e.name)
            if n is None:
                continue
            name = naming.normalize_tr(e.name)
            if wanted and name != wanted:
                continue
            if not wanted and n < start:
                continue
            # A transmittal can hold several documents: it is done only when each has its row
            done = m.recorded_docs(name) if name in recorded else set()
            if name in recorded and (not done or not _doc_numbers(storage, e) - done):
                plan.already += 1
                continue
            try:
                ev = reader(storage, e, s.timezone)
                ev.docs = [d for d in ev.docs if d.doc_no not in done]
                if done and not ev.docs:
                    plan.already += 1
                else:
                    out.append(ev)
            except Exception as exc:
                plan.problems.append({"where": e.path, "reason": f"پوشه خوانده نشد ({exc})."})
    if wanted and not out and not plan.already:
        plan.problems.append({"where": wanted, "reason": "پوشه‌ای با این شماره پیدا نشد."})
    # oldest first, ours before theirs on the same day
    out.sort(key=lambda ev: (ev.day.isoformat() if ev.day else "0000" if ev.kind == "sent" else "9999", ev.kind != "sent", ev.number))
    return out


def plan_update(storage: Storage, s: Settings, source: str = "all", tr: str | None = None) -> Plan:
    plan = Plan(id=uuid.uuid4().hex[:8], created_at=datetime.now(timezone.utc).isoformat(timespec="seconds"),
                master=s.vpis_master, master_sha="", sheet=s.vpis_sheet)
    if in_basics(s.vpis_master, s):
        plan.problems.append({"where": s.vpis_master,
                              "reason": f"VPIS_MASTER نباید داخل {s.folder_basics} باشد؛ آن پوشه فقط قالب است. "
                                        "مثلاً بنویس VPIS_MASTER=921- VPIS.xlsx"})
        return plan
    base = find_master(storage, s)
    if not base:
        base = find_template(storage, s)
        plan.create = True
        if not base:
            plan.problems.append({"where": s.folder_basics,
                                  "reason": "نه فایل VPIS هست و نه قالبی در 00-BASICS. مسیر قالب را در VPIS_TEMPLATE بنویس."})
            return plan
    plan.base = base
    data = storage.read_bytes(base)
    plan.master_sha = hashlib.sha256(data).hexdigest()
    try:
        m = Master(data, s.vpis_sheet)
    except Exception as exc:
        plan.problems.append({"where": base, "reason": str(exc)})
        return plan
    plan.header_row = m.layout.header_row
    events = _events(storage, s, source, tr, m, plan)
    if events and m.missing_columns():
        # the client's blank VPIS: add the tracking columns after the last header
        m.ensure_columns(plan.header_changes)

    for ev in events:
        for w in ev.warnings if not ev.docs else []:
            plan.problems.append({"where": ev.folder, "reason": w})
        for d in ev.docs:
            if ev.kind == "sent":
                _sent(m, ev, d, plan)
            else:
                _received(m, ev, d, plan)
    return plan


def _group(ev, d, row, new_row=False) -> dict:
    return {"kind": ev.kind, "tr": ev.tr, "date": jalali_number(ev.day) if ev.day else None,
            "doc_no": d.doc_no, "rev": d.rev, "code": d.code, "row": row, "new_row": new_row,
            "changes": [], "left_empty": [], "warnings": [w for w in ev.warnings]}


def _sent(m: Master, ev, d, plan: Plan) -> None:
    if not d.rev:
        plan.problems.append({"where": f"{ev.tr} / {d.doc_no}", "reason": "ریویژن مدرک معلوم نیست."})
        return
    row = m.find_row(d.doc_no)
    new_row = row is None
    if new_row:
        row = m.free_row()
    g = _group(ev, d, row, new_row)
    log = g["changes"]
    if new_row:
        number = m.next_number()
        m.set(row, m.col("doc_no"), d.doc_no, log, "doc_no")
        if number is not None:
            m.set(row, m.col("no"), number, log, "no")
        g["left_empty"] = [LABELS_FA[k] for k in NEVER_FILLED
                           if (k == "responsible" or m.col(k)) and not (k == "no" and number is not None)]
    m.fill_if_empty(row, "title", d.title, log)
    m.fill_if_empty(row, "discipline", naming.discipline(d.doc_no), log)
    m.fill_if_empty(row, "class", d.doc_class, log)
    m.fill_if_empty(row, "poi_first", d.poi, log)
    for k, v in (("title", d.title), ("class", d.doc_class), ("poi_first", d.poi)):
        if not v and m.col(k) and m.value(row, k) in (None, ""):
            g["left_empty"].append(LABELS_FA[k])

    rev_field = "b_rev" if d.rev.startswith("B") and m.col("b_rev") else "rev"
    m.set(row, m.col(rev_field), d.rev, log, rev_field)
    m.set(row, m.col("direction"), "PSM", log, "direction")

    i = m.last_used_cycle(row) + 1
    if i >= len(m.layout.cycles):
        m.add_cycle(plan.header_changes)
    if i >= len(m.layout.cycles):
        plan.problems.append({"where": f"{ev.tr} / {d.doc_no}", "reason": "ستون خالی برای رفت‌وبرگشت جدید در این ردیف نمانده."})
        return
    cy = m.layout.cycles[i]
    m.set(row, cy.tr, ev.tr, log, "tr")
    if ev.day:
        m.set(row, cy.tr_date, jalali_number(ev.day), log, "tr_date")
    else:
        g["left_empty"].append("Date")
    plan.groups.append(g)


def _received(m: Master, ev, d, plan: Plan) -> None:
    row = m.find_row(d.doc_no)
    if row is None:
        plan.problems.append({"where": f"{ev.tr} / {d.doc_no}", "reason": "این مدرک در اکسل جامع نیست."})
        return
    i = m.open_cycle(row)
    if i is None:
        plan.problems.append({"where": f"{ev.tr} / {d.doc_no}",
                              "reason": "ارسالی از ما که هنوز پاسخ PSM نگرفته باشد در این ردیف نیست."})
        return
    cy = m.layout.cycles[i]
    g = _group(ev, d, row)
    log = g["changes"]
    m.set(row, cy.comment, ev.tr, log, "comment")
    if ev.day:
        m.set(row, cy.comment_date, jalali_number(ev.day), log, "comment_date")
    if d.code:
        m.set(row, cy.code, d.code, log, "code")
        m.set(row, m.col("status"), d.code, log, "status")
        m.set(row, m.col("direction"), None if d.code == "CODE 1" else "DTA", log, "direction")
    else:
        m.set(row, m.col("direction"), "DTA", log, "direction")
        g["left_empty"].append("ST. (کد بررسی)")
    plan.groups.append(g)


def save_plan(plan: Plan, s: Settings) -> None:
    d = Path(s.plan_dir)
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{plan.id}.json").write_text(json.dumps(plan.to_dict(), ensure_ascii=False, indent=2, default=str),
                                       encoding="utf-8")


def load_plan(plan_id: str, s: Settings) -> Plan:
    if not plan_id.isalnum():
        raise ValueError("bad plan id")
    p = Path(s.plan_dir) / f"{plan_id}.json"
    if not p.exists():
        raise FileNotFoundError(plan_id)
    return Plan.from_dict(json.loads(p.read_text(encoding="utf-8")))
