"""Підгонка моделі СЕС під конкретний дах.

Панелей на пілоті немає, тож перевіряти механізм треба на даху з *відомою*
правдою: синтезуємо генерацію з наперед заданою тінню, брудом або поворотною
системою і дивимось, чи підгонка це відтворює. Так само перевіряється й те,
чого вона робити не має — вчитися на пробах, де збір обмежив сам інвертор.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from hems.analysis.pv_fit import (
    CURTAIL_SOC_PCT,
    MIN_SAMPLES_UP,
    PvCorrection,
    fit,
)
from hems.config import load_config
from hems.twin.solar import clear_sky_ghi, pv_dc_from_ghi, sun_position

DAYS = 30


@pytest.fixture
def cfg():
    c = load_config()
    c.pv.installed = True
    c.pv.peak_power_kw = 6.0
    c.pv.mppt_max_kw = 6.0
    return c


def _history(cfg, truth, days: int = DAYS, seed: int = 5, soc: float = 60.0,
             clear_share: float = 0.45, noise: float = 0.04):
    """Синтетична історія даху, який веде себе за правилом `truth(азимут, висота)`."""
    rng = np.random.default_rng(seed)
    index = pd.date_range("2026-03-01 00:00", periods=96 * days, freq="15min")
    unique_days = index.normalize().unique()
    # Частина діб ясна, частина хмарна: підгонка мусить працювати в такій мішанці.
    kt_day = pd.Series(
        rng.choice([0.92, 0.85, 0.5, 0.25], size=len(unique_days),
                   p=[clear_share / 2, clear_share / 2, (1 - clear_share) / 2, (1 - clear_share) / 2]),
        index=unique_days,
    )
    ghi = clear_sky_ghi(index, cfg.site).to_numpy() * kt_day.reindex(index.normalize()).to_numpy()
    temp = np.full(len(index), 12.0)
    sun = sun_position(index, cfg.site)
    az, el = sun["azimuth"].to_numpy(), sun["elevation"].to_numpy()
    modelled = pv_dc_from_ghi(index, ghi, temp, cfg.site, cfg.pv, cfg.inverter.mppt_efficiency).to_numpy()
    actual = np.clip(modelled * truth(az, el) * (1 + rng.normal(0, noise, len(index))), 0, None)

    pv_rows = [{"ts": t.isoformat(), "pv_w": v * 1000, "soc": soc, "battery_w": 0.0, "load_w": 300.0}
               for t, v in zip(index, actual)]
    weather_rows = [{"ts": t.isoformat(), "ghi": g, "temp_air": 12.0, "source": "тест"}
                    for t, g in zip(index, ghi)]
    return index, az, el, pv_rows, weather_rows


def _run(cfg, truth, **kw) -> tuple[PvCorrection, np.ndarray, np.ndarray, np.ndarray]:
    index, az, el, pv_rows, weather_rows = _history(cfg, truth, **kw)
    c = fit(pv_rows, weather_rows, cfg.site, cfg.pv, cfg.inverter.mppt_efficiency)
    return c, az, el, truth(az, el)


def test_clean_roof_needs_no_correction(cfg):
    c, az, el, _ = _run(cfg, lambda a, e: np.ones_like(a))
    assert c.ready
    assert c.global_factor == pytest.approx(1.0, abs=0.03)
    assert c.energy_bias_pct == pytest.approx(0.0, abs=3.0)
    assert not c.shade_cells()


def test_soiling_is_measured_not_guessed(cfg):
    """Рівномірна втрата 15 % мусить проявитись як коефіцієнт 0.85."""
    c, *_ = _run(cfg, lambda a, e: np.full_like(a, 0.85))
    assert c.global_factor == pytest.approx(0.85, abs=0.03)
    assert c.energy_bias_pct == pytest.approx(-15.0, abs=3.0)
    assert "завищує" in c.verdict()


def test_shade_from_a_building_is_located_on_the_sky(cfg):
    """Тінь — функція геометрії неба, і підгонка мусить знайти саме її ділянку."""
    shaded = lambda a, e: np.where((a >= 230) & (a <= 260) & (e < 20), 0.15, 1.0)  # noqa: E731
    c, az, el, _ = _run(cfg, shaded)
    cells = c.shade_cells()
    assert cells, "затінення не знайдено"
    assert min(x.azimuth_deg for x in cells) >= 225
    assert max(x.azimuth_deg for x in cells) <= 265
    assert max(x.elevation_deg for x in cells) <= 25
    assert "затінення" in c.verdict()
    # Поза тінню поправка не з'являється: решта неба лишається чистою.
    assert c.factor_at(180.0, 35.0) == pytest.approx(1.0, abs=0.08)
    assert c.factor_at(240.0, 10.0) < 0.5


def test_tracker_is_recognised_but_never_overstated(cfg):
    """Поворотна система дає більше за нерухому — і підняття прогнозу обережне.

    Підняти прогноз генерації означає менше дозаряджати з мережі, тобто
    зустріти відключення з пустішою батареєю. Тому поправка вгору свідомо
    стримана: краще недооцінити сонце, ніж переоцінити.
    """
    tracker = lambda a, e: 1.0 + 0.45 * np.exp(-((e / 22.0) ** 2))  # noqa: E731
    c, az, el, k_true = _run(cfg, tracker)
    assert c.global_factor > 1.03, "виграш поворотної системи не помічено"
    lit = el > 2
    k_fit = np.array([c.factor_at(a, e) for a, e in zip(az[lit], el[lit])])
    assert (k_fit <= k_true[lit] + 0.1).all(), "поправка завищила генерацію понад правду"


def test_curtailed_samples_are_thrown_away(cfg):
    """За повної батареї інвертор сам зменшує збір — це не властивість даху.

    Без цього фільтра підгонка вчилася б на кожному сонячному дні з повною
    АКБ і вирішила б, що модель завищує генерацію вдвічі.
    """
    index, az, el, pv_rows, weather_rows = _history(cfg, lambda a, e: np.ones_like(a))
    # Половина діб: батарея повна, і збір обрізано до чверті можливого.
    for row, t in zip(pv_rows, index):
        if t.day % 2 == 0:
            row["soc"] = 100.0
            row["pv_w"] *= 0.25
    c = fit(pv_rows, weather_rows, cfg.site, cfg.pv, cfg.inverter.mppt_efficiency)
    assert c.samples_curtailed > 0, "обмежені проби мусили бути знайдені"
    assert c.global_factor == pytest.approx(1.0, abs=0.05)


def test_soc_threshold_is_the_one_documented(cfg):
    """Фільтр обмеження спирається саме на заявлений поріг, а не на випадкове число."""
    index, *_rest, pv_rows, weather_rows = _history(cfg, lambda a, e: np.ones_like(a))
    for row in pv_rows:
        row["soc"] = CURTAIL_SOC_PCT - 1
    kept = fit(pv_rows, weather_rows, cfg.site, cfg.pv, cfg.inverter.mppt_efficiency)
    for row in pv_rows:
        row["soc"] = CURTAIL_SOC_PCT
    dropped = fit(pv_rows, weather_rows, cfg.site, cfg.pv, cfg.inverter.mppt_efficiency)
    assert kept.samples_total > 0 and kept.samples_curtailed == 0
    assert dropped.samples_total == 0 and dropped.samples_curtailed > 0


def test_nothing_is_fitted_while_there_are_no_panels(cfg):
    """Телеметрія без панелей віддає нуль — і це не привід «навчити» нуль.

    Інакше за тиждень роботи система вирішила б, що дах не дає нічого, і
    помножила б на цей нуль навіть довідкову криву потенціалу, якою власник
    і вирішує, чи варто панелі ставити.
    """
    index, _az, _el, pv_rows, weather_rows = _history(cfg, lambda a, e: np.ones_like(a))
    for row in pv_rows:
        row["pv_w"] = 0.0
    cfg.pv.installed = False
    c = fit(pv_rows, weather_rows, cfg.site, cfg.pv, cfg.inverter.mppt_efficiency)
    assert not c.ready and c.global_factor == 1.0
    assert np.allclose(c.apply(index, np.full(len(index), 3.0), cfg.site), 3.0)


def test_no_data_means_no_correction(cfg):
    empty = fit([], [], cfg.site, cfg.pv, cfg.inverter.mppt_efficiency)
    assert not empty.ready
    assert empty.global_factor == 1.0
    assert "мало" in empty.verdict()
    index = pd.date_range("2026-03-01", periods=96, freq="15min")
    assert np.allclose(empty.apply(index, np.full(96, 2.0), cfg.site), 2.0)


def test_upward_correction_needs_more_evidence_than_downward():
    """Несиметрична довіра: вгору — лише з більшою кількістю підтверджень."""
    few = MIN_SAMPLES_UP - 1
    up = PvCorrection(global_factor=1.4, global_samples=few, basis="тест")
    down = PvCorrection(global_factor=0.6, global_samples=few, basis="тест")
    assert up.factor_at(180, 30) == 1.0, "підняття прогнозу не має спрацьовувати на кількох пробах"
    assert down.factor_at(180, 30) == pytest.approx(0.6)


def test_factor_is_never_applied_below_the_horizon():
    c = PvCorrection(global_factor=0.5, global_samples=100, basis="тест")
    assert c.factor_at(180, -5) == 1.0


def test_correction_is_clamped(cfg):
    """Одна дивна доба не має права підняти прогноз у кілька разів."""
    c = PvCorrection(global_factor=9.0, global_samples=500, basis="тест")
    assert c.factor_at(180, 30) <= 1.6
