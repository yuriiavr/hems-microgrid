"""Прогноз генерації: фізика панелей і погода Open-Meteo.

Мережу тести не чіпають: справжній виклик Open-Meteo підмінюється, бо набір
тестів мусить проходити й без інтернету — саме за цієї умови система і має
працювати на пілоті.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from hems.config import load_config
from hems.twin.solar import clear_sky_ghi, pv_dc_from_ghi, pv_dc_power, synthetic_weather
from hems.weather import _clear_sky_fallback, _resample, _to_frame, forecast


def _sun_bounds(site, day: str) -> tuple[pd.Timestamp, pd.Timestamp]:
    import pvlib

    loc = pvlib.location.Location(site.latitude, site.longitude, tz=site.timezone, altitude=site.altitude_m)
    s = loc.get_sun_rise_set_transit(pd.DatetimeIndex([day]).tz_localize(site.timezone))
    return s["sunrise"].iloc[0], s["sunset"].iloc[0]


def test_solar_day_matches_sunrise_on_naive_index():
    """Час без зони pvlib вважає за UTC — і крива Сонця з'їжджає на зсув зони.

    Двійник подає індекс локалізованим, а живий планувальник працює на
    `datetime.now()`, тобто на наївному часі. Якщо його не локалізувати,
    генерація для Києва почнеться на дві години раніше справжнього сходу.
    """
    cfg = load_config()
    day = "2026-11-07"
    index = pd.date_range(f"{day} 00:00", periods=96, freq="15min")  # навмисно без зони
    lit = index[clear_sky_ghi(index, cfg.site).to_numpy() > 1]
    sunrise, sunset = _sun_bounds(cfg.site, day)

    # Допуск — пів години: крок 15 хвилин, а останні ватти перед заходом нижчі
    # за поріг «світло є». Помилку з зоною це ловить із запасом: вона дає дві години.
    assert abs((lit[0] - sunrise.tz_localize(None)).total_seconds()) <= 1800
    assert abs((lit[-1] - sunset.tz_localize(None)).total_seconds()) <= 1800


def test_naive_and_aware_index_give_the_same_generation():
    """Той самий момент часу — та сама генерація, байдуже з зоною чи без."""
    cfg = load_config()
    cfg.pv.installed = True
    naive = pd.date_range("2026-06-15 00:00", periods=96, freq="15min")
    aware = naive.tz_localize(cfg.site.timezone)
    ghi_n = clear_sky_ghi(naive, cfg.site).to_numpy()
    ghi_a = clear_sky_ghi(aware, cfg.site).to_numpy()
    assert np.allclose(ghi_n, ghi_a)

    temp = np.full(96, 25.0)
    kw_n = pv_dc_from_ghi(naive, ghi_n, temp, cfg.site, cfg.pv, 0.98).to_numpy()
    kw_a = pv_dc_from_ghi(aware, ghi_a, temp, cfg.site, cfg.pv, 0.98).to_numpy()
    assert np.allclose(kw_n, kw_a)


def test_generation_is_bounded_by_mppt_and_zero_without_light():
    cfg = load_config()
    cfg.pv.peak_power_kw, cfg.pv.mppt_max_kw = 20.0, 5.0
    index = pd.date_range("2026-06-15 00:00", periods=96, freq="15min")
    bright = pv_dc_from_ghi(index, np.full(96, 1000.0), np.full(96, 25.0), cfg.site, cfg.pv, 0.98)
    dark = pv_dc_from_ghi(index, np.zeros(96), np.full(96, 25.0), cfg.site, cfg.pv, 0.98)
    assert bright.max() <= cfg.pv.mppt_max_kw + 1e-9
    assert dark.sum() == 0


def test_synthetic_path_still_goes_through_the_same_model():
    """Двійник і пілот мають рахувати генерацію однією моделлю, не двома."""
    cfg = load_config()
    index = pd.date_range("2026-06-15", periods=96, freq="15min", tz=cfg.site.timezone)
    weather = synthetic_weather(index, seed=3)
    expected = pv_dc_from_ghi(
        index,
        clear_sky_ghi(index, cfg.site).to_numpy() * weather["clear_sky_index"].to_numpy(),
        weather["temp_air"].to_numpy(), cfg.site, cfg.pv, cfg.inverter.mppt_efficiency,
    )
    got = pv_dc_power(index, weather, cfg.site, cfg.pv, cfg.inverter.mppt_efficiency)
    assert np.allclose(got.to_numpy(), expected.to_numpy())


def test_open_meteo_radiation_is_shifted_to_interval_start():
    """Open-Meteo віддає опромінення за попередню годину.

    Значення з позначкою 08:00 описує 07:00–08:00. Без зсуву вся генерація
    поїхала б на годину вперед — помилки не видно в сумі за добу, але план на
    вечір від неї бреше.
    """
    payload = {"hourly": {
        "time": ["2026-11-07T06:00", "2026-11-07T07:00", "2026-11-07T08:00", "2026-11-07T09:00"],
        "shortwave_radiation": [0.0, 0.0, 22.0, 73.0],
        "temperature_2m": [5.0, 5.1, 5.2, 5.3],
    }}
    frame = _to_frame(payload)
    assert frame.loc["2026-11-07 07:00", "ghi"] == 22.0
    assert frame.loc["2026-11-07 06:00", "ghi"] == 0.0
    # Температура — моментальна, її зсувати не можна.
    assert frame.loc["2026-11-07 07:00", "temp_air"] == 5.1


def test_fallback_is_pessimistic():
    """Без прогнозу система не має права сподіватися на сонце.

    Завищений прогноз генерації означає недозаряджену з мережі батарею, а це
    вже готовність до відключення, а не гроші.
    """
    cfg = load_config()
    index = pd.date_range("2026-06-15 00:00", periods=96, freq="15min")
    guess = _clear_sky_fallback(index, cfg.site)
    clear = clear_sky_ghi(index, cfg.site)
    assert guess.ghi_w_m2.sum() < 0.4 * clear.sum()
    assert not guess.measured


def test_forecast_falls_back_when_open_meteo_is_unreachable(monkeypatch):
    import hems.weather as weather

    monkeypatch.setattr(weather, "_fetch", lambda *a, **k: (_ for _ in ()).throw(ValueError("немає мережі")))
    monkeypatch.setattr(weather, "_read_disk", lambda: None)
    monkeypatch.setattr(weather, "_cache", {})
    cfg = load_config()
    index = pd.date_range("2026-06-15 00:00", periods=96, freq="15min")
    w = forecast(index, cfg.site)
    assert not w.measured and "без прогнозу" in w.source
    assert len(w.ghi_w_m2) == len(index)


def test_forecast_rejects_a_series_that_ends_before_the_sun_does(monkeypatch):
    """Обрізаний прогноз гірший за відсутній: хвіст добився б останнім значенням."""
    import hems.weather as weather

    cfg = load_config()
    index = pd.date_range("2026-06-15 00:00", periods=96, freq="15min")
    short = {"hourly": {
        "time": [t.isoformat() for t in pd.date_range("2026-06-15 00:00", periods=8, freq="h")],
        "shortwave_radiation": [0, 0, 0, 50, 300, 600, 700, 750],
        "temperature_2m": [15] * 8,
    }}
    monkeypatch.setattr(weather, "_fetch", lambda *a, **k: short)
    monkeypatch.setattr(weather, "_cache", {})
    monkeypatch.setattr(weather, "_write_disk", lambda payload: None)
    w = forecast(index, cfg.site)
    assert "без прогнозу" in w.source


def test_resample_keeps_sunrise_sharp():
    """Інтерполюється індекс ясності неба, а не GHI: момент сходу задає астрономія."""
    cfg = load_config()
    hourly = pd.date_range("2026-11-07 00:00", periods=24, freq="h")
    clear_h = clear_sky_ghi(hourly, cfg.site).to_numpy()
    frame = pd.DataFrame({"ghi": clear_h * 0.5, "temp_air": np.full(24, 5.0)}, index=hourly)

    index = pd.date_range("2026-11-07 00:00", periods=96, freq="15min")
    ghi, temp = _resample(frame, index, cfg.site)
    clear_15 = clear_sky_ghi(index, cfg.site).to_numpy()
    # Половина ясного неба лишається половиною на будь-якому кроці.
    lit = clear_15 > 20
    assert np.allclose(ghi.to_numpy()[lit] / clear_15[lit], 0.5, atol=0.05)
    # Там, де Сонця ще немає, його немає й після інтерполяції.
    assert ghi.to_numpy()[~lit].max() < 20
    assert temp.notna().all()
