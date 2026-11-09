"""Предиктивна діагностика: ознаки, внесення несправностей, детектори (KPI 4).

Телеметрія тут синтетична й самодостатня: тести не мусять залежати від бази
пілоту, яка щохвилини поповнюється. Натомість кожна перевірка будує ряд із
наперед відомою правдою — і тоді видно не лише те, що детектор спрацював, а й
те, що він спрацював на тому, на чому мусив.

Окремо перевіряється те, на чому ця реалізація вже помилялась: опора довкілля,
яка рухається разом із несправністю; модель, навчена на записі з несправністю;
пропуски, що рвуть витримку; і законні плато, які не є несправністю.
"""

from __future__ import annotations

import json

import numpy as np
import pandas as pd
import pytest

from hems.diagnostics import faults
from hems.diagnostics.detectors import RULES, Rule, detect, readiness
from hems.diagnostics.evaluate import ONSET_MARGIN_H, _rebuild, evaluate
from hems.diagnostics.signals import (
    PACK_CELLS,
    VISIBLE_CELLS,
    all_cells,
    build,
    frame,
    hidden_cell_v,
    resistance_trend,
    soc_per_kwh,
    stuck_runs,
    thermal_residual,
)

STEP_S = 120
CELL_V = 3.30
PACK_R = 0.030  # Ом — те, що детектор мусить відтворити


def _rows(days: float = 12.0, cells: int = VISIBLE_CELLS, resistance: float = PACK_R,
          seed: int = 3) -> list[dict]:
    """Синтетична телеметрія з реалістичним добовим циклом.

    Дім споживає з батареї, уночі приходить заряд від мережі; струм гуляє в
    широкому діапазоні — інакше опір за просадкою не оцінити.
    """
    rng = np.random.default_rng(seed)
    index = pd.date_range("2026-10-01", periods=int(days * 86400 / STEP_S), freq=f"{STEP_S}s")
    # У масив, не в pandas-індекс: індекс незмінний, і додати до нього пуски
    # приладів неможливо.
    hour = np.asarray(index.hour + index.minute / 60, dtype=float)

    load_w = 180 + 140 * np.sin((hour - 7) / 24 * 2 * np.pi) ** 2 + rng.normal(0, 12, len(index))
    # Побутові пуски: чайник, насос, пральна машина. Без них струм у межах
    # години майже сталий, і нахил «напруга від струму» не визначений — тобто
    # опір не оцінити. Справжній дім саме цим і відрізняється від рівного
    # навантаження, і оцінка опору живе рівно за його рахунок.
    for _ in range(int(days * 14)):
        start = rng.integers(0, len(index) - 30)
        length = int(rng.integers(5, 25))
        load_w[start:start + length] += rng.uniform(1200, 2400)
    load_w = np.clip(load_w, 60, None)
    charging = (hour >= 1) & (hour < 4)
    charge_w = np.where(charging, 2600.0, 0.0)

    # Знак як в інвертора: додатна потужність — розряд, відʼємна — заряд.
    battery_w = np.where(charging, -charge_w, load_w / 0.959 + 32)

    # SOC не малюємо синусом, а інтегруємо потік: інакше відношення «відсотків
    # на кВт·год» не має фізичного сенсу й перевіряти ним нічого. Заряд
    # доходить до повних 100 %, де BMS перекалібровує відсоток.
    capacity_kwh, step_h = 5.12, STEP_S / 3600
    soc = np.empty(len(index))
    level = 85.0
    for i in range(len(index)):
        # Дійшовши до нижнього порогу, інвертор переходить на мережу, а не
        # тримає батарею на упорі: інакше SOC годинами стоїть на одному
        # значенні під розрядом, і це виглядає як застиглий датчик, хоча
        # насправді так поводився б лише зіпсований генератор даних.
        if level <= 25.0 and battery_w[i] > 0:
            battery_w[i] = 0.0
        level -= battery_w[i] * step_h / 1000 / capacity_kwh * 100
        level = min(100.0, max(20.0, level))
        soc[i] = round(level)
    current = battery_w / (CELL_V * PACK_CELLS)
    battery_v = CELL_V * PACK_CELLS - current * resistance
    bms_temp = 24 + 2 * np.sin(hour / 24 * 2 * np.pi)
    # Коефіцієнт підібраний так, щоб здоровий ряд тримався в межах пілоту
    # (19–52 °C): інакше межа дерейтингу 90 °C досягається вже на побутових
    # пусках, і «запас часу» виходить фіктивно коротким.
    inverter_temp = bms_temp + 4 + 0.005 * (load_w + np.abs(charge_w)) + rng.normal(0, 0.25, len(index))

    out = []
    for i, ts in enumerate(index):
        per_cell = battery_v[i] / PACK_CELLS
        visible = [round(per_cell + rng.normal(0, 0.0015), 4) for _ in range(cells)]
        payload = {
            "telemetry": {
                "bms_voltage": round(float(battery_v[i]), 3),
                "bms_temp": round(float(bms_temp[i]), 1),
                "inverter_temp": round(float(inverter_temp[i]), 1),
                "dcdc_temp": round(float(bms_temp[i] + 1), 1),
                "pv1_power": 0.0, "pv2_power": 0.0,
                "pv1_voltage": 0.0, "pv2_voltage": 0.0,
            },
            "cells": visible,
        }
        out.append({
            "ts": ts.isoformat(timespec="seconds"),
            "status": 10.0 if charging[i] else 2.0,
            "soc": float(soc[i]),
            "battery_v": round(float(battery_v[i]), 3),
            "battery_w": round(float(battery_w[i]), 1),
            "load_w": round(float(load_w[i]), 1),
            "grid_v": 230.0,
            "pv_w": 0.0,
            "cell_min_v": min(visible),
            "cell_max_v": max(visible),
            "bms_ok": 1,
            "payload": json.dumps(payload, ensure_ascii=False),
        })
    return out


# ───────────────────────── ознаки ─────────────────────────

def test_hidden_sixteenth_cell_is_reconstructed():
    """Інвертор віддає 15 слотів із 16 — шістнадцяту видно різницею.

    Без цього несправна шістнадцята комірка лишилась би невидимою назовсім:
    регістр 212 інвертор тримає нульовим.
    """
    visible = [3.30] * VISIBLE_CELLS
    assert hidden_cell_v(visible, 3.30 * PACK_CELLS) == pytest.approx(3.30, abs=1e-6)
    assert len(all_cells(visible, 3.30 * PACK_CELLS)) == PACK_CELLS
    # Неузгоджені дані краще відкинути, ніж видати нефізичну комірку.
    assert hidden_cell_v(visible, 10.0) is None
    assert hidden_cell_v(visible, None) is None
    assert hidden_cell_v([3.3] * 8, 3.3 * PACK_CELLS) is None


def test_cell_count_covers_the_whole_pack():
    signals = build(_rows(days=3))
    assert signals["cell_count"].mode().iloc[0] == PACK_CELLS


def test_resistance_estimate_recovers_the_real_value():
    """Опір міряється просадкою напруги на струмі, і він мусить збігтися."""
    estimate = resistance_trend(frame(_rows(days=8, resistance=PACK_R)))
    assert len(estimate) >= 5
    assert estimate.median() == pytest.approx(PACK_R, rel=0.15)
    assert (estimate > 0).all(), "відʼємного опору не буває"


def test_resistance_follows_a_real_rise():
    low = resistance_trend(frame(_rows(days=8, resistance=0.030))).median()
    high = resistance_trend(frame(_rows(days=8, resistance=0.060))).median()
    assert high > low * 1.6


def test_soc_per_kwh_is_near_the_nominal_capacity():
    ratio = soc_per_kwh(frame(_rows(days=8)))
    assert len(ratio) >= 3
    # 5.12 кВт·год дають близько 19.5 %/кВт·год; модель споживання тут
    # спрощена, тож допуск широкий — важлива не величина, а її стабільність.
    assert 12 < ratio.median() < 32
    assert ratio.std() / ratio.median() < 0.3


def test_thermal_reference_does_not_move_with_the_fault():
    """Опора довкілля мусить бути незалежною від несправності.

    І добовий мінімум самої температури, і температура DCDC повзуть слідом за
    перегрівом: перший — бо мінімум росте разом із дрейфом, друга — бо сидить
    під тим самим радіатором. На такій опорі залишок насичується, і монотонний
    дрейф стає невидимим. Тому опора — температура BMS, в окремому корпусі.
    """
    rows = _rows(days=10)
    base = frame(rows)
    onset = base.index[0] + pd.Timedelta(hours=96)
    hot = faults.overheating(base, c_per_day=12.0, onset=onset)

    with_bms = thermal_residual(hot.frame, None, onset)
    without = hot.frame.drop(columns=["bms_temp"])
    rolling = thermal_residual(without, None, onset)

    grew = with_bms.loc[onset:].resample("24h").median().dropna()
    assert len(grew) >= 3
    # З незалежною опорою залишок росте добу за добою.
    assert grew.iloc[-1] > grew.iloc[0] * 2
    # Без неї — насичується, і саме це колись приховало несправність.
    saturated = rolling.loc[onset:].resample("24h").median().dropna()
    assert saturated.iloc[-1] < grew.iloc[-1] / 2


def test_thermal_model_is_not_trained_on_the_fault():
    """Модель, навчена на записі з несправністю, вбирає її в себе."""
    rows = _rows(days=10)
    base = frame(rows)
    onset = base.index[0] + pd.Timedelta(hours=96)
    hot = faults.overheating(base, c_per_day=12.0, onset=onset)

    honest = thermal_residual(hot.frame, None, onset).loc[onset:].median()
    polluted = thermal_residual(hot.frame, None, None).loc[onset:].median()
    assert honest > polluted * 1.5


def test_frozen_soc_counts_only_under_discharge():
    """Плато на повному заряді — норма, під розрядом — несправність.

    Під абсорбцією BMS годинами тримає 100 %, і вважати це застиглим датчиком
    означало б хибну тривогу щодоби. А ось нерухомий відсоток під струмом
    розряду фізично неможливий — і це видно на будь-якому значенні, навіть
    якщо датчик замер саме на 100 %.
    """
    index = pd.date_range("2026-10-01", periods=400, freq="2min")
    soc = pd.Series(100.0, index=index)

    # Заряд: плато законне, маска всюди вимкнена — нерухомості не існує.
    idle = pd.Series(False, index=index)
    assert stuck_runs(soc, min_samples=30, moving=idle).max() == 0

    # Розряд: те саме плато — несправність, і значення не має значення.
    discharging = pd.Series(True, index=index)
    assert stuck_runs(soc, min_samples=30, moving=discharging).max() >= 30

    # Перехід від заряду до розряду не переносить плато в розряд готовим:
    # лічильник мусить починатися заново, інакше тривога спрацює одразу.
    half = pd.Series(False, index=index)
    half.iloc[200:] = True
    runs = stuck_runs(soc, min_samples=30, moving=half)
    assert runs.iloc[200:228].max() == 0, "плато заряду перенеслось у розряд"
    assert runs.iloc[260:].max() >= 30


# ───────────────────────── несправності ─────────────────────────

@pytest.mark.parametrize("name", sorted(faults.CATALOGUE))
def test_every_fault_changes_the_telemetry(name):
    """Несправність, яка нічого не змінює, нічого й не перевіряє."""
    base = frame(_rows(days=10))
    if name in {"string_loss"}:
        pytest.skip("стрінги перевіряються окремо: у цьому ряді генерації немає")
    onset = base.index[0] + pd.Timedelta(hours=96)
    injection = faults.CATALOGUE[name](base, onset)
    after = injection.frame.loc[onset:]
    before = base.loc[onset:]
    changed = sum(
        not np.allclose(after[c].astype(float).fillna(0), before[c].astype(float).fillna(0))
        for c in ("soc", "battery_v", "bms_voltage", "inverter_temp", "pv1_power")
        if c in after
    )
    cells_changed = any(a != b for a, b in zip(after["cells"], before["cells"]))
    assert changed or cells_changed, "несправність не змінила жодної величини"
    assert injection.onset >= onset


def test_resistance_fault_does_not_fake_a_cell_imbalance():
    """Просадка від опору розподілена по пакету, а не повішена на одну комірку.

    Якщо відняти її лише від напруги пакета, усю різницю вбере відновлена
    шістнадцята комірка — і детектор розбалансу спіймає несправність, якої
    немає, замість тієї, яка є.
    """
    base = frame(_rows(days=10))
    onset = base.index[0] + pd.Timedelta(hours=96)
    injected = faults.resistance_rise(base, mohm_per_day=20.0, onset=onset)
    signals = _rebuild(injected, onset)
    spread = signals["cell_spread"]
    assert spread.loc[onset:].median() < spread.loc[:onset].median() * 3


def test_capacity_fade_keeps_the_full_charge_point():
    """Сіла батарея чи ні, заряджена до повної вона показує 100 %.

    BMS перекалібровує відсоток на повному заряді. Без цього скидання SOC
    поволі зʼїжджає вниз, робить штучні плато — і спрацьовує детектор
    застиглого датчика, тобто не та несправність.
    """
    base = frame(_rows(days=10))
    onset = base.index[0] + pd.Timedelta(hours=96)
    faded = faults.capacity_fade(base, pct_per_day=3.0, onset=onset).frame
    assert faded["soc"].loc[onset:].max() >= 98


def test_faults_with_protection_report_a_trip_time():
    base = frame(_rows(days=14))
    onset = base.index[0] + pd.Timedelta(hours=72)
    protected = faults.cell_imbalance(base, cell=2, mv_per_day=90.0, onset=onset)
    assert protected.has_protection
    assert protected.trip is not None and protected.trip > onset
    assert protected.window_h > 0

    # А мертвий стрінг захисту не має: інвертор працюватиме далі.
    dead = faults.string_loss(base, string=1, onset=onset)
    assert not dead.has_protection and dead.trip is None


# ───────────────────────── детектори ─────────────────────────

def test_no_false_alarms_on_healthy_telemetry():
    """Головна вимога KPI 4 після повноти: тиша, коли все гаразд."""
    rows = _rows(days=14)
    fit_until = frame(rows).index[0] + pd.Timedelta(hours=120)
    alarms = detect(build(rows, fit_until=fit_until), baseline_h=120.0)
    assert alarms == [], [a.as_dict() for a in alarms]


def test_gaps_do_not_break_the_hold():
    """Пропуск — це «немає даних», а не «все гаразд».

    Розріджені ознаки й режими без коефіцієнтів дають діри. Якщо вважати їх
    відсутністю тривоги, витримка рветься й детектор спрацьовує з запізненням
    на тижні — саме так перегрів колись виявлявся через 11 діб.
    """
    index = pd.date_range("2026-10-01", periods=200, freq="2min")
    signals = pd.DataFrame({"soc": 50.0, "probe": np.nan}, index=index)
    signals.loc[signals.index[:60], "probe"] = 1.0        # базова лінія
    signals.loc[signals.index[60::4], "probe"] = 50.0     # відхилення з дірами
    rule = Rule("probe", "probe", +1, "тест", threshold=3.0, persist=5,
                smooth="30min", floor=0.5)
    alarms = detect(signals, baseline_h=2.0, rules=(rule,))
    assert alarms, "діри не мають заважати витримці"


def test_detectors_report_when_they_lack_history():
    """«Історії ще мало» і «несправності немає» — різні твердження."""
    short = build(_rows(days=1))
    status = readiness(short, baseline_h=120.0)
    assert not status["resistance"], "на одній добі опір не має норми"
    assert not status["string"], "без панелей детектору стрінгів нема що робити"


def test_kpi4_is_met_on_synthetic_telemetry():
    """Повний прогін KPI 4: повнота, хибні тривоги, запас часу."""
    from hems.config import load_config

    cfg = load_config()
    cfg.pv.peak_power_kw, cfg.pv.mppt_max_kw = 4.0, 6.0
    report = evaluate(_rows(days=16), baseline_h=120.0,
                      pv_for_strings=(cfg.site, cfg.pv, cfg.inverter.mppt_efficiency))

    assert report.recall_pct >= 90.0, [f.as_dict() for f in report.faults if not f.detected]
    assert report.false_per_week <= 1.0, [a.as_dict() for a in report.false_alarms]
    leads = report.leads_h
    assert leads, "жодна несправність не дійшла до захисту — запас часу не виміряний"
    assert min(leads) >= 24.0, report.as_dict()["faults"]
    assert all(report.checks.values()), report.checks


def test_alarm_before_onset_is_not_counted_as_detection():
    """Тривога до початку деградації — хибна, а не виявлення."""
    report = evaluate(_rows(days=16), baseline_h=120.0)
    for result in report.faults:
        if result.first_alarm is not None:
            assert result.first_alarm >= result.onset


def test_evaluate_accepts_the_arguments_the_api_leaves_unset():
    """`rules` і `catalogue` як None означають «типові», а не «порожні».

    Так їх передає `/api/diagnostics/kpi`, і доти ендпоїнт падав: None доходив
    до `detect`, і той намагався по ньому пройтися. Модуль був перевірений
    тестами, а сторінки, яка б його викликала, не існувало — тому й не впало
    раніше. Каталог тут обрізаний до однієї несправності: перевіряється форма
    виклику, а не повнота виявлення, і дев'ять прогонів на це витрачати нема за що.
    """
    report = evaluate(_rows(days=7), baseline_h=120.0, rules=None,
                      catalogue={"stuck_soc": faults.CATALOGUE["stuck_soc"]})
    assert len(report.faults) == 1
    assert report.faults[0].name == "stuck_soc"
