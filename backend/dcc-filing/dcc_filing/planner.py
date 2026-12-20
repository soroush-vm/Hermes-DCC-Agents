"""Builds a filing plan. A plan only describes moves; nothing is changed here.

OURS-INPUTS (our first submissions):
    every <DocNo>-<Rev> group becomes one new transmittal folder
    921- Transmittal & Email/AISPC-10-VPIS-DTA_PSM-TR-####/<DocNo>-<Rev>/<files>
VENDOR-INPUTS (what PSM sends us), names are kept as they are:
    921- Received/AISPC-10-VPIS-PSM_DTA-TR-####/<files>
"""

from __future__ import annotations

import json
import uuid
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from . import naming
from .config import Settings
from .storage import Storage, join, walk_files


@dataclass
class Op:
    op: str  # "mkdir" or "move"
    dst: str
    src: str = ""
    size: int = -1  # -1 for folders and mkdir
    mtime: float = 0.0


@dataclass
class Plan:
    id: str
    source: str  # "ours" or "vendor"
    created_at: str
    ops: list[Op] = field(default_factory=list)
    groups: list[dict] = field(default_factory=list)  # one row per transmittal
    problems: list[dict] = field(default_factory=list)  # files left in place, with reason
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
                lines.append("| ترنسمیتال | مدرک و ریویژن | فایل‌ها |")
                lines.append("|---|---|---|")
                for g in self.groups:
                    lines.append(f"| {g['tr']} | {g['key']} | {', '.join(g['files'])} |")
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


def plan_ours(storage: Storage, s: Settings, doc_no: str | None = None,
              allow_duplicate: bool = False) -> Plan:
    plan = _new_plan("ours")
    groups: dict[str, list] = defaultdict(list)

    for e in storage.scandir(s.folder_ours_inputs):
        if naming.is_ignored(e.name):
            continue
        if e.is_dir:
            plan.problems.append({"path": e.path, "reason": "پوشه است؛ فایل‌ها را مستقیم داخل OURS-INPUTS بگذار."})
            continue
        f = naming.parse_our_file(e.name)
        if not f:
            plan.problems.append({"path": e.path, "reason": "نام استاندارد نیست: " + naming.explain_bad_name(e.name)})
            continue
        if doc_no and f.doc_no != doc_no.strip().upper():
            continue
        groups[f.key].append((e, f))

    highest, where = existing_outgoing(storage, s)
    next_no = max(highest, s.tr_start - 1) + 1

    for key in sorted(groups):
        items = groups[key]
        if not any(f.ext == "pdf" for _, f in items):
            for e, _ in items:
                plan.problems.append({"path": e.path, "reason": f"برای {key} فایل PDF نیست؛ حداقل یک PDF لازم است."})
            continue
        if key in where and not allow_duplicate:
            for e, _ in items:
                plan.problems.append({"path": e.path, "reason": f"{key} قبلاً در {where[key]} ارسال شده است."})
            continue

        tr = naming.tr_out_name(next_no)
        next_no += 1
        tr_dir = join(s.folder_outgoing, tr)
        doc_dir = join(tr_dir, key)
        plan.ops.append(Op("mkdir", tr_dir))
        plan.ops.append(Op("mkdir", doc_dir))
        names = []
        for e, _ in sorted(items, key=lambda x: x[0].name):
            plan.ops.append(Op("move", join(doc_dir, e.name.strip()), e.path, e.size, e.mtime))
            names.append(e.name)
        plan.groups.append({"tr": tr, "key": key, "dst": doc_dir, "files": names})
    return plan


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
