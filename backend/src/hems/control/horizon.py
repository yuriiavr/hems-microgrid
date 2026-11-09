"""Збирання вхідних даних планувальника на горизонт.

Двійник і пілот беруть відключення з різних місць: двійник — зі згенерованого
розкладу, пілот — з графіка постачальника. Але два правила для них однакові, і
саме через них легко розійтися, якщо писати їх двічі:

1. Аварійне відключення, яке вже триває, невідомої тривалості. Планувати на
   мережу, доки воно не скінчилося, не можна, тож йому приписується типова
   тривалість із конфігурації.
2. Під час відключення домогосподарство само обмежується критичним
   навантаженням. Якщо планувальник цього не враховує, він резервує заряд під
   повне споживання й даремно тримає батарею зарядженою.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime

import numpy as np
import pandas as pd


def windows_to_mask(index: pd.DatetimeIndex, windows: Iterable[tuple[datetime, datetime]]) -> np.ndarray:
    """True на кроках, що потрапляють у вікно відключення."""
    off = np.zeros(len(index), dtype=bool)
    naive = index.tz_localize(None) if index.tz is not None else index
    for start, end in windows:
        off |= (naive >= pd.Timestamp(start)) & (naive < pd.Timestamp(end))
    return off


def apply_ongoing_outage(off: np.ndarray, grid_ok_now: bool, assumed_steps: int) -> np.ndarray:
    """Відключення вже триває, але його немає в розкладі — припускаємо типову тривалість."""
    if grid_ok_now or off[0]:
        return off
    out = off.copy()
    out[:assumed_steps] = True
    return out


def plan_load_kw(load_kw: np.ndarray, grid_ok: np.ndarray, critical_kw: float) -> np.ndarray:
    """На кроках без мережі планувальник розраховує лише на критичне навантаження."""
    return np.where(grid_ok, load_kw, critical_kw)
