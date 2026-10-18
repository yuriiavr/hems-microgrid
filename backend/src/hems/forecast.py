"""Прогнози генерації та споживання для планувальника.

На етапі MVP: ідеальний прогноз (для Oracle), зашумлений прогноз СЕС
(імітує похибку погодного прогнозу) і профільний прогноз навантаження.
Далі тут з'являться прогнози на основі Open-Meteo та ML-моделі.
"""

from __future__ import annotations

from abc import ABC, abstractmethod

import numpy as np
import pandas as pd


def _slots(index: pd.DatetimeIndex, step_minutes: int) -> np.ndarray:
    return (index.hour.to_numpy() * 60 + index.minute.to_numpy()) // step_minutes


class Forecaster(ABC):
    @abstractmethod
    def forecast(self, at: pd.Timestamp, index: pd.DatetimeIndex) -> np.ndarray:
        """Прогноз на кроки `index`, зроблений у момент `at`."""


class PerfectForecaster(Forecaster):
    def __init__(self, actual: pd.Series):
        self.actual = actual

    def forecast(self, at: pd.Timestamp, index: pd.DatetimeIndex) -> np.ndarray:
        i = self.actual.index.searchsorted(index[0])
        return self.actual.to_numpy()[i : i + len(index)].copy()


class NoisyForecaster(Forecaster):
    """Факт × (1 + похибка). Похибка своя для кожної доби й зростає з горизонтом прогнозу."""

    def __init__(self, actual: pd.Series, sigma_day_ahead: float = 0.3, sigma_intraday: float = 0.1, seed: int = 0):
        self.actual = actual
        days = actual.index.normalize().unique()
        rng = np.random.default_rng(seed)
        self._err_far = pd.Series(rng.normal(0, sigma_day_ahead, len(days)), index=days)
        self._err_near = pd.Series(rng.normal(0, sigma_intraday, len(days)), index=days)

    def forecast(self, at: pd.Timestamp, index: pd.DatetimeIndex) -> np.ndarray:
        i = self.actual.index.searchsorted(index[0])
        values = self.actual.to_numpy()[i : i + len(index)]
        days = index.normalize()
        lead = np.clip((index - at).total_seconds().to_numpy() / 86400, 0, 1)
        err = lead * self._err_far.reindex(days).to_numpy() + (1 - lead) * self._err_near.reindex(days).to_numpy()
        return np.clip(values * (1 + err), 0, None)


class ProfileForecaster(Forecaster):
    """Середній добовий профіль за останні `days` повних діб (для навантаження)."""

    def __init__(self, history: pd.Series, step_minutes: int, days: int = 7):
        self.history = history
        self.step_minutes = step_minutes
        self.days = days
        self._slots = _slots(history.index, step_minutes)
        self._cache: dict[pd.Timestamp, np.ndarray] = {}

    def _profile(self, day: pd.Timestamp) -> np.ndarray:
        if day not in self._cache:
            idx = self.history.index
            mask = (idx < day) & (idx >= day - pd.Timedelta(days=self.days))
            n_slots = 24 * 60 // self.step_minutes
            if mask.any():
                prof = self.history[mask].groupby(self._slots[mask]).mean().reindex(range(n_slots))
                prof = prof.interpolate().bfill().ffill().to_numpy()
            else:
                prof = np.full(n_slots, float(self.history.mean()))
            self._cache[day] = prof
        return self._cache[day]

    def forecast(self, at: pd.Timestamp, index: pd.DatetimeIndex) -> np.ndarray:
        return self._profile(at.normalize())[_slots(index, self.step_minutes)]
