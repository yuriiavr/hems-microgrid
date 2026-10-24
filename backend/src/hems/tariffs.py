"""Тарифи на електроенергію: однозонний, багатозонні та динамічний (погодинний)."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from hems.config import TariffConfig


class Tariff(ABC):
    name: str

    @abstractmethod
    def prices(self, index: pd.DatetimeIndex) -> pd.Series:
        """Ціна, грн/кВт·год, для кожного кроку індексу."""


@dataclass
class FlatTariff(Tariff):
    price: float
    name: str = "Однозонний"

    def prices(self, index: pd.DatetimeIndex) -> pd.Series:
        return pd.Series(self.price, index=index, name="price")


@dataclass
class TimeOfUseTariff(Tariff):
    """Зонний тариф: (початок, кінець, коефіцієнт); кінець не включно, може переходити через північ."""

    base_price: float
    zones: tuple[tuple[int, int, float], ...]
    name: str = "Зонний"

    def coefficients(self, hours: np.ndarray) -> np.ndarray:
        coef = np.full(len(hours), np.nan)
        for start, end, k in self.zones:
            in_zone = (hours >= start) & (hours < end) if start < end else (hours >= start) | (hours < end)
            coef[in_zone] = k
        if np.isnan(coef).any():
            raise ValueError(f"Зони тарифу «{self.name}» покривають не всю добу")
        return coef

    def prices(self, index: pd.DatetimeIndex) -> pd.Series:
        return pd.Series(self.base_price * self.coefficients(index.hour.to_numpy()), index=index, name="price")


@dataclass
class DynamicTariff(Tariff):
    """Погодинні ціни (напр. ринок «на добу наперед»)."""

    series: pd.Series = field(repr=False)
    name: str = "Динамічний"

    def prices(self, index: pd.DatetimeIndex) -> pd.Series:
        s = self.series.sort_index()
        values = s.reindex(s.index.union(index)).ffill().bfill().reindex(index)
        return pd.Series(values.to_numpy(), index=index, name="price")


def two_zone(base_price: float) -> TimeOfUseTariff:
    # Нічна зона 23:00–07:00 за коефіцієнтом 0,5.
    return TimeOfUseTariff(base_price, ((23, 7, 0.5), (7, 23, 1.0)), "Двозонний")


def three_zone(base_price: float) -> TimeOfUseTariff:
    # Ніч 0,4; пік 08–11 і 20–22 — 1,5; напівпік — 1,0.
    zones = ((23, 7, 0.4), (7, 8, 1.0), (8, 11, 1.5), (11, 20, 1.0), (20, 22, 1.5), (22, 23, 1.0))
    return TimeOfUseTariff(base_price, zones, "Тризонний")


def _bump(h: np.ndarray, center: float, width: float) -> np.ndarray:
    return np.exp(-0.5 * ((h - center) / width) ** 2)


def synthetic_dynamic(index: pd.DatetimeIndex, mean_price: float, seed: int) -> DynamicTariff:
    """Синтетичні погодинні ціни з ранковим і вечірнім піком та «сонячним провалом» удень."""
    rng = np.random.default_rng(seed)
    hours = pd.date_range(index[0].floor("h"), index[-1].ceil("h"), freq="h")
    h = hours.hour.to_numpy().astype(float)
    summer = 0.5 * (1 - np.cos(2 * np.pi * (hours.dayofyear.to_numpy() - 15) / 365))
    shape = (
        1.0
        + 0.35 * _bump(h, 8, 1.5)
        + 0.6 * _bump(h, 19.5, 2.0)
        - (0.2 + 0.4 * summer) * _bump(h, 13, 2.5)
        - 0.25 * _bump(h, 3, 2.5)
    )
    days = hours.normalize()
    day_level = pd.Series(rng.lognormal(0, 0.2, len(days.unique())), index=days.unique())
    level = day_level.reindex(days).to_numpy()
    price = shape * level * rng.normal(1.0, 0.05, len(hours))
    price = price / price.mean() * mean_price
    return DynamicTariff(pd.Series(np.maximum(price, 0.1 * mean_price), index=hours))


def make_tariff(cfg: TariffConfig, index: pd.DatetimeIndex, seed: int = 0) -> Tariff:
    match cfg.kind:
        case "flat":
            return FlatTariff(cfg.base_price_uah)
        case "two_zone":
            return two_zone(cfg.base_price_uah)
        case "three_zone":
            return three_zone(cfg.base_price_uah)
        case "dynamic":
            return synthetic_dynamic(index, cfg.base_price_uah, seed)
    raise ValueError(f"Невідомий тариф: {cfg.kind}")


def cheap_hours(tariff: Tariff, threshold: float = 1.05) -> set[int]:
    """Години доби, коли електрика найдешевша.

    Контур керування за ними вирішує, коли вигідно заряджати АКБ від мережі.
    Для однозонного тарифу дешевих годин немає — заряд там не вигідніший уночі.
    """
    import numpy as np

    hours = np.arange(24)
    if isinstance(tariff, TimeOfUseTariff):
        coef = tariff.coefficients(hours)
    elif isinstance(tariff, DynamicTariff):
        by_hour = tariff.series.groupby(tariff.series.index.hour).mean()
        coef = np.array([by_hour.get(h, by_hour.mean()) for h in hours])
    else:
        return set()
    lowest = coef.min()
    if lowest >= coef.max():
        return set()
    return {int(h) for h in hours[coef <= lowest * threshold]}
