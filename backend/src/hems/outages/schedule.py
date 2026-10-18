"""Розклад відключень на добу та висновки з нього.

Вікна зберігаються яклокальний час «HH:MM» — саме так їх публікують постачальники.
Головне, заради чого розклад потрібен системі: скільки заряду треба мати на початок
наступного вікна, щоб пережити його без мережі.
"""

from __future__ import annotations

import json
from datetime import date as Date, datetime, time, timedelta
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

DEFAULT_PATH = Path(__file__).resolve().parents[3] / "data" / "schedules.json"


class Window(BaseModel):
    start: str = Field(pattern=r"^\d{2}:\d{2}$")
    end: str = Field(pattern=r"^\d{2}:\d{2}$")
    kind: Literal["off", "maybe"] = "off"

    def bounds(self, day: Date) -> tuple[datetime, datetime]:
        s = datetime.combine(day, time.fromisoformat(self.start))
        e = datetime.combine(day, time.fromisoformat(self.end))
        # «22:00–00:00» і подібні вікна переходять через північ
        return (s, e + timedelta(days=1)) if e <= s else (s, e)

    @property
    def hours(self) -> float:
        s, e = self.bounds(Date(2000, 1, 1))
        return (e - s).total_seconds() / 3600


class DaySchedule(BaseModel):
    date: str
    provider: str = ""
    group: str = ""
    source: str = "manual"
    updated_at: str = ""
    windows: list[Window] = []

    @property
    def day(self) -> Date:
        return Date.fromisoformat(self.date)

    @property
    def total_hours(self) -> float:
        return round(sum(w.hours for w in self.windows), 2)


class ScheduleStore:
    """Розклади за датою. Ключ — дата, бо графік міняється щодня."""

    def __init__(self, path: Path | None = None):
        self.path = path or DEFAULT_PATH

    def _read(self) -> dict[str, dict]:
        if not self.path.exists():
            return {}
        return json.loads(self.path.read_text(encoding="utf-8"))

    def save(self, schedule: DaySchedule) -> None:
        data = self._read()
        schedule.updated_at = datetime.now().isoformat(timespec="seconds")
        data[schedule.date] = schedule.model_dump()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")

    def get(self, day: Date) -> DaySchedule | None:
        raw = self._read().get(day.isoformat())
        return DaySchedule.model_validate(raw) if raw else None

    def around(self, now: datetime) -> list[DaySchedule]:
        """Сьогодні й завтра — горизонт, на якому взагалі публікують графіки."""
        days = [now.date(), now.date() + timedelta(days=1)]
        return [s for s in (self.get(d) for d in days) if s]


def next_window(schedules: list[DaySchedule], now: datetime) -> tuple[Window, datetime, datetime] | None:
    """Найближче вікно, яке ще не скінчилось (поточне вважається найближчим)."""
    upcoming = []
    for s in schedules:
        for w in s.windows:
            start, end = w.bounds(s.day)
            if end > now:
                upcoming.append((w, start, end))
    return min(upcoming, key=lambda x: x[1]) if upcoming else None


def required_soc_pct(
    hours: float, avg_load_w: float, usable_kwh: float, cutoff_pct: float
) -> float | None:
    """Заряд, потрібний на початок вікна, щоб протримати навантаження всі його години."""
    if usable_kwh <= 0 or avg_load_w <= 0:
        return None
    need_kwh = avg_load_w / 1000 * hours
    return round(min(100.0, cutoff_pct + need_kwh / usable_kwh * 100), 1)
