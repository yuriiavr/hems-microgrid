"""Погодний прогноз Open-Meteo для моделі СЕС.

Потрібні рівно дві величини: опромінення горизонтальної поверхні (GHI) і
температура повітря. Решту — положення Сонця, розклад на пряму й розсіяну,
перерахунок на площину панелей — рахує `hems.twin.solar` за тією самою
моделлю, що й у двійнику.

Open-Meteo безплатний і не вимагає ключа, тож власнику не треба нічого
реєструвати: у налаштуваннях він вказує панелі, а не доступи до погоди.
"""

from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd
import requests

from hems.config import SiteConfig
from hems.twin.solar import clear_sky_ghi

log = logging.getLogger(__name__)

ENDPOINT = "https://api.open-meteo.com/v1/forecast"
CACHE_PATH = Path(__file__).resolve().parents[2] / "data" / "weather.json"
REFRESH_S = 1800  # прогноз Open-Meteo оновлюється раз на годину
TIMEOUT_S = 10
STALE_HOURS = 12  # старший за це прогноз ще кращий за нічого, але його позначаємо


@dataclass(frozen=True)
class Weather:
    """Погода на горизонт: GHI (Вт/м²), температура (°C) і звідки це взято."""

    ghi_w_m2: pd.Series
    temp_air_c: pd.Series
    source: str
    fetched_at: datetime | None = None

    @property
    def measured(self) -> bool:
        """Чи це справжній прогноз, а не оцінка за безхмарним небом."""
        return self.fetched_at is not None


def _fetch(site: SiteConfig, days: int) -> dict:
    r = requests.get(
        ENDPOINT,
        params={
            "latitude": round(site.latitude, 4),
            "longitude": round(site.longitude, 4),
            "hourly": "shortwave_radiation,temperature_2m",
            "timezone": site.timezone,
            "forecast_days": days,
            "past_days": 1,
        },
        timeout=TIMEOUT_S,
    )
    r.raise_for_status()
    data = r.json()
    if "hourly" not in data:
        raise ValueError(f"Open-Meteo відповів без погодинних даних: {str(data)[:200]}")
    return data


def _to_frame(data: dict) -> pd.DataFrame:
    """Погодинний прогноз у кадр із часом на початку кожної години.

    Open-Meteo віддає опромінення як середнє за *попередню* годину, тож
    значення з позначкою 12:00 описує 11:00–12:00. Нам потрібен інтервал, що
    починається в позначений момент, тому ряд зсувається на годину назад.
    Без цього зсуву вся генерація поїхала б на годину — помилка, якої не видно
    в сумі за добу й добре видно в плані на вечір.
    """
    h = data["hourly"]
    index = pd.to_datetime(h["time"])
    ghi = pd.Series(h["shortwave_radiation"], index=index, dtype="float64").shift(-1)
    temp = pd.Series(h["temperature_2m"], index=index, dtype="float64")
    return pd.DataFrame({"ghi": ghi, "temp_air": temp}).dropna()


def _clear_sky_fallback(index: pd.DatetimeIndex, site: SiteConfig) -> Weather:
    """Оцінка без прогнозу: безхмарне небо × сезонний песимістичний коефіцієнт.

    Свідомо занижена. Без інтернету планувальник не має права сподіватися на
    сонце: завищений прогноз генерації означає недозаряджену з мережі батарею,
    а це вже готовність до відключення, а не гроші.
    """
    doy = index.dayofyear.to_numpy()
    summer = 0.5 * (1 - np.cos(2 * np.pi * (doy - 15) / 365))
    kt = 0.20 + 0.15 * summer
    ghi = clear_sky_ghi(index, site).to_numpy() * kt
    temp = 8.5 - 12.5 * np.cos(2 * np.pi * (doy - 20) / 365)
    return Weather(
        ghi_w_m2=pd.Series(ghi, index=index),
        temp_air_c=pd.Series(temp, index=index),
        source="оцінка без прогнозу (песимістична)",
    )


def _resample(frame: pd.DataFrame, index: pd.DatetimeIndex, site: SiteConfig) -> tuple[pd.Series, pd.Series]:
    """Погодинний прогноз на кроки `index`.

    Інтерполюється не саме опромінення, а індекс ясності неба GHI/GHI_ясне.
    Він змінюється плавно, тоді як GHI має різкі краї на сході й заході: пряма
    інтерполяція GHI розмазала б схід Сонця на годину, а так його момент
    задає астрономія, і крок може бути будь-який.
    """
    clear_h = clear_sky_ghi(pd.DatetimeIndex(frame.index), site).to_numpy()
    kt = np.where(clear_h > 5, frame["ghi"].to_numpy() / np.maximum(clear_h, 1e-6), np.nan)
    kt_series = pd.Series(kt, index=frame.index).interpolate(limit_direction="both")

    kt_at = kt_series.reindex(kt_series.index.union(index)).interpolate(
        method="time", limit_direction="both").reindex(index)
    temp_at = frame["temp_air"].reindex(frame.index.union(index)).interpolate(
        method="time", limit_direction="both").reindex(index)
    ghi_at = clear_sky_ghi(index, site).to_numpy() * np.clip(kt_at.to_numpy(), 0, 1.1)
    return pd.Series(np.nan_to_num(ghi_at), index=index), temp_at.ffill().bfill()


_cache: dict[str, object] = {}


def _read_disk() -> dict | None:
    """Останній успішний прогноз із диска — щоб перезапуск без інтернету не осліпнув."""
    try:
        return json.loads(CACHE_PATH.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _write_disk(payload: dict) -> None:
    try:
        CACHE_PATH.parent.mkdir(parents=True, exist_ok=True)
        CACHE_PATH.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    except OSError as e:
        log.warning("прогноз погоди не записався в кеш: %s", e)


def forecast(index: pd.DatetimeIndex, site: SiteConfig, days: int = 3) -> Weather:
    """Погода на кроки `index`. Ніколи не падає: без мережі дає оцінку."""
    if len(index) == 0:
        empty = pd.Series(dtype="float64", index=index)
        return Weather(empty, empty, "порожній горизонт")

    raw, fetched_at, source = None, None, ""
    hit = _cache.get("payload")
    if hit and time.monotonic() - float(_cache.get("at", 0)) < REFRESH_S:
        raw, fetched_at, source = hit, _cache.get("fetched_at"), "Open-Meteo"
    else:
        try:
            raw = _fetch(site, days)
            fetched_at, source = datetime.now(), "Open-Meteo"
            _cache.update(payload=raw, at=time.monotonic(), fetched_at=fetched_at)
            _write_disk({"fetched_at": fetched_at.isoformat(timespec="seconds"), "data": raw})
        except (requests.RequestException, ValueError, KeyError) as e:
            log.warning("прогноз погоди недоступний: %s: %s", type(e).__name__, e)
            disk = _read_disk()
            if disk:
                raw = disk.get("data")
                with_ts = disk.get("fetched_at")
                fetched_at = datetime.fromisoformat(with_ts) if with_ts else None
                age_h = (datetime.now() - fetched_at).total_seconds() / 3600 if fetched_at else 999
                source = ("Open-Meteo з кеша" if age_h <= STALE_HOURS
                          else f"Open-Meteo, прогноз застарів на {age_h:.0f} год")

    if not raw:
        return _clear_sky_fallback(index, site)

    frame = _to_frame(raw)
    # Прогноз має покривати світлу частину горизонту. Якщо ряд обривається
    # раніше, хвіст добився б останнім відомим значенням — а це непомітна
    # неправда про генерацію. Нічний хвіст поза прогнозом нікому не шкодить:
    # там і так нуль, тому вимагаємо покриття лише до останнього кроку,
    # коли Сонце ще над горизонтом.
    if frame.empty:
        return _clear_sky_fallback(index, site)
    daylight = index[clear_sky_ghi(index, site).to_numpy() > 0]
    needed = daylight[-1] if len(daylight) else index[0]
    if frame.index[-1] < needed - pd.Timedelta(hours=1):
        return _clear_sky_fallback(index, site)

    ghi, temp = _resample(frame, index, site)
    return Weather(ghi_w_m2=ghi, temp_air_c=temp, source=source, fetched_at=fetched_at)
