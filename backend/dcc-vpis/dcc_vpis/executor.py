"""Applies a saved plan to the master Excel.

1. the Excel must be the same file the plan was made from (same SHA-256), and not open in Excel;
2. a copy of it is written to _BACKUP/VPIS/<name>_<time>.xlsx first;
3. only the cells in the plan are written (xlsx_patch), columns are made wide enough for their
   text (autofit), and the result is read back and checked;
4. every changed cell is logged in _LOG/vpis-log.csv.
"""

from __future__ import annotations

import csv
import hashlib
import io
from datetime import datetime, timedelta, timezone

import openpyxl

from . import autofit, xlsx_patch
from .config import Settings
from .master import Master
from .planner import Plan, lock_files, save_plan
from .storage import Storage, join

LOG_FILE = "vpis-log.csv"


class PlanError(Exception):
    """The plan cannot be applied; the Excel was not touched."""


def check(plan: Plan, storage: Storage, s: Settings) -> bytes:
    if plan.status != "pending":
        raise PlanError(f"این طرح قبلاً اجرا شده است (وضعیت: {plan.status}).")
    if not plan.changes() and not plan.create:
        raise PlanError("این طرح تغییری ندارد.")
    created = datetime.fromisoformat(plan.created_at)
    if datetime.now(timezone.utc) - created > timedelta(minutes=s.plan_ttl_minutes):
        raise PlanError("طرح قدیمی شده است؛ دوباره طرح بگیر.")
    base = plan.base or plan.master
    if plan.create:
        if storage.exists(plan.master):
            raise PlanError(f"فایل {plan.master} در این فاصله ساخته شده است. دوباره طرح بگیر.")
    else:
        for lock in lock_files(plan.master):
            if storage.exists(lock):
                raise PlanError("اکسل VPIS الان در Excel باز است. اول آن را ببند، بعد دوباره تأیید کن.")
    data = storage.read_bytes(base)
    if hashlib.sha256(data).hexdigest() != plan.master_sha:
        raise PlanError(f"{base} بعد از ساختن طرح تغییر کرده است. دوباره طرح بگیر.")
    return data


def _verify(patched: bytes, plan: Plan) -> None:
    ws = openpyxl.load_workbook(io.BytesIO(patched), data_only=True)[plan.sheet]
    final = {c["ref"]: c for c in plan.changes()}  # a cell changed twice keeps the last value
    for ref, c in final.items():
        got = ws.cell(c["row"], c["col"]).value
        want = c["new"]
        if (got in (None, "") and want in (None, "")) or got == want:
            continue
        raise RuntimeError(f"خانه {ref} درست نوشته نشد ({got!r} به جای {want!r}).")


def fit_columns(data: bytes, sheet: str, added: set[int] = frozenset()) -> bytes:
    """No text of ours on two lines, and no tracking column of ours hidden (column U, where
    Doc. Rev. goes, is hidden in the client's blank form)."""
    m = Master(data, sheet)
    return autofit.fit(data, sheet, m.texts_to_fit(), show=set(added) | {m.col("rev")} - {None})


def _backup(storage: Storage, s: Settings, master: str, data: bytes) -> str:
    stem, _, ext = master.rsplit("/", 1)[-1].rpartition(".")
    path = join(s.folder_backup, f"{stem}_{datetime.now().strftime('%Y%m%d-%H%M%S-%f')[:-3]}.{ext}")
    try:
        storage.write_new(path, data)
    except Exception as exc:
        raise PlanError(f"نسخه پشتیبان ساخته نشد ({exc}); اکسل دست نخورد.")
    return path


def refit(storage: Storage, s: Settings) -> str:
    """Fixes the column widths of the working file as it is now; no value is changed.
    Returns the backup path, or "" if there was nothing to do."""
    if not storage.exists(s.vpis_master):
        raise PlanError(f"فایل {s.vpis_master} هنوز ساخته نشده است.")
    if any(storage.exists(lock) for lock in lock_files(s.vpis_master)):
        raise PlanError("اکسل VPIS الان در Excel باز است. اول آن را ببند.")
    data = storage.read_bytes(s.vpis_master)
    fitted = fit_columns(data, s.vpis_sheet)
    if fitted == data:
        return ""
    backup = _backup(storage, s, s.vpis_master, data)
    storage.write_over(s.vpis_master, fitted)
    return backup


def apply(plan: Plan, storage: Storage, s: Settings, user: str = "chat") -> Plan:
    data = check(plan, storage, s)
    changes = {(c["row"], c["col"]): c["new"] for c in plan.changes()}
    patched = data if not changes else xlsx_patch.patch(data, plan.sheet, changes, header_row=plan.header_row or None,
                                extend_cols=sorted({c["col"] for c in plan.header_changes}) or None)
    patched = fit_columns(patched, plan.sheet, {c["col"] for c in plan.header_changes})
    _verify(patched, plan)

    backup = ""
    if not plan.create:
        backup = _backup(storage, s, plan.master, data)

    try:
        if plan.create:
            storage.write_new(plan.master, patched)  # the template in 00-BASICS is never written
        else:
            storage.write_over(plan.master, patched)
        if hashlib.sha256(storage.read_bytes(plan.master)).digest() != hashlib.sha256(patched).digest():
            raise RuntimeError("فایل نوشته‌شده با فایل ساخته‌شده یکی نیست.")
        plan.status = "applied"
    except Exception as exc:
        plan.status = "failed"
        plan.result["error"] = (f"{exc}. نسخه سالم قبلی در {backup} است؛ اگر اکسل خراب شده، همان را جایگزین کن."
                                if backup else str(exc))
    plan.result.update({"backup": backup, "cells": len(changes),
                        "applied_at": datetime.now(timezone.utc).isoformat(timespec="seconds")})
    if plan.status == "applied":
        _log(plan, storage, s, user)
    save_plan(plan, s)
    return plan


def _log(plan: Plan, storage: Storage, s: Settings, user: str) -> None:
    path = join(s.folder_log, LOG_FILE)
    buf = io.StringIO()
    w = csv.writer(buf)
    if not storage.exists(path):
        w.writerow(["time", "user", "plan_id", "transmittal", "doc_no", "cell", "field", "old", "new"])
    now = datetime.now().isoformat(timespec="seconds")
    for c in plan.header_changes:
        w.writerow([now, user, plan.id, "", "", c["ref"], c["field"], c["old"], c["new"]])
    for g in plan.groups:
        for c in g["changes"]:
            w.writerow([now, user, plan.id, g["tr"], g["doc_no"], c["ref"], c["field"], c["old"], c["new"]])
    try:
        storage.append_text(path, buf.getvalue())
    except Exception as exc:
        plan.result["log_error"] = str(exc)


def result_fa(plan: Plan) -> str:
    if plan.status == "applied":
        lines = [f"انجام شد: {plan.result.get('cells', 0)} خانه در {plan.master} نوشته شد."]
        if plan.create:
            lines.append(f"فایل {plan.master} از روی قالب {plan.base} ساخته شد.")
        else:
            lines.append(f"نسخه پشتیبان: {plan.result.get('backup')}")
        for g in plan.groups:
            lines.append(f"- {g['tr']} → {g['doc_no']} (ردیف {g['row']})")
    else:
        lines = [f"انجام نشد. {plan.result.get('error', '')}"]
    if plan.result.get("log_error"):
        lines.append(f"ثبت در لاگ نشد: {plan.result['log_error']}")
    return "\n".join(lines)
