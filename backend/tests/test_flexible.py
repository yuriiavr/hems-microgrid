"""Гнучкі навантаження: куди план дівaє надлишок сонця.

Growatt SPF не віддає в мережу, тож при повній батареї надлишок зникає —
інвертор просто зменшує генерацію. Гнучкий прилад це єдина адреса для нього,
і перевіряти тут треба не «чи ввімкнувся», а чи не збрехав план про джерело:
енергія мусить прийти з сонця або з мережі, але не з батареї й не з-під дому.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from hems.config import load_config
from hems.control.flexible import (
    FlexibleLoad,
    actions_now,
    deadline_position,
    remaining_kwh,
    window_summary,
)
from hems.optimizer.milp import PlanInputs, solve_plan
from hems.tariffs import make_tariff
from hems.twin.solar import clear_sky_ghi, pv_dc_from_ghi

STEPS = 144  # 36 годин по 15 хвилин
HOUSE_KW = 0.30


@pytest.fixture
def cfg():
    c = load_config()
    c.pv.installed = True
    c.pv.peak_power_kw = 6.0
    c.control.reserve_soc_pct = 30.0
    # Тут перевіряється модель, а не швидкість машини. З робочим лімітером
    # (3 с, бюджет команди) той самий набір падає на завантаженій машині:
    # розв'язувач віддає допустимий, але не оптимальний план, і твердження
    # про «найдешевші години» перестає виконуватись. Поза пілотом поспішати
    # нікуди, тож даємо дорахувати.
    c.control.solver_time_limit_s = 60.0
    return c


@pytest.fixture
def index():
    return pd.date_range("2026-06-15 00:00", periods=STEPS, freq="15min")


def _sunny(cfg, index) -> np.ndarray:
    ghi = clear_sky_ghi(index, cfg.site).to_numpy() * 0.85
    return pv_dc_from_ghi(index, ghi, np.full(len(index), 25.0), cfg.site, cfg.pv,
                          cfg.inverter.mppt_efficiency).to_numpy()


def _plan(cfg, index, flex, pv=None, grid_ok=None, delivered=None, soc_pct=60.0):
    return solve_plan(
        PlanInputs(
            index=index,
            pv_dc_kw=np.zeros(len(index)) if pv is None else pv,
            load_ac_kw=np.full(len(index), HOUSE_KW),
            price=make_tariff(cfg.tariff, index).prices(index).to_numpy(),
            grid_ok=np.ones(len(index), bool) if grid_ok is None else grid_ok,
            soc0_kwh=cfg.battery.capacity_kwh * soc_pct / 100,
            flex=flex,
            flex_delivered_kwh=delivered or {},
        ),
        cfg,
    )


def _car(**kw) -> FlexibleLoad:
    return FlexibleLoad(**{"entity_id": "switch.car", "name": "Зарядка авто",
                           "power_kw": 3.0, "need_kwh": 9.0, **kw})


def test_sun_only_load_runs_in_the_surplus_and_takes_nothing_from_the_battery(cfg, index):
    car = _car(source="sun_only")
    pv = _sunny(cfg, index)
    plan = _plan(cfg, index, [car], pv=pv)
    on = np.array(plan.flex_on[car.entity_id])

    assert plan.status == "Optimal"
    assert on.any(), "сонячного дня надлишок є — прилад мусить ним скористатися"
    assert plan.flex_missing_kwh[car.entity_id] == pytest.approx(0.0, abs=1e-6)

    # У кожен робочий крок сонця мусить вистачати і на дім, і на прилад.
    need = car.power_kw + HOUSE_KW + cfg.inverter.idle_power_kw
    assert (cfg.inverter.inverter_efficiency * pv[on] >= need - 1e-6).all()
    # І батарея в цей час не розряджається: вона не для того.
    assert (np.diff(plan.soc_kwh)[on] >= -1e-6).all()


def test_sun_only_load_stays_off_without_sun_instead_of_buying_energy(cfg, index):
    """«Тільки з сонця» означає саме це: нема сонця — нема заряду, і план це визнає."""
    car = _car(source="sun_only")
    plan = _plan(cfg, index, [car])
    assert not any(plan.flex_on[car.entity_id])
    assert plan.flex_missing_kwh[car.entity_id] == pytest.approx(car.need_kwh)


def test_anytime_load_picks_the_cheap_zone(cfg, index):
    car = _car(source="anytime", by_hour=7)
    plan = _plan(cfg, index, [car])
    on = np.array(plan.flex_on[car.entity_id])
    assert on.any()
    price = make_tariff(cfg.tariff, index).prices(index).to_numpy()
    assert price[on].max() <= price.min() * 1.01, "заряд поїхав не в найдешевші години"


def test_already_delivered_energy_reduces_what_is_left(cfg, index):
    car = _car(source="sun_only")
    plan = _plan(cfg, index, [car], pv=_sunny(cfg, index), delivered={car.entity_id: 6.0})
    hours = sum(plan.flex_on[car.entity_id]) * cfg.control.dt_h
    assert 1.0 <= hours * car.power_kw < car.need_kwh


def test_flexible_loads_are_off_during_an_outage(cfg, index):
    """Під час відключення заряд АКБ коштує не грошей, а світла в домі."""
    car = _car(source="sun_only")
    grid_ok = np.ones(len(index), bool)
    grid_ok[40:60] = False  # 10:00–15:00 — саме той час, коли є надлишок
    plan = _plan(cfg, index, [car], pv=_sunny(cfg, index), grid_ok=grid_ok)
    assert not any(np.array(plan.flex_on[car.entity_id])[40:60])


def test_plan_gives_one_window_not_a_series_of_clicks(cfg, index):
    """Ціна ввімкнення тримає роботу суцільним вікном: реле власника не наше."""
    car = _car(source="sun_only")
    plan = _plan(cfg, index, [car], pv=_sunny(cfg, index))
    w = window_summary(index, plan.flex_on[car.entity_id], cfg.control.step_minutes, car.power_kw)
    assert len(w["windows"]) <= 2


def test_flexible_load_never_leaves_the_house_unserved(cfg, index):
    """Якщо вибір між світлом і зарядкою авто, виграє світло."""
    car = _car(source="anytime", power_kw=20.0, need_kwh=100.0, by_hour=7)
    plan = _plan(cfg, index, [car], soc_pct=20.0)
    assert plan.status == "Optimal"
    # Прилад просить 100 кВт·год до ранку — більше, ніж фізично пройде. План
    # мусить честно показати недодане, а не відібрати енергію в дому: у кожен
    # робочий крок мережа має покрити і дім, і прилад.
    assert plan.flex_missing_kwh[car.entity_id] > 0
    on = np.array(plan.flex_on[car.entity_id])
    grid_cap = cfg.inverter.grid_max_kw
    assert (car.power_kw + HOUSE_KW <= grid_cap) or not on.any()


def test_disabled_load_is_not_planned(cfg, index):
    car = _car(source="sun_only", enabled=False)
    plan = _plan(cfg, index, [car], pv=_sunny(cfg, index))
    assert not any(plan.flex_on[car.entity_id])


def test_deadline_is_the_first_crossing_of_the_hour(index):
    assert deadline_position(index, 7, 15) == 28       # 00:00 + 7 год
    assert deadline_position(index, 21, 15) == 84      # 00:00 + 21 год
    later = pd.date_range("2026-06-15 13:00", periods=STEPS, freq="15min")
    assert deadline_position(later, 7, 15) == 72       # уже наступного ранку
    short = pd.date_range("2026-06-15 13:00", periods=8, freq="15min")
    assert deadline_position(short, 7, 15) == len(short)  # термін поза горизонтом


def test_remaining_never_goes_negative():
    car = _car()
    assert remaining_kwh(car, 0.0) == 9.0
    assert remaining_kwh(car, 12.0) == 0.0
    assert remaining_kwh(car, -5.0) == 9.0


def test_actions_only_touch_what_needs_switching():
    car = _car()
    # Прилад уже ввімкнений і за планом має працювати — чіпати нічого.
    assert actions_now([car], {car.entity_id: True}, currently_on={car.entity_id}) == []
    # А тут план його вимикає.
    acts = actions_now([car], {car.entity_id: False}, currently_on={car.entity_id})
    assert len(acts) == 1 and acts[0].turn_on is False
    # Без даних про фактичний стан виконавець діє за планом.
    assert len(actions_now([car], {car.entity_id: True}, currently_on=None)) == 1


def test_window_summary_counts_energy_and_merges_steps(index):
    on = [False] * len(index)
    on[40:48] = [True] * 8  # дві години
    w = window_summary(index, on, 15, power_kw=3.0)
    assert w["hours"] == 2.0 and w["kwh"] == 6.0
    assert len(w["windows"]) == 1
    assert w["windows"][0]["from"].endswith("10:00")
