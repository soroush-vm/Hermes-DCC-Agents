"""The Excel stores dates as Jalali numbers, e.g. 14031214."""

from __future__ import annotations

from datetime import date, timedelta


def to_number(g: date) -> int:
    """date(2025, 3, 4) -> 14031214"""
    gy2 = g.year + 1 if g.month > 2 else g.year
    before = [0, 31, 59, 90, 120, 151, 181, 212, 243, 273, 304, 334][g.month - 1]
    days = (355666 + 365 * g.year + (gy2 + 3) // 4 - (gy2 + 99) // 100 + (gy2 + 399) // 400 + g.day + before)
    y = -1595 + 33 * (days // 12053)
    days %= 12053
    y += 4 * (days // 1461)
    days %= 1461
    if days > 365:
        y += (days - 1) // 365
        days = (days - 1) % 365
    m, d = (1 + days // 31, 1 + days % 31) if days < 186 else (7 + (days - 186) // 30, 1 + (days - 186) % 30)
    return y * 10000 + m * 100 + d


def to_date(value) -> date | None:
    """14031214 -> date(2025, 3, 4); None if it is not a real Jalali date."""
    if isinstance(value, bool) or value is None:
        return None
    try:
        n = int(str(value).strip().removesuffix(".0"))
    except ValueError:
        return None
    y, m, d = n // 10000, n // 100 % 100, n % 100
    if not (1300 <= y < 1500 and 1 <= m <= 12 and 1 <= d <= (31 if m < 7 else 30)):
        return None
    # 1 Farvardin is 20, 21 or 22 March
    offset = (m - 1) * 31 if m < 7 else 186 + (m - 7) * 30
    for day in (20, 21, 22):
        start = date(y + 621, 3, day)
        if to_number(start) == y * 10000 + 101:
            g = start + timedelta(days=offset + d - 1)
            return g if to_number(g) == n else None  # 30 Esfand of a common year
    return None


def show(value) -> str:
    """14031214 -> 1403/12/14 (anything else as it is)"""
    s = str(value) if value is not None else ""
    return f"{s[:4]}/{s[4:6]}/{s[6:]}" if to_date(value) else s
