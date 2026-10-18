"""Погода та генерація СЕС (pvlib)."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pvlib

from hems.config import PVConfig, SiteConfig


def _location(site: SiteConfig) -> pvlib.location.Location:
    return pvlib.location.Location(site.latitude, site.longitude, tz=site.timezone, altitude=site.altitude_m)


def _summer_factor(doy: np.ndarray) -> np.ndarray:
    """0 — середина січня, 1 — середина липня."""
    return 0.5 * (1 - np.cos(2 * np.pi * (doy - 15) / 365))


def synthetic_weather(index: pd.DatetimeIndex, seed: int) -> pd.DataFrame:
    """Синтетична погода: індекс ясності неба та температура повітря.

    Кожна доба отримує режим (ясно / мінлива хмарність / похмуро) з сезонними
    ймовірностями та персистентністю; всередині доби — AR(1)-флуктуації.
    """
    rng = np.random.default_rng(seed)
    days = index.normalize().unique()
    summer = _summer_factor(days.dayofyear.to_numpy())
    p_clear = 0.15 + 0.35 * summer
    p_overcast = 0.55 - 0.35 * summer

    regime = np.empty(len(days), dtype=int)
    for d in range(len(days)):
        if d > 0 and rng.random() < 0.4:
            regime[d] = regime[d - 1]
            continue
        u = rng.random()
        regime[d] = 0 if u < p_clear[d] else (2 if u > 1 - p_overcast[d] else 1)

    kt_low = np.array([0.85, 0.45, 0.12])
    kt_high = np.array([1.0, 0.8, 0.35])
    volatility = np.array([0.03, 0.15, 0.05])
    kt_day = rng.uniform(kt_low[regime], kt_high[regime])

    day_pos = days.get_indexer(index.normalize())
    phi = 0.8
    noise = np.empty(len(index))
    noise[0] = rng.normal()
    eps = rng.normal(size=len(index)) * np.sqrt(1 - phi**2)
    for t in range(1, len(index)):
        noise[t] = phi * noise[t - 1] + eps[t]
    clear_sky_index = np.clip(kt_day[day_pos] + volatility[regime[day_pos]] * noise, 0.05, 1.05)

    doy = index.dayofyear.to_numpy()
    hour = index.hour.to_numpy() + index.minute.to_numpy() / 60
    anomaly = rng.normal(0, 3, len(days))[day_pos]
    temp_air = 8.5 - 12.5 * np.cos(2 * np.pi * (doy - 20) / 365) + 4 * np.cos(2 * np.pi * (hour - 15) / 24) + anomaly

    return pd.DataFrame(
        {"clear_sky_index": clear_sky_index, "temp_air": temp_air, "regime": regime[day_pos]},
        index=index,
    )


def pv_dc_power(
    index: pd.DatetimeIndex,
    weather: pd.DataFrame,
    site: SiteConfig,
    pv: PVConfig,
    mppt_efficiency: float,
) -> pd.Series:
    """Потужність СЕС на DC-шині інвертора, кВт (середня за крок)."""
    loc = _location(site)
    times = index + (index[1] - index[0]) / 2  # положення Сонця в середині кроку
    solpos = loc.get_solarposition(times)
    clearsky = loc.get_clearsky(times, model="simplified_solis", solar_position=solpos)

    ghi = clearsky["ghi"] * weather["clear_sky_index"].to_numpy()
    split = pvlib.irradiance.erbs(ghi, solpos["zenith"], times)
    poa = pvlib.irradiance.get_total_irradiance(
        pv.tilt_deg,
        pv.azimuth_deg,
        solpos["apparent_zenith"],
        solpos["azimuth"],
        split["dni"],
        ghi,
        split["dhi"],
        model="isotropic",
    )
    poa_global = poa["poa_global"].fillna(0).clip(lower=0)
    temp_cell = pvlib.temperature.faiman(poa_global, weather["temp_air"].to_numpy(), 1.0)
    pdc_w = pvlib.pvsystem.pvwatts_dc(poa_global, temp_cell, pv.peak_power_kw * 1000, pv.temp_coeff_per_c)
    kw = np.asarray(pdc_w, dtype=float) / 1000 * (1 - pv.system_losses) * mppt_efficiency
    return pd.Series(np.clip(np.nan_to_num(kw), 0, pv.mppt_max_kw), index=index, name="pv_dc_kw")
