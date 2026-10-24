"""Синтетичний профіль споживання домогосподарства."""

from __future__ import annotations

import numpy as np
import pandas as pd

# Відносне погодинне споживання: нічний мінімум, ранковий і вечірній піки.
_HOURLY_PROFILE = np.array(
    [0.35, 0.30, 0.28, 0.28, 0.28, 0.32, 0.55, 0.90, 0.85, 0.60, 0.55, 0.55,
     0.60, 0.55, 0.50, 0.50, 0.60, 0.85, 1.10, 1.25, 1.20, 1.00, 0.75, 0.50]
)  # fmt: skip
BASE_LOAD_KW = 0.08  # холодильник, роутер, режим очікування


def _add_events(
    p: np.ndarray,
    index: pd.DatetimeIndex,
    rng: np.random.Generator,
    dt_h: float,
    per_day: float,
    power_kw: float,
    duration_h: float,
    hours: tuple[float, float],
) -> None:
    """Додає випадкові ввімкнення приладу (чайник, плита, пральна машина)."""
    days = index.normalize().unique()
    steps = max(1, round(duration_h / dt_h))
    for day in days:
        for _ in range(rng.poisson(per_day)):
            # Цілі секунди: з дробового часу виходить мітка дрібнішої роздільності,
            # ніж індекс, і pandas 3 відмовляється її шукати.
            start = day + pd.Timedelta(seconds=round(rng.uniform(*hours) * 3600))
            i0 = index.searchsorted(start)
            # Короткі події (чайник) розмазуються на крок як середня потужність.
            p[i0 : i0 + steps] += power_kw * min(duration_h / dt_h, 1.0)


def synthetic_load(index: pd.DatetimeIndex, daily_energy_kwh: float, seed: int) -> pd.Series:
    """Споживання AC-навантаження, кВт (середнє за крок)."""
    rng = np.random.default_rng(seed)
    dt_h = (index[1] - index[0]).total_seconds() / 3600
    hour = index.hour.to_numpy() + index.minute.to_numpy() / 60
    base = np.interp(hour, np.arange(25), np.r_[_HOURLY_PROFILE, _HOURLY_PROFILE[0]])

    season = 1 + 0.25 * np.cos(2 * np.pi * (index.dayofyear.to_numpy() - 15) / 365)
    weekend = (index.dayofweek.to_numpy() >= 5) & (hour >= 10) & (hour < 17)
    days = index.normalize()
    day_scale = pd.Series(rng.lognormal(0, 0.15, len(days.unique())), index=days.unique()).reindex(days).to_numpy()

    p = base * season * np.where(weekend, 1.3, 1.0) * day_scale * rng.normal(1.0, 0.1, len(index))
    _add_events(p, index, rng, dt_h, per_day=3.0, power_kw=2.0, duration_h=0.08, hours=(6, 23))  # чайник
    _add_events(p, index, rng, dt_h, per_day=0.7, power_kw=1.8, duration_h=0.6, hours=(17, 20))  # плита
    _add_events(p, index, rng, dt_h, per_day=0.35, power_kw=0.8, duration_h=1.5, hours=(9, 20))  # пральна машина

    p = np.maximum(p, 0)
    n_days = len(index) * dt_h / 24
    p = p * (daily_energy_kwh * n_days - BASE_LOAD_KW * len(index) * dt_h) / (p.sum() * dt_h)
    return pd.Series(BASE_LOAD_KW + p, index=index, name="load_kw")
