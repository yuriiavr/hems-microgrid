"""Прогнози генерації та споживання для планувальника.

Ідеальний прогноз (для Oracle), зашумлений прогноз СЕС (імітує похибку
погодного прогнозу — для експериментів у двійнику), профільний прогноз
навантаження і прогноз генерації за реальною погодою Open-Meteo (для пілоту).
"""

from __future__ import annotations

from abc import ABC, abstractmethod

import numpy as np
import pandas as pd

from hems.analysis.pv_fit import PvCorrection
from hems.config import PVConfig, SiteConfig
from hems.twin.solar import pv_dc_from_ghi
from hems.weather import forecast as weather_forecast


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


class WeatherPVForecaster(Forecaster):
    """Прогноз генерації СЕС за погодою Open-Meteo і моделлю панелей.

    Та сама модель, що й у двійнику: відрізняється лише джерело опромінення —
    замість синтетичної погоди справжній прогноз. Коли панелі не підключені,
    повертає нулі, а не уявну генерацію: план мусить описувати той об'єкт,
    який є, а не той, який хотілося б.
    """

    def __init__(self, site: SiteConfig, pv: PVConfig, mppt_efficiency: float,
                 correction: PvCorrection | None = None):
        self.site, self.pv, self.mppt_efficiency = site, pv, mppt_efficiency
        # Поправка «модель → цей дах», виміряна на фактичній генерації. None —
        # працюємо самою моделлю: краще без поправки, ніж із вигаданою.
        self.correction = correction
        self.last_source = ""
        self.corrected = False

    def forecast(self, at: pd.Timestamp, index: pd.DatetimeIndex) -> np.ndarray:
        self.corrected = False
        if not self.pv.installed or self.pv.peak_power_kw <= 0:
            self.last_source = "панелі не підключені"
            return np.zeros(len(index))
        weather = weather_forecast(index, self.site)
        self.last_source = weather.source
        modelled = pv_dc_from_ghi(
            index,
            weather.ghi_w_m2.to_numpy(),
            weather.temp_air_c.to_numpy(),
            self.site,
            self.pv,
            self.mppt_efficiency,
        ).to_numpy()
        if self.correction is not None and self.correction.ready:
            self.corrected = True
            return self.correction.apply(index, modelled, self.site)
        return modelled
