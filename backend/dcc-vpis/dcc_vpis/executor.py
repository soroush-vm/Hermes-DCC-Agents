"""Applies a saved plan to the master Excel.

1. the Excel must be the same file the plan was made from (same SHA-256), and not open in Excel;
2. a copy of it is written to _BACKUP/VPIS/<name>_<time>.xlsx first;
3. only the cells in the plan are written (xlsx_patch), and the result is read back and checked;
4. every changed cell is logged in _LOG/vpis-log.csv.
"""

from __future__ import annotations

import csv
import hashlib
import io
from datetime import datetime, timedelta, timezone

import openpyxl

from . import xlsx_patch
from .config import Settings
from .planner import Plan, lock_files, save_plan
from .storage import Storage, join

LOG_FILE = "vpis-log.csv"


class PlanError(Exception):
    """The plan cannot be applied; the Excel was not touched."""


def check(plan: Plan, storage: Storage, s: Settings) -> bytes:
    if plan.status != "pending":
        raise PlanError(f"این طرح قبلاً اجرا شده است (وضعیت: {plan.status}).")
    if not plan.changes():
        raise PlanError("این طرح تغییری ندارد.")
    created = datetime.fromisoformat(plan.created_at)
    if datetime.now(timezone.utc) - created > timedelta(minutes=s.plan_ttl_minutes):
        raise PlanError("طرح قدیمی شده است؛ دوباره طرح بگیر.")
    for lock in lock_files(plan.master):
        if storage.exists(lock):
            raise PlanError("اکسل جامع الان در Excel باز است. اول آن را ببند، بعد دوباره تأیید کن.")
    data = storage.read_bytes(plan.master)
    if hashlib.sha256(data).hexdigest() != plan.master_sha:
        raise PlanError("اکسل جامع بعد از ساختن طرح تغییر کرده است. دوباره طرح بگیر.")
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


def apply(plan: Plan, storage: Storage, s: Settings, user: str = "chat") -> Plan:
    data = check(plan, storage, s)
    changes = {(c["row"], c["col"]): c["new"] for c in plan.changes()}
    patched = xlsx_patch.patch(data, plan.sheet, changes)
    _verify(patched, plan)

    name = plan.master.rsplit("/", 1)[-1]
    stem, _, ext = name.rpartition(".")
    backup = join(s.folder_backup, f"{stem}_{datetime.now().strftime('%Y%m%d-%H%M%S')}.{ext}")
    try:
        storage.write_new(backup, data)
    except Exception as exc:
        raise PlanError(f"نسخه پشتیبان ساخته نشد ({exc}); اکسل دست نخورد.")

    try:
        storage.write_over(plan.master, patched)
        if hashlib.sha256(storage.read_bytes(plan.master)).digest() != hashlib.sha256(patched).digest():
            raise RuntimeError("فایل نوشته‌شده با فایل ساخته‌شده یکی نیست.")
        plan.status = "applied"
    except Exception as exc:
        plan.status = "failed"
        plan.result["error"] = (f"{exc}. نسخه سالم قبلی در {backup} است؛ "
                                "اگر اکسل خراب شده، همان را جایگزین کن.")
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
    for g in plan.groups:
        for c in g["changes"]:
            w.writerow([now, user, plan.id, g["tr"], g["doc_no"], c["ref"], c["field"], c["old"], c["new"]])
    try:
        storage.append_text(path, buf.getvalue())
    except Exception as exc:
        plan.result["log_error"] = str(exc)


def result_fa(plan: Plan) -> str:
    if plan.status == "applied":
        lines = [f"انجام شد: {plan.result.get('cells', 0)} خانه در اکسل جامع نوشته شد.",
                 f"نسخه پشتیبان: {plan.result.get('backup')}"]
        for g in plan.groups:
            lines.append(f"- {g['tr']} → {g['doc_no']} (ردیف {g['row']})")
    else:
        lines = [f"انجام نشد. {plan.result.get('error', '')}"]
    if plan.result.get("log_error"):
        lines.append(f"ثبت در لاگ نشد: {plan.result['log_error']}")
    return "\n".join(lines)
