"""HTTP API. Open WebUI reads /openapi.json and offers these operations as tools."""

from __future__ import annotations

from typing import Literal

from fastapi import Depends, FastAPI, Header, HTTPException
from pydantic import BaseModel, Field

from . import executor, planner
from .config import Settings, get_settings
from .master import Master
from .storage import make_storage

app = FastAPI(
    title="dcc-vpis",
    version="0.1.0",
    description="به‌روزرسانی اکسل جامع VPIS پروژه ۹۲۱ از روی پوشه‌های ترنسمیتال. "
                "اول طرح بگیر (vpis_plan)، طرح را به کاربر نشان بده، و فقط بعد از تأیید کاربر vpis_apply را صدا بزن.",
)

_storage = None


def storage():
    global _storage
    if _storage is None:
        _storage = make_storage(get_settings())
    return _storage


def auth(authorization: str = Header(default=""), s: Settings = Depends(get_settings)):
    if s.api_key and authorization != f"Bearer {s.api_key}":
        raise HTTPException(401, "bad api key")


class PlanRequest(BaseModel):
    source: Literal["all", "sent", "received"] = Field(
        default="all", description="sent = ترنسمیتال‌های ما، received = پاسخ‌های PSM، all = هر دو")
    tr: str | None = Field(default=None, description="فقط همین ترنسمیتال، مثل AISPC-10-VPIS-DTA_PSM-TR-0505 (اختیاری)")


@app.get("/health", include_in_schema=False)
def health():
    return {"ok": True}


@app.post("/plans", operation_id="vpis_plan", dependencies=[Depends(auth)],
          summary="ساخت طرح به‌روزرسانی اکسل جامع (هیچ چیزی نوشته نمی‌شود)")
def vpis_plan(req: PlanRequest, s: Settings = Depends(get_settings)):
    plan = planner.plan_update(storage(), s, req.source, req.tr)
    planner.save_plan(plan, s)
    return {"plan_id": plan.id, "cells": len(plan.changes()), "groups": plan.groups,
            "problems": plan.problems, "summary": plan.summary_fa()}


@app.post("/plans/{plan_id}/apply", operation_id="vpis_apply", dependencies=[Depends(auth)],
          summary="اجرای طرح؛ فقط بعد از تأیید صریح کاربر")
def vpis_apply(plan_id: str, s: Settings = Depends(get_settings),
               x_openwebui_user_name: str = Header(default="chat")):
    try:
        plan = planner.load_plan(plan_id, s)
    except (FileNotFoundError, ValueError):
        raise HTTPException(404, "طرحی با این شناسه نیست.")
    try:
        plan = executor.apply(plan, storage(), s, user=x_openwebui_user_name)
    except executor.PlanError as exc:
        raise HTTPException(409, str(exc))
    return {"status": plan.status, "result": plan.result, "summary": executor.result_fa(plan)}


@app.get("/documents/{doc_no}", operation_id="vpis_document", dependencies=[Depends(auth)],
         summary="وضعیت یک مدرک در اکسل جامع (ریویژن، کد، همه رفت‌وبرگشت‌ها)")
def vpis_document(doc_no: str, s: Settings = Depends(get_settings)):
    path = planner.find_master(storage(), s)
    if not path:
        raise HTTPException(404, "فایل VPIS هنوز ساخته نشده است؛ اول vpis_plan و vpis_apply.")
    m = Master(storage().read_bytes(path), s.vpis_sheet)
    key = doc_no.strip().upper()
    row = m.find_row(key)
    if row is None:
        hits = [d for d in m.doc_rows if key in d]
        if len(hits) == 1:
            row = m.find_row(hits[0])
        elif hits:
            return {"found": False, "candidates": hits[:20]}
    if row is None:
        raise HTTPException(404, "این مدرک در اکسل جامع نیست.")
    return {"found": True, **m.row_summary(row)}
