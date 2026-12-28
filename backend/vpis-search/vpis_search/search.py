"""vpis_search: filter the documents and show them as a table."""

from __future__ import annotations

from collections import Counter
from datetime import date

from . import jalali
from .register import STATES, Document, Register, text


def _norm(v) -> str:
    """Same letters for Arabic/Persian keyboards, and DTA/PSM = DTA_PSM."""
    s = text(v).upper().translate(str.maketrans("يك/۰۱۲۳۴۵۶۷۸۹", "یک_0123456789"))
    return s.replace("\u200c", "")


def _haystack(d: Document) -> str:
    parts = [d["doc_no"], d["title"], d["responsible"]]
    parts += [x for t in d.trips for x in (t["tr"], t["answer"])]
    return "\n".join(_norm(p) for p in parts)


def _status(v: str) -> str:
    """'3', 'code3' and 'CODE 3' are the same."""
    s = _norm(v).replace(" ", "")
    return "CODE " + s[-1] if s[-1:].isdigit() else ("NO CODE" if s == "NOCODE" else s)


def search(reg: Register, today: date, query: str = "", state: str = "", status: str = "",
           discipline: str = "", responsible: str = "", doc_class: str = "", min_days: int = 0,
           sent_from: int = 0, sent_to: int = 0, late: bool = False) -> list[Document]:
    words = _norm(query).split()
    out = []
    for d in reg.documents:
        if words:
            hay = _haystack(d)
            if not all(w in hay for w in words):
                continue
        if state and d.state != state:
            continue
        if status and _status(d.status) != _status(status):
            continue
        if discipline and _norm(d["discipline"]) != _norm(discipline):
            continue
        if responsible and _norm(responsible) not in _norm(d["responsible"]):
            continue
        if doc_class and _norm(d["class"]) != _norm(doc_class):
            continue
        if min_days and (d.days(today) is None or d.days(today) < min_days):
            continue
        if sent_from or sent_to:
            dates = [int(t["date"]) for t in d.trips if jalali.to_date(t["date"])]
            if not any((sent_from or 0) <= n <= (sent_to or 99999999) for n in dates):
                continue
        if late and not (d.state == "not_sent" and planned(d) and planned(d) < today):
            continue
        out.append(d)
    if min_days or state in ("with_psm", "with_dta"):
        out.sort(key=lambda d: -(d.days(today) or 0))  # longest wait first
    elif late:
        out.sort(key=planned)
    return out


def empty_columns_fa(reg: Register, late: bool, responsible: str) -> str:
    """Why nothing can be found: the filter needs a column that nobody has filled yet."""
    needed = [("planned_first", "PLANNED ISSUE DATE (FIRST)", late), ("responsible", "مسئول", bool(responsible))]
    names = [label for name, label, used in needed if used and not any(d[name] for d in reg.documents)]
    return f"ستون {' و '.join(names)} در این اکسل خالی است، پس این جست‌وجو جوابی ندارد." if names else ""


def planned(d: Document) -> date | None:
    v = d["planned_first"]
    return v.date() if hasattr(v, "date") else None


def counts(docs: list[Document]) -> dict:
    return {
        "state": dict(Counter(STATES[d.state] for d in docs).most_common()),
        "status": dict(Counter(d.status or "بدون کد" for d in docs).most_common()),
        "discipline": dict(Counter(text(d["discipline"]) or "خالی" for d in docs).most_common()),
    }


def _table(head: list[str], rows: list[list]) -> list[str]:
    lines = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    return lines + ["| " + " | ".join(text(c).replace("|", "/") or "—" for c in r) + " |" for r in rows]


def summary_fa(docs: list[Document], today: date, limit: int, late: bool = False) -> str:
    if not docs:
        return "مدرکی با این مشخصات در VPIS پیدا نشد."
    if len(docs) == 1:
        return _one(docs[0], today)
    c = counts(docs)
    lines = [f"{len(docs)} مدرک پیدا شد."]
    for label, name in (("وضعیت", "state"), ("کد", "status"), ("دیسیپلین", "discipline")):
        lines.append(f"- {label}: " + "، ".join(f"{k}: {n}" for k, n in c[name].items()))
    lines.append("")
    head = ["شماره مدرک", "عنوان", "Rev.", "کد", "وضعیت", "مسئول",
            "تاریخ برنامه (FIRST)" if late else "آخرین تاریخ", "روز تأخیر" if late else "روز گذشته"]
    rows = []
    for d in docs[:limit]:
        when, n = ((planned(d), (today - planned(d)).days) if late
                   else (jalali.show(d.last_date), d.days(today)))
        rows.append([d.doc_no, d["title"], d.rev, d.status, STATES[d.state], d["responsible"], when, n])
    lines += _table(head, rows)
    if len(docs) > limit:
        lines.append(f"\n{limit} مورد اول از {len(docs)} مورد نشان داده شد.")
    return "\n".join(lines)


def _one(d: Document, today: date) -> str:
    lines = [f"**{d.doc_no}** (ردیف {d.row})", f"- عنوان: {text(d['title'])}"]
    for label, v in (("مسئول", d["responsible"]), ("دیسیپلین", d["discipline"]), ("Class", d["class"]),
                     ("POI", d["poi_first"]), ("Rev.", d.rev), ("کد", d.status), ("وضعیت", STATES[d.state])):
        if text(v):
            lines.append(f"- {label}: {text(v)}")
    if d.days(today) is not None:
        lines.append(f"- آخرین تاریخ: {jalali.show(d.last_date)} ({d.days(today)} روز پیش)")
    if d.trips:
        lines.append("")
        lines += _table(["دور", "DTA. TR", "Date", "PSM-COMMENTS", "Date", "ST."],
                        [[i, t["tr"], jalali.show(t["date"]), t["answer"], jalali.show(t["answer_date"]), t["code"]]
                         for i, t in enumerate(d.trips, 1)])
    return "\n".join(lines)
