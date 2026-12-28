"""Carries out a saved plan. Never deletes and never overwrites a file."""

from __future__ import annotations

import csv
import io
from datetime import datetime, timedelta, timezone

from .config import Settings
from .planner import Plan, save_plan
from .storage import Storage, join

LOG_FILE = "filing-log.csv"


class PlanError(Exception):
    """The plan cannot be applied; nothing has been moved."""


def _free_name(storage: Storage, dst: str) -> str:
    """dst, or dst with a time suffix if a file of that name is already there."""
    if not storage.exists(dst):
        return dst
    folder, _, name = dst.rpartition("/")
    stem, dot, ext = name.rpartition(".")
    if not dot:
        stem, ext = name, ""
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    i = 0
    while True:
        tag = stamp if i == 0 else f"{stamp}-{i}"
        cand = join(folder, f"{stem}_{tag}" + (f".{ext}" if ext else ""))
        if not storage.exists(cand):
            return cand
        i += 1


def check(plan: Plan, storage: Storage, s: Settings) -> None:
    if plan.status != "pending":
        raise PlanError(f"این طرح قبلاً اجرا شده است (وضعیت: {plan.status}).")
    created = datetime.fromisoformat(plan.created_at)
    if datetime.now(timezone.utc) - created > timedelta(minutes=s.plan_ttl_minutes):
        raise PlanError("طرح قدیمی شده است؛ دوباره طرح بگیر.")
    for op in plan.ops:
        if op.op == "transmittal" and not storage.exists(op.src):
            raise PlanError(f"قالب ترنسمیتال پیدا نشد: {op.src}")
        if op.op != "move":
            continue
        if not storage.exists(op.src):
            raise PlanError(f"فایل از جایش برداشته شده: {op.src}. دوباره طرح بگیر.")
        if op.size >= 0:
            st = storage.stat(op.src)
            if st.size != op.size or int(st.mtime) != int(op.mtime):
                raise PlanError(f"فایل بعد از طرح عوض شده: {op.src}. دوباره طرح بگیر.")
    if plan.source == "ours":
        # A new transmittal number must still be free
        for g in plan.groups:
            if storage.exists(g["dst"]):
                raise PlanError(f"پوشه {g['tr']} در این فاصله ساخته شده است. دوباره طرح بگیر.")


def apply(plan: Plan, storage: Storage, s: Settings, user: str = "chat") -> Plan:
    check(plan, storage, s)
    done: list[dict] = []
    renamed: list[dict] = []
    try:
        for op in plan.ops:
            if op.op == "mkdir":
                storage.makedirs(op.dst)
                continue
            if op.op == "transmittal":
                dst = _free_name(storage, op.dst)
                storage.write_new(dst, _make_transmittal(op, storage, s))
                done.append({"src": "(new transmittal)", "dst": dst})
                continue
            dst = _free_name(storage, op.dst)
            if dst != op.dst:
                renamed.append({"planned": op.dst, "actual": dst})
            storage.move(op.src, dst)
            if op.size >= 0 and storage.stat(dst).size != op.size:
                raise RuntimeError(f"اندازه فایل بعد از جابه‌جایی فرق دارد: {dst}")
            done.append({"src": op.src, "dst": dst})
        plan.status = "applied"
    except Exception as exc:  # stop at the first error and report what was done
        plan.status = "failed"
        plan.result["error"] = str(exc)
    plan.result.update({"moved": done, "renamed": renamed,
                        "applied_at": datetime.now(timezone.utc).isoformat(timespec="seconds")})
    _log(plan, done, storage, s, user)
    save_plan(plan, s)
    return plan


def _optional(storage: Storage, rel: str) -> bytes | None:
    return storage.read_bytes(rel) if storage.exists(rel) else None


def _make_transmittal(op, storage: Storage, s: Settings) -> bytes:
    from . import transmittal
    return transmittal.build(
        storage.read_bytes(op.src), op.data["tr_no"], op.data["tr_date"], op.data["rows"],
        sender_logo=_optional(storage, join(s.folder_basics, s.sender_logo)),
        project_logo=_optional(storage, join(s.folder_basics, s.project_logo)))


def _log(plan: Plan, done: list[dict], storage: Storage, s: Settings, user: str) -> None:
    if not done:
        return
    path = join(s.folder_log, LOG_FILE)
    buf = io.StringIO()
    w = csv.writer(buf)
    if not storage.exists(path):
        w.writerow(["time", "user", "plan_id", "source", "from", "to"])
    now = datetime.now().isoformat(timespec="seconds")
    for d in done:
        w.writerow([now, user, plan.id, plan.source, d["src"], d["dst"]])
    try:
        storage.append_text(path, buf.getvalue())
    except Exception as exc:  # the files are already moved; do not hide that
        plan.result["log_error"] = str(exc)


def result_fa(plan: Plan) -> str:
    moved = plan.result.get("moved", [])
    lines = []
    if plan.status == "applied":
        lines.append(f"انجام شد: {len(moved)} مورد جابه‌جا شد.")
    else:
        lines.append(f"متوقف شد بعد از {len(moved)} مورد. خطا: {plan.result.get('error')}")
    for tr, dst in dict.fromkeys((g["tr"], g["dst"]) for g in plan.groups):
        docs = "، ".join(g["key"] for g in plan.groups if g["tr"] == tr and "key" in g)
        lines.append(f"- {tr} → {dst}" + (f" ({docs})" if docs else ""))
    for r in plan.result.get("renamed", []):
        lines.append(f"- هم‌نام وجود داشت، با نام {r['actual']} ذخیره شد.")
    if plan.result.get("log_error"):
        lines.append(f"ثبت در لاگ نشد: {plan.result['log_error']}")
    return "\n".join(lines)
