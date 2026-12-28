"""vpis_check: finds mistakes in the VPIS sheet and says in which cell.

The rules come from platform-api (dcc_rules_v1.yaml), changed for the file that dcc-vpis makes.
Columns that dcc-vpis leaves empty on purpose are never a mistake; they are only counted.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime

from . import jalali
from .register import Document, Register, dash, text

DOC_NO = re.compile(r"AISPC-10-\d{3,4}-VP-[A-Z]{2,4}-([A-Z]{2})-\d{4}-[A-Z]{2,3}-\d{4}")
OUR_TR = re.compile(r"AISPC-10-VPIS-DTA[_/]PSM-TR-\d{4}", re.IGNORECASE)
PSM_TR = re.compile(r"AISPC-10-VPIS-PSM[_/]DTA-TR-\d{4}", re.IGNORECASE)
CODES = {"CODE 1", "CODE 2", "CODE 3", "CODE 4", "NO CODE", "-"}
ALLOWED = {
    "poi_first": {"IFA", "IFR", "IFI"},
    "class": {"1A", "2A", "3"},
    "holder": {"DTA", "PSM"},
}
REVISIONS = {"rev": re.compile(r"A\d+"), "b_rev": re.compile(r"B\d+")}
ANY_REVISION = re.compile(r"[AB]\d+")

# rule -> (is it an error, title)
RULES = {
    "doc_number": (True, "قالب شمارهٔ مدرک اشتباه است"),
    "duplicate": (True, "شمارهٔ مدرک تکراری است"),
    "date": (True, "تاریخ شمسی معتبر نیست"),
    "date_order": (True, "ترتیب تاریخ‌ها درست نیست"),
    "discipline": (False, "DISCIPLINE با شمارهٔ مدرک نمی‌خواند"),
    "revision": (False, "قالب ریویژن اشتباه است"),
    "status": (False, "کد وضعیت غیرمجاز است"),
    "status_match": (False, "ST. ردیف با آخرین پاسخ PSM نمی‌خواند"),
    "holder": (False, "DTA~PSM با رفت‌وبرگشت‌ها نمی‌خواند"),
    "transmittal": (False, "شمارهٔ ترنسمیتال در ستون اشتباه است"),
    "value": (False, "مقدار غیرمجاز در POI، Class یا DTA~PSM"),
    "planned_date": (False, "PLANNED ISSUE DATE به شکل تاریخ ذخیره نشده"),
    "weight": (False, "جمع Weight Factor برابر ۱ نیست"),
}
# dcc-vpis does not fill these; people do
LEFT_EMPTY = {"responsible": "مسئول", "no": "No.", "planned_first": "PLANNED (FIRST)",
              "planned_final": "PLANNED (FINAL)", "poi_final": "P.O.I FINAL", "weight": "Weight Factor"}


@dataclass
class Issue:
    rule: str
    cell: str
    doc_no: str
    message: str

    @property
    def is_error(self) -> bool:
        return RULES[self.rule][0]


def check(reg: Register, today: date) -> list[Issue]:
    issues: list[Issue] = []
    seen: dict[str, int] = {}
    for d in reg.documents:
        def add(rule, cell, message):
            issues.append(Issue(rule, cell, d.doc_no, message))

        if d.doc_no in seen:
            add("duplicate", d.cells["doc_no"], f"قبلاً در ردیف {seen[d.doc_no]} آمده است")
        seen.setdefault(d.doc_no, d.row)
        if not d.is_tq:  # TQ rows have their own numbers and rules
            _document(d, add)
        _codes(d, add)
        _dates(d, add, today)
        _trips(d, add)
    issues += _weight(reg)
    order = list(RULES)
    return sorted(issues, key=lambda i: order.index(i.rule))


def _document(d: Document, add) -> None:
    m = DOC_NO.fullmatch(d.doc_no)
    if not m:
        add("doc_number", d.cells["doc_no"], f"«{d.doc_no}»")
    elif d["discipline"] and text(d["discipline"]).upper() != m.group(1):
        add("discipline", d.cells["discipline"], f"نوشته «{text(d['discipline'])}»، در شماره «{m.group(1)}»")
    for name, pattern in REVISIONS.items():
        if name == "rev" and "b_rev" not in d.cells:
            pattern = ANY_REVISION  # no separate column: dcc-vpis writes B revisions here too
        if d[name] and not pattern.fullmatch(text(d[name])):
            add("revision", d.cells[name], f"«{text(d[name])}»")
    for name, allowed in ALLOWED.items():
        if d[name] and text(d[name]) not in allowed:
            add("value", d.cells[name], f"«{text(d[name])}»؛ مجاز: {'، '.join(sorted(allowed))}")
    for name in ("planned_first", "planned_final"):
        if d[name] is not None and not isinstance(d[name], (datetime, date)):
            add("planned_date", d.cells[name], f"«{text(d[name])}»")


def _codes(d: Document, add) -> None:
    for src, name in [(d, "status")] + [(t, "code") for t in d.trips]:
        if src[name] and text(src[name]).upper() not in CODES:
            add("status", src.cells[name], f"«{text(src[name])}»")


def _dates(d: Document, add, today: date) -> None:
    before = None  # latest date so far in this row
    for t in d.trips:
        for name in ("date", "answer_date"):
            if dash(t[name]):
                continue
            day = jalali.to_date(t[name])
            if day is None:
                add("date", t.cells[name], f"«{text(t[name])}»")
            elif day > today:
                add("date", t.cells[name], f"{jalali.show(t[name])} هنوز نرسیده است")
            else:
                if before and day < before[0]:
                    add("date_order", t.cells[name], f"{jalali.show(t[name])} قبل از {before[1]} است")
                before = max(before or (day, ""), (day, f"{jalali.show(t[name])} ({t.cells[name]})"))


def _trips(d: Document, add) -> None:
    for t in d.trips:
        if PSM_TR.search(text(t["tr"])):
            add("transmittal", t.cells["tr"], "شمارهٔ ترنسمیتال PSM در ستون DTA. TR است")
        if OUR_TR.search(text(t["answer"])):
            add("transmittal", t.cells["answer"], "شمارهٔ ترنسمیتال ما در ستون PSM-COMMENTS است")
        if t["tr"] is None:
            add("transmittal", t.cells["tr"], "این دور پر شده ولی DTA. TR خالی است")
    if not d.trips or d.void:
        return
    last = d.trips[-1]
    if not dash(last["code"]) and d["status"] and text(d["status"]).upper() != text(last["code"]).upper():
        add("status_match", d.cells["status"],
            f"ST. ردیف «{text(d['status'])}» است ولی آخرین پاسخ ({last.cells['code']}) «{text(last['code'])}»")
    if "holder" in d.cells:
        # After CODE 1 the cell is empty; NO CODE and "-" say nothing about who has it
        want = {"with_psm": "PSM", "with_dta": "DTA", "approved": ""}[d.state]
        have = text(d["holder"]).upper()
        if have != want and (have in ("", "DTA", "PSM")):
            add("holder", d.cells["holder"], f"نوشته «{have or 'خالی'}»، باید «{want or 'خالی'}» باشد")


def _weight(reg: Register) -> list[Issue]:
    docs = [d for d in reg.documents if not d.is_tq]
    weights = [d["weight"] for d in docs if isinstance(d["weight"], (int, float))]
    # While some are still empty the sum cannot be right, so it is not a mistake yet
    if not docs or len(weights) < sum(1 for d in docs if not d.void) or abs(sum(weights) - 1) < 0.001:
        return []
    return [Issue("weight", "", "", f"جمع {sum(weights):.4f} است")]


def left_empty(reg: Register) -> dict[str, int]:
    out = {}
    for name, label in LEFT_EMPTY.items():
        n = sum(1 for d in reg.documents if name in reg.columns and d[name] is None and not d.is_tq and not d.void)
        if n:
            out[label] = n
    return out


def summary_fa(reg: Register, issues: list[Issue], limit: int) -> str:
    errors = sum(i.is_error for i in issues)
    lines = [f"{len(reg.documents)} مدرک بررسی شد: {errors} خطا و {len(issues) - errors} هشدار."]
    for rule, (is_error, title) in RULES.items():
        found = [i for i in issues if i.rule == rule]
        if not found:
            continue
        lines.append(f"\n**{'خطا' if is_error else 'هشدار'}: {title}** ({len(found)} مورد، rule={rule})")
        for i in found[:limit]:
            lines.append(f"- {' '.join(x for x in (i.cell, i.doc_no) if x)}: {i.message}".replace("- : ", "- "))
        if len(found) > limit:
            lines.append(f"- و {len(found) - limit} مورد دیگر")
    empty = left_empty(reg)
    if empty:
        lines.append("\nخانه‌های خالی که باید دستی پر شوند (خطا نیستند): "
                     + "، ".join(f"{k}: {n}" for k, n in empty.items()))
    return "\n".join(lines)
