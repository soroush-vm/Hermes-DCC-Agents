"""Builds a filing plan. A plan only describes moves; nothing is changed here.

OURS-INPUTS (our submissions):
    list_ours() numbers the <DocNo>-<Rev> groups in the folder, the user picks some of them, and
    plan_ours() puts the picked ones in one new transmittal folder (or one folder for each):
    921- Transmittal & Email/AISPC-10-VPIS-DTA_PSM-TR-####/
        <DocNo>-<Rev>.pdf, <DocNo>-<Rev>.xlsx, AISPC-10-VPIS-DTA_PSM-TR-####.docx
    The document can be a PDF, a Word (.docx) or a text (.txt) file. Title, sheets, POI and
    size are read from its own title block.
    The transmittal date is the time the document was put in the input folder.
VENDOR-INPUTS (what PSM sends us), names are kept as they are:
    921- Received/AISPC-10-VPIS-PSM_DTA-TR-####/<files>
"""

from __future__ import annotations

import json
import re
import uuid
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from pathlib import Path

from . import extract, naming
from .config import Settings
from .storage import Storage, join, walk_files


@dataclass
class Op:
    op: str  # "mkdir" or "move"
    dst: str
    src: str = ""
    size: int = -1  # -1 for folders and mkdir
    mtime: float = 0.0
    data: dict = field(default_factory=dict)  # for "transmittal": what goes in the Word file


@dataclass
class Plan:
    id: str
    source: str  # "ours" or "vendor"
    created_at: str
    ops: list[Op] = field(default_factory=list)
    groups: list[dict] = field(default_factory=list)  # one row per transmittal
    problems: list[dict] = field(default_factory=list)  # files left in place, with reason
    left: int = 0  # documents in OURS-INPUTS that the user did not pick
    status: str = "pending"  # pending, applied, failed
    result: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return asdict(self)

    @staticmethod
    def from_dict(d: dict) -> "Plan":
        d = dict(d)
        d["ops"] = [Op(**o) for o in d.get("ops", [])]
        return Plan(**d)

    def summary_fa(self) -> str:
        """Short Persian text with a markdown table, for the chat."""
        lines = []
        if self.groups:
            if self.source == "ours":
                lines.append("| ترنسمیتال | مدرک | ریویژن | عنوان | POI | Size | Sheet | تاریخ | فایل‌ها |")
                lines.append("|---|---|---|---|---|---|---|---|---|")
                for g in self.groups:
                    m = g.get("meta", {})
                    lines.append(f"| {g['tr'][-7:]} | {m.get('doc_no', '')} | {m.get('rev', '')} | {m.get('title', '')} "
                                 f"| {m.get('poi', '')} | {m.get('size', '')} | {m.get('sheets', '')} | {m.get('tr_date', '')} | {len(g['files'])} |")
                for g in self.groups:
                    for w in g.get("warnings", []):
                        lines.append(f"- هشدار {g['key']}: {w}")
            else:
                lines.append("| ترنسمیتال دریافتی | مقصد | تعداد فایل |")
                lines.append("|---|---|---|")
                for g in self.groups:
                    lines.append(f"| {g['tr']} | {g['dst']} | {g['count']} |")
        else:
            lines.append("فایلی برای بایگانی پیدا نشد.")
        if self.problems:
            lines.append("")
            lines.append("این فایل‌ها جابه‌جا نمی‌شوند:")
            for p in self.problems:
                lines.append(f"- {p['path']}: {p['reason']}")
        if self.left:
            lines.append("")
            lines.append(f"{self.left} مدرک دیگر انتخاب نشده و در پوشه ورودی می‌ماند.")
        if self.ops:
            lines.append("")
            lines.append(f"برای اجرا بنویس: «تأیید» (شناسه طرح: {self.id})")
        return "\n".join(lines)


def _new_plan(source: str) -> Plan:
    return Plan(id=uuid.uuid4().hex[:8], source=source,
                created_at=datetime.now(timezone.utc).isoformat(timespec="seconds"))


def existing_outgoing(storage: Storage, s: Settings) -> tuple[int, dict[str, str]]:
    """Highest TR number in the outgoing folder, and which TR already holds each <DocNo>-<Rev>."""
    highest = 0
    where: dict[str, str] = {}
    for tr in storage.scandir(s.folder_outgoing):
        if not tr.is_dir:
            continue
        n = naming.tr_out_number(tr.name)
        if n is None:
            continue
        highest = max(highest, n)
        for child in storage.scandir(tr.path):
            if child.is_dir:
                m = naming.DOC_FOLDER_RE.match(child.name)
                if m:
                    where[f"{m['doc'].upper()}-{m['rev'].upper()}"] = tr.name
            else:
                f = naming.parse_our_file(child.name)
                if f:
                    where.setdefault(f.key, tr.name)
    return highest, where


@dataclass
class Doc:
    """One <DocNo>-<Rev> in OURS-INPUTS with all its files."""
    no: int  # its number in the list shown to the user
    key: str
    items: list  # (Entry, OurFile)
    meta: dict = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    error: str = ""  # why it cannot be sent


def _scan_ours(storage: Storage, s: Settings) -> tuple[list[Doc], list[dict]]:
    """The documents in OURS-INPUTS, numbered, and the files that are not named properly."""
    groups: dict[str, list] = defaultdict(list)
    problems = []
    for e in storage.scandir(s.folder_ours_inputs):
        if naming.is_ignored(e.name):
            continue
        if e.is_dir:
            problems.append({"path": e.path, "reason": "پوشه است؛ فایل‌ها را مستقیم داخل پوشه ورودی بگذار."})
            continue
        f = naming.parse_our_file(e.name)
        if not f:
            problems.append({"path": e.path, "reason": "نام استاندارد نیست: " + naming.explain_bad_name(e.name)})
            continue
        groups[f.key].append((e, f))
    docs = [Doc(n, key, sorted(groups[key], key=lambda x: x[0].name)) for n, key in enumerate(sorted(groups), start=1)]
    return docs, problems


def _inspect(storage: Storage, d: Doc, where: dict[str, str], allow_duplicate: bool = False) -> None:
    """Fills meta and warnings, or error if the document cannot be sent."""
    if not any(f.ext in naming.MAIN_EXT for _, f in d.items):
        d.error = f"برای {d.key} فایل PDF یا Word (docx) یا متنی (txt) نیست؛ حداقل یکی لازم است."
        if any(f.ext == "doc" for _, f in d.items):
            d.error += " فایل ‎.doc قدیمی خوانده نمی‌شود؛ آن را با فرمت docx ذخیره کن."
    elif d.key in where and not allow_duplicate:
        d.error = f"{d.key} قبلاً در {where[d.key]} ارسال شده است."
    else:
        d.meta, d.warnings, d.error = read_meta(storage, d.items)


def list_ours(storage: Storage, s: Settings) -> dict:
    """What is in OURS-INPUTS, for the user to pick from. Nothing is planned or changed."""
    docs, problems = _scan_ours(storage, s)
    _, where = existing_outgoing(storage, s)
    for d in docs:
        _inspect(storage, d, where)
    lines = []
    if docs:
        lines += ["| شماره | مدرک | ریویژن | عنوان | فایل‌ها | وضعیت |", "|---|---|---|---|---|---|"]
        for d in docs:
            f0 = d.items[0][1]
            exts = "، ".join(("Reply." if f.is_reply else "") + f.ext for _, f in d.items)
            lines.append(f"| {d.no} | {f0.doc_no} | {f0.rev} | {d.meta.get('title', '')} | {exts} "
                         f"| {d.error or 'آماده ارسال'} |")
    else:
        lines.append(f"در {s.folder_ours_inputs} مدرکی نیست.")
    if problems:
        lines += ["", "این فایل‌ها مدرک شناخته نشدند:"] + [f"- {p['path']}: {p['reason']}" for p in problems]
    if any(not d.error for d in docs):
        together = ("همهٔ انتخاب‌ها در یک ترنسمیتال جدید می‌روند. اگر برای هر مدرک ترنسمیتال جدا می‌خواهی، بنویس «جدا»."
                    if s.one_transmittal else
                    "هر مدرک یک ترنسمیتال جدا می‌گیرد. اگر همه را در یک ترنسمیتال می‌خواهی، بنویس «یکجا».")
        lines += ["", "کدام مدرک‌ها در ترنسمیتال جدید بروند؟ شماره‌ها را بنویس (مثلاً 1 و 3) یا بنویس «همه».", together]
    return {"documents": [{"no": d.no, "document": d.key, "title": d.meta.get("title", ""),
                           "files": [e.name for e, _ in d.items], "ready": not d.error, "reason": d.error}
                          for d in docs],
            "problems": problems, "summary": "\n".join(lines)}


def _pick(docs: list[Doc], select: list[str]) -> tuple[list[Doc], list[str]]:
    """The documents the user chose: (picked, what could not be understood).
    A choice is a number from the list, a document number (or a clear part of it, like
    SCH-0001), a full file name (then only that file is taken), or "all"."""
    tokens = [t for x in select for t in ([x.strip()] if naming.parse_our_file(x) else re.split(r"[\s,،;]+", x)) if t and t != "و"]
    if any(t.lower() in ("all", "همه") for t in tokens):
        return docs, []
    whole: set[int] = set()
    files: dict[int, list] = defaultdict(list)
    unknown = []
    for t in tokens:
        by_name = [(d, i) for d in docs for i in d.items if i[0].name.strip().lower() == t.lower()]
        if by_name:
            files[by_name[0][0].no].append(by_name[0][1])
            continue
        if t.isdecimal() and not (len(t) == 4 and int(t[0]) == 0):  # 0123 is a serial, not a row
            hits = [d for d in docs if d.no == int(t)]
        else:
            hits = [d for d in docs if f"-{t.upper()}-" in f"-{d.key}-"]
        if len(hits) == 1:
            whole.add(hits[0].no)
        elif hits:
            unknown.append(f"«{t}» به چند مدرک می‌خورد: " + "، ".join(f"{d.no}) {d.key}" for d in hits))
        else:
            unknown.append(f"«{t}» در فهرست نیست.")
    picked = []
    for d in docs:
        if d.no in whole:
            picked.append(d)
        elif d.no in files:
            picked.append(Doc(d.no, d.key, [i for i in d.items if i in files[d.no]]))
    return picked, unknown


def plan_ours(storage: Storage, s: Settings, select: list[str], allow_duplicate: bool = False,
              one_transmittal: bool | None = None) -> Plan:
    """Plan for the documents the user picked; everything else stays in OURS-INPUTS."""
    plan = _new_plan("ours")
    together = s.one_transmittal if one_transmittal is None else one_transmittal
    docs, bad_names = _scan_ours(storage, s)
    picked, unknown = _pick(docs, select)
    if unknown:  # do not guess: a wrong choice would send the wrong document
        plan.problems = [{"path": s.folder_ours_inputs, "reason": u} for u in unknown]
        return plan
    if len(picked) == len(docs):
        plan.problems.extend(bad_names)

    highest, where = existing_outgoing(storage, s)
    ready = []
    for d in picked:
        _inspect(storage, d, where, allow_duplicate)
        if d.error:
            plan.problems.extend({"path": e.path, "reason": d.error} for e, _ in d.items)
        else:
            ready.append(d)
    numbers = [d.items[0][1].doc_no for d in ready]
    template = find_template(storage, s)
    next_no = max(highest, s.tr_start - 1) + 1

    for batch in ([ready] if together and ready else [[d] for d in ready]):
        tr = naming.tr_out_name(next_no)
        next_no += 1
        tr_dir = join(s.folder_outgoing, tr)
        plan.ops.append(Op("mkdir", tr_dir))
        for d in batch:
            for e, _ in d.items:
                plan.ops.append(Op("move", join(tr_dir, e.name.strip()), e.path, e.size, e.mtime))
            if together and numbers.count(d.items[0][1].doc_no) > 1:
                d.warnings.append("دو ریویژن از این مدرک در یک ترنسمیتال می‌روند.")
            if not template:
                d.warnings.append(f"قالب ترنسمیتال در {s.folder_basics} پیدا نشد؛ فایل Word ساخته نمی‌شود.")
            plan.groups.append({"tr": tr, "key": d.key, "dst": tr_dir, "files": [e.name for e, _ in d.items],
                                "meta": d.meta, "warnings": d.warnings})
        if template:
            tr_date = max(d.meta["date"] for d in batch)  # "" if no document has a date
            plan.ops.append(Op("transmittal", join(tr_dir, f"{tr}.docx"), template, data={
                "tr_no": tr.replace("DTA_PSM", "DTA/PSM"), "tr_date": tr_date, "rows": [d.meta for d in batch]}))
            for d in batch:
                d.meta["tr_date"] = tr_date
    plan.left = len(docs) - len(picked)
    return plan


def find_template(storage: Storage, s: Settings) -> str:
    """Path of the transmittal template in 00-BASICS, or ""."""
    exact = join(s.folder_basics, s.tr_template)
    if storage.exists(exact):
        return exact
    for e in storage.scandir(s.folder_basics):
        n = e.name.lower()
        if not e.is_dir and n.endswith(".docx") and not n.startswith("~$") and ("transmittal" in n or "tr-0000" in n):
            return e.path
    return ""


def _main_files(items: list) -> list:
    """The files that are the document itself, best first (PDF, Word, text); replies last."""
    return sorted((i for i in items if i[1].ext in naming.MAIN_EXT),
                  key=lambda i: (i[1].is_reply, naming.MAIN_EXT.index(i[1].ext)))


READERS = {"pdf": extract.from_pdf, "docx": extract.from_docx, "txt": extract.from_txt,
           "xlsx": extract.from_xlsx, "xlsm": extract.from_xlsx}


def read_meta(storage: Storage, items: list) -> tuple[dict, list[str], str]:
    """Title block info for one <DocNo>-<Rev> group: (meta, warnings, blocking error)."""
    f0 = items[0][1]
    warnings: list[str] = []
    info = extract.DocInfo()
    main = _main_files(items)
    native = [i for i in items if i[1].ext in ("xlsx", "xlsm") and not i[1].is_reply]
    # The first file is the document; the others only fill what it does not have
    for n, (e, f) in enumerate(main[:1] + [i for i in main[1:] if not i[1].is_reply] + native):
        if n and info.title and info.doc_no and info.purpose and info.date:
            break
        try:
            x = READERS[f.ext](storage.read_bytes(e.path))
        except Exception as exc:
            warnings.append(f"{e.name} خوانده نشد ({exc}).")
            continue
        for k in ("doc_no", "rev", "title", "sheets", "doc_class", "purpose", "size", "date"):
            if not getattr(info, k):
                setattr(info, k, getattr(x, k))

    if info.doc_no and info.doc_no != f0.doc_no:
        return {}, warnings, f"شماره مدرک داخل جدول مشخصات ({info.doc_no}) با نام فایل ({f0.doc_no}) یکی نیست."
    if info.rev and info.rev != f0.rev:
        return {}, warnings, f"ریویژن داخل جدول مشخصات ({info.rev}) با نام فایل ({f0.rev}) یکی نیست."
    if not info.doc_no:
        warnings.append("جدول مشخصات (title block) در مدرک پیدا نشد؛ شماره از نام فایل گرفته شد.")

    title = info.title
    if not title:
        warnings.append("عنوان مدرک پیدا نشد.")
    poi = extract.poi_from_purpose(info.purpose)
    if not poi:
        warnings.append("POI (Purpose of Issue) در مدرک پیدا نشد.")
    meta = {"doc_no": f0.doc_no, "rev": f0.rev, "title": title, "poi": poi,
            "size": info.size or "A4", "sheets": info.sheets or "", "class": info.doc_class,
            "purpose": info.purpose, "date": info.date}
    if not info.date:
        warnings.append("تاریخ این ریویژن در مدرک پیدا نشد؛ خالی می‌ماند.")
    return meta, warnings, ""


def plan_vendor(storage: Storage, s: Settings) -> Plan:
    plan = _new_plan("vendor")
    loose = []

    for e in storage.scandir(s.folder_vendor_inputs):
        if naming.is_ignored(e.name):
            continue
        if not e.is_dir:
            loose.append(e)
            continue
        n = naming.tr_in_number(e.name)
        if n is None:
            plan.problems.append({"path": e.path, "reason": "نام پوشه شماره ترنسمیتال PSM_DTA-TR ندارد."})
            continue
        _add_vendor_folder(storage, s, plan, e, n)

    if loose:
        numbers = {naming.tr_in_number(e.name) for e in loose} - {None}
        if len(numbers) != 1:
            reason = ("بین فایل‌های بیرون از پوشه، فایل ترنسمیتال PSM_DTA-TR پیدا نشد."
                      if not numbers else
                      "فایل‌های بیرون از پوشه به چند ترنسمیتال اشاره دارند؛ هر بسته را در پوشه جدا بگذار.")
            for e in loose:
                plan.problems.append({"path": e.path, "reason": reason})
        else:
            n = numbers.pop()
            dst_dir = join(s.folder_received, naming.tr_in_name(n))
            if not storage.exists(dst_dir):
                plan.ops.append(Op("mkdir", dst_dir))
            for e in loose:
                plan.ops.append(Op("move", join(dst_dir, e.name), e.path, e.size, e.mtime))
            plan.groups.append({"tr": naming.tr_in_name(n), "dst": dst_dir, "count": len(loose)})
    return plan


def _add_vendor_folder(storage: Storage, s: Settings, plan: Plan, folder, n: int) -> None:
    dst_dir = join(s.folder_received, naming.tr_in_name(n))
    files = [f for f in walk_files(storage, folder.path) if not naming.is_ignored(f.name)]
    if not storage.exists(dst_dir):
        # one rename moves the whole package
        plan.ops.append(Op("mkdir", s.folder_received))
        plan.ops.append(Op("move", dst_dir, folder.path, -1, 0.0))
    else:
        for f in files:
            rel = f.path[len(folder.path) + 1:]
            sub = rel.rsplit("/", 1)[0] if "/" in rel else ""
            if sub:
                plan.ops.append(Op("mkdir", join(dst_dir, sub)))
            plan.ops.append(Op("move", join(dst_dir, rel), f.path, f.size, f.mtime))
    plan.groups.append({"tr": naming.tr_in_name(n), "dst": dst_dir, "count": len(files)})


def save_plan(plan: Plan, s: Settings) -> None:
    d = Path(s.plan_dir)
    d.mkdir(parents=True, exist_ok=True)
    (d / f"{plan.id}.json").write_text(json.dumps(plan.to_dict(), ensure_ascii=False, indent=2), encoding="utf-8")


def load_plan(plan_id: str, s: Settings) -> Plan:
    if not plan_id.isalnum():
        raise ValueError("bad plan id")
    p = Path(s.plan_dir) / f"{plan_id}.json"
    if not p.exists():
        raise FileNotFoundError(plan_id)
    return Plan.from_dict(json.loads(p.read_text(encoding="utf-8")))
