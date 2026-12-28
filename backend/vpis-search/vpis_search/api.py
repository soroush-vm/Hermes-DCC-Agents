"""HTTP API. Open WebUI reads /openapi.json and offers the two operations as tools."""

from __future__ import annotations

from functools import lru_cache
from typing import Literal

from fastapi import Depends, FastAPI, Header, HTTPException
from pydantic import BaseModel, Field

from . import check as checker
from . import search as searcher
from .config import get_settings
from .service import VpisFile

app = FastAPI(
    title="vpis-search",
    version="0.1.0",
    description="جست‌وجو در اکسل VPIS پروژه ۹۲۱ (vpis_search) و پیدا کردن ایرادهای آن (vpis_check). فقط خواندنی.",
)


@lru_cache
def vpis_file() -> VpisFile:
    return VpisFile(get_settings())


def auth(authorization: str = Header(default="")):
    key = get_settings().api_key
    if key and authorization != f"Bearer {key}":
        raise HTTPException(401, "bad api key")


def load(f: VpisFile):
    try:
        return f.load()
    except FileNotFoundError:
        raise HTTPException(404, f"فایل {f.s.vpis_master} روی فایل‌سرور نیست.")
    except ValueError as exc:
        raise HTTPException(422, str(exc))
    except Exception as exc:
        raise HTTPException(503, f"فایل {f.s.vpis_master} خوانده نشد: {exc}")


class SearchRequest(BaseModel):
    query: str = Field(default="", description="بخشی از شماره مدرک، عنوان، نام مسئول یا شماره ترنسمیتال؛ "
                                               "مثل SCH-0001 یا MEMBRANE یا TR-0505. اگر فقط فیلتر لازم است خالی بماند.")
    state: Literal["", "with_psm", "with_dta", "approved", "not_sent", "void"] = Field(
        default="", description="with_psm = دست کارفرما و منتظر جواب، with_dta = جواب آمده و دست ماست، "
                                "approved = CODE 1، not_sent = هنوز ارسال نشده، void = باطل‌شده")
    status: Literal["", "CODE 1", "CODE 2", "CODE 3", "CODE 4", "NO CODE"] = Field(
        default="", description="آخرین کد مدرک")
    discipline: str = Field(default="", description="کد دوحرفی دیسیپلین، مثل PR یا ME؛ برای TQها: TQ")
    responsible: str = Field(default="", description="نام مسئول یا بخشی از آن")
    doc_class: str = Field(default="", description="Class مدرک: 1A یا 2A یا 3")
    min_days: int = Field(default=0, ge=0, description="حداقل روز گذشته از آخرین ارسال یا جواب. "
                                                       "«بیشتر از ۳۰ روز بی‌جواب» = state=with_psm و min_days=31")
    sent_from: int = Field(default=0, description="ارسال‌شده از این تاریخ شمسی، مثل 14050901")
    sent_to: int = Field(default=0, description="ارسال‌شده تا این تاریخ شمسی، مثل 14050930")
    late: bool = Field(default=False, description="فقط مدارکی که تاریخ برنامه‌شان گذشته و هنوز ارسال نشده‌اند")
    limit: int = Field(default=30, ge=1, le=300, description="حداکثر ردیف در جدول")


class CheckRequest(BaseModel):
    rule: Literal[("", *checker.RULES)] = Field(
        default="", description="فقط این قانون؛ خالی = همه. نام قانون‌ها در نتیجهٔ بررسی کامل آمده است.")
    doc_no: str = Field(default="", description="فقط این مدرک، یا بخشی از شماره‌اش (اختیاری)")
    limit: int = Field(default=10, ge=1, le=300, description="حداکثر نمونه برای هر قانون")


@app.get("/health", include_in_schema=False)
def health():
    return {"ok": True}


@app.post("/search", operation_id="vpis_search", dependencies=[Depends(auth)],
          summary="گشتن و فیلتر کردن مدارک در اکسل VPIS، شمردن آن‌ها، و دیدن سابقهٔ یک مدرک")
def vpis_search(req: SearchRequest, f: VpisFile = Depends(vpis_file)):
    reg, today = load(f), f.today()
    docs = searcher.search(reg, today, **req.model_dump(exclude={"limit"}))
    summary = (searcher.empty_columns_fa(reg, req.late, req.responsible)
               or searcher.summary_fa(docs, today, req.limit, req.late))
    return {"total": len(docs), "summary": summary,
            "source": f.source_fa()}


@app.post("/check", operation_id="vpis_check", dependencies=[Depends(auth)],
          summary="پیدا کردن ایرادهای اکسل VPIS با آدرس خانه (چیزی اصلاح نمی‌شود)")
def vpis_check(req: CheckRequest, f: VpisFile = Depends(vpis_file)):
    reg = load(f)
    issues = [i for i in checker.check(reg, f.today())
              if (not req.rule or i.rule == req.rule) and req.doc_no.strip().upper() in i.doc_no]
    return {"errors": sum(i.is_error for i in issues), "warnings": sum(not i.is_error for i in issues),
            "summary": checker.summary_fa(reg, issues, req.limit), "source": f.source_fa()}
