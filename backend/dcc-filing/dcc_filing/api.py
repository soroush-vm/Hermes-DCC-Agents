"""HTTP API. Open WebUI reads /openapi.json and offers these operations as tools."""

from __future__ import annotations

from typing import Literal

from fastapi import Depends, FastAPI, Header, HTTPException
from pydantic import BaseModel, Field, field_validator

from . import executor, planner
from .config import Settings, get_settings
from .storage import make_storage, walk_files

app = FastAPI(
    title="dcc-filing",
    version="0.1.0",
    description="بایگانی فایل‌های OURS-INPUTS و VENDOR-INPUTS در پوشه‌های ترنسمیتال پروژه ۹۲۱. "
                "برای OURS-INPUTS اول inputs_list را نشان بده و بپرس کدام مدرک‌ها در ترنسمیتال جدید بروند. "
                "بعد با انتخاب کاربر طرح بگیر (filing_plan)، طرح را به کاربر نشان بده، و فقط بعد از تأیید کاربر filing_apply را صدا بزن.",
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
    source: Literal["ours", "vendor"] = Field(description="ours = OURS-INPUTS، vendor = VENDOR-INPUTS")
    select: list[str] = Field(
        default_factory=list,
        description='فقط برای ours: انتخاب کاربر از فهرست inputs_list، مثل ["1","3"] یا ["SCH-0001"] یا ["all"]. '
                    "این را فقط از حرف کاربر پر کن؛ اگر کاربر هنوز انتخاب نکرده، خالی بگذار تا فهرست برگردد.")
    one_transmittal: bool | None = Field(
        default=None, description="true = همه انتخاب‌ها در یک ترنسمیتال، false = هر مدرک ترنسمیتال جدا. "
                                  "فقط اگر کاربر گفت پر کن.")
    allow_duplicate: bool = Field(default=False, description="اجازه ارسال دوباره مدرک-ریویژنی که قبلاً ارسال شده")

    @field_validator("select", mode="before")
    @classmethod
    def _as_list(cls, v):  # models sometimes send 1 or "1,3" instead of a list
        return [] if v is None else [str(x) for x in v] if isinstance(v, list) else [str(v)]


@app.get("/health", include_in_schema=False)
def health():
    return {"ok": True}


@app.get("/inputs/{source}", operation_id="inputs_list", dependencies=[Depends(auth)],
         summary="فهرست شماره‌دار مدرک‌های OURS-INPUTS برای انتخاب کاربر، یا فایل‌های VENDOR-INPUTS")
def inputs_list(source: Literal["ours", "vendor"], s: Settings = Depends(get_settings)):
    if source == "ours":
        return planner.list_ours(storage(), s)
    folder = s.folder_vendor_inputs
    files = [{"path": e.path, "size": e.size} for e in walk_files(storage(), folder)]
    return {"folder": folder, "count": len(files), "files": files}


@app.post("/plans", operation_id="filing_plan", dependencies=[Depends(auth)],
          summary="ساخت طرح بایگانی (هیچ فایلی جابه‌جا نمی‌شود)")
def filing_plan(req: PlanRequest, s: Settings = Depends(get_settings)):
    if req.source == "ours":
        if not any(x.strip() for x in req.select):  # nothing is filed before the user has picked
            return {"plan_id": None, "needs_selection": True, **planner.list_ours(storage(), s)}
        plan = planner.plan_ours(storage(), s, req.select, req.allow_duplicate, req.one_transmittal)
    else:
        plan = planner.plan_vendor(storage(), s)
    planner.save_plan(plan, s)
    return {"plan_id": plan.id, "moves": sum(o.op == "move" for o in plan.ops),
            "groups": plan.groups, "problems": plan.problems, "summary": plan.summary_fa()}


@app.post("/plans/{plan_id}/apply", operation_id="filing_apply", dependencies=[Depends(auth)],
          summary="اجرای طرح؛ فقط بعد از تأیید صریح کاربر")
def filing_apply(plan_id: str, s: Settings = Depends(get_settings),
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
