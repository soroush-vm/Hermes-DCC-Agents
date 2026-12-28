"""Loads the Excel; it is read again only when the file has changed."""

from __future__ import annotations

from datetime import date, datetime
from zoneinfo import ZoneInfo

from . import jalali
from .config import Settings
from .register import Register, read_register
from .storage import make_reader


class VpisFile:
    def __init__(self, s: Settings, reader=None):
        self.s = s
        self.reader = reader or make_reader(s)
        self._stamp = None
        self._register: Register | None = None

    def load(self) -> Register:
        stamp = self.reader.stamp(self.s.vpis_master)
        if stamp != self._stamp:
            self._register = read_register(self.reader.read(self.s.vpis_master), self.s.vpis_sheet)
            self._stamp = stamp
        return self._register

    def today(self) -> date:
        return datetime.now(ZoneInfo(self.s.timezone)).date()

    def source_fa(self) -> str:
        """Which file the answer comes from and when it was last saved."""
        saved = datetime.fromtimestamp(self._stamp[0], ZoneInfo(self.s.timezone))
        return f"منبع: {self.s.vpis_master}، آخرین ذخیره {jalali.show(jalali.to_number(saved.date()))} ساعت {saved:%H:%M}"
