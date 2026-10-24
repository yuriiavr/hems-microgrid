"""Сценарій експерименту: часові ряди СЕС, навантаження, цін і відключень."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from hems.config import Config
from hems.tariffs import Tariff, make_tariff
from hems.twin.load import synthetic_load
from hems.twin.outages import OutageSchedule, generate_outages
from hems.twin.solar import pv_dc_power, synthetic_weather


@dataclass
class Scenario:
    index: pd.DatetimeIndex  # повний індекс: історія + період оцінювання + запас під горизонт
    sim_start: int  # позиція першого кроку оцінювання
    sim_steps: int
    pv_dc_kw: pd.Series
    load_ac_kw: pd.Series  # «природне» споживання (без обмежень під час відключень)
    weather: pd.DataFrame
    tariff: Tariff
    prices: pd.Series
    outages: OutageSchedule
    grid_ok: np.ndarray
    critical_load_kw: float

    @property
    def sim_index(self) -> pd.DatetimeIndex:
        return self.index[self.sim_start : self.sim_start + self.sim_steps]

    @property
    def days(self) -> float:
        return self.sim_steps * (self.index[1] - self.index[0]).total_seconds() / 86400


def build_synthetic_scenario(
    cfg: Config,
    start: str | pd.Timestamp,
    days: int,
    seed: int = 42,
    history_days: int = 7,
    pad_days: int = 2,
) -> Scenario:
    tz = cfg.site.timezone
    t_start = pd.Timestamp(start).tz_localize(tz) if pd.Timestamp(start).tz is None else pd.Timestamp(start)
    t_end = t_start + pd.Timedelta(days=days)
    index = pd.date_range(
        t_start - pd.Timedelta(days=history_days),
        t_end + pd.Timedelta(days=pad_days),
        freq=f"{cfg.control.step_minutes}min",
        inclusive="left",
    )
    weather = synthetic_weather(index, seed)
    # Без панелей сценарій має бути чесно нульовим по PV, інакше KPI опише
    # не пілот, а уявний об'єкт із сонячною станцією.
    pv = (pv_dc_power(index, weather, cfg.site, cfg.pv, cfg.inverter.mppt_efficiency)
          if cfg.pv.installed else pd.Series(0.0, index=index))
    load = synthetic_load(index, cfg.household.daily_energy_kwh, seed + 1)
    tariff = make_tariff(cfg.tariff, index, seed + 2)
    outages = generate_outages(t_start, index[-1], cfg.outages, seed + 3)
    sim_start = int(index.searchsorted(t_start))
    return Scenario(
        index=index,
        sim_start=sim_start,
        sim_steps=int(index.searchsorted(t_end)) - sim_start,
        pv_dc_kw=pv,
        load_ac_kw=load,
        weather=weather,
        tariff=tariff,
        prices=tariff.prices(index),
        outages=outages,
        grid_ok=~outages.mask(index),
        critical_load_kw=cfg.household.critical_load_kw,
    )
