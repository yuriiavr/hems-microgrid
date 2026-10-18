"""Графіки відключень: планові (оголошені заздалегідь) та аварійні."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from hems.config import OutageConfig


@dataclass(frozen=True)
class OutageEvent:
    start: pd.Timestamp
    end: pd.Timestamp
    announced_at: pd.Timestamp | None  # None — аварійне, без попередження

    @property
    def announced(self) -> bool:
        return self.announced_at is not None

    def known_at(self, t: pd.Timestamp) -> bool:
        return self.announced_at is not None and self.announced_at <= t

    def overlaps(self, start: pd.Timestamp, end: pd.Timestamp) -> bool:
        return self.start < end and self.end > start


@dataclass
class OutageSchedule:
    events: list[OutageEvent]

    def mask(self, index: pd.DatetimeIndex, *, known_at: pd.Timestamp | None = None) -> np.ndarray:
        """True на кроках без мережі. known_at — лише події, оголошені до цього моменту."""
        out = np.zeros(len(index), dtype=bool)
        for e in self.visible(index[0], index[-1] + (index[1] - index[0]), known_at):
            out |= (index >= e.start) & (index < e.end)
        return out

    def visible(
        self, start: pd.Timestamp, end: pd.Timestamp, known_at: pd.Timestamp | None = None
    ) -> list[OutageEvent]:
        return [
            e
            for e in self.events
            if e.overlaps(start, end) and (known_at is None or e.known_at(known_at))
        ]


def _free(events: list[OutageEvent], start: pd.Timestamp, end: pd.Timestamp) -> bool:
    return not any(e.overlaps(start, end) for e in events)


def generate_outages(
    start: pd.Timestamp, end: pd.Timestamp, cfg: OutageConfig, seed: int
) -> OutageSchedule:
    """Генерує відключення за типовими шаблонами черг та випадкові аварійні."""
    rng = np.random.default_rng(seed)
    events: list[OutageEvent] = []
    for day in pd.date_range(start.normalize(), end, freq="D"):
        summer = 0.5 * (1 - np.cos(2 * np.pi * (day.dayofyear - 15) / 365))
        p_day = cfg.winter_day_probability + (cfg.summer_day_probability - cfg.winter_day_probability) * summer
        if rng.random() < p_day:
            announced_at = day - pd.Timedelta(hours=24 - cfg.announce_hour)
            for _ in range(rng.choice([1, 2, 3], p=[0.4, 0.4, 0.2])):
                for _attempt in range(10):
                    s = day + pd.Timedelta(hours=int(rng.integers(6, 22)))
                    e = s + pd.Timedelta(hours=int(rng.choice([2, 3, 4])))
                    if _free(events, s - pd.Timedelta(hours=2), e + pd.Timedelta(hours=2)):
                        events.append(OutageEvent(s, e, announced_at))
                        break
        for _ in range(rng.poisson(cfg.emergency_per_week / 7)):
            s = day + pd.Timedelta(minutes=30 * int(rng.integers(0, 48)))
            e = s + pd.Timedelta(minutes=30 * int(rng.integers(2, 9)))
            if _free(events, s, e):
                events.append(OutageEvent(s, e, None))
    events = [e for e in events if e.start >= start and e.start < end]
    return OutageSchedule(sorted(events, key=lambda e: e.start))
