"""Діагностичні ознаки з телеметрії.

KPI 4 вимагає попередження **щонайменше за 24 години** до спрацювання захисту.
Порогові сигналізації цього не дають за побудовою: поріг спрацьовує тоді, коли
стан уже поганий. Тому тут рахуються не значення, а величини, що повільно
дрейфують: розбіг комірок, внутрішній опір, перегрів над очікуваним,
асиметрія стрінгів. Саме їхній тренд і дає добу запасу.

Про шістнадцяту комірку. Пілотна DL5.0C — 16S, але інвертор віддає лише 15
слотів (регістр 212 лишається нульовим), тож пряме спостереження однієї
комірки з шістнадцяти недоступне. Її напругу відновлюємо різницею між напругою
пакета й сумою видимих комірок: роздільність по пакету 10 мВ, а несправності
розбалансу — це десятки й сотні мВ, тож для діагностики цього досить. Без цього
трюку несправна шістнадцята комірка лишилась би невидимою назовсім.
"""

from __future__ import annotations

import json
from typing import Any

import numpy as np
import pandas as pd

VISIBLE_CELLS = 15
PACK_CELLS = 16
# Нижче цього струму напруга під навантаженням нічого не каже про опір.
MIN_CURRENT_A = 3.0
# Вікно, у межах якого SOC майже не змінюється, тож напругу можна вважати
# функцією лише струму: за годину дім бере трохи більше ніж 0.2 кВт·год.
RESISTANCE_WINDOW = "1h"
MIN_RESISTANCE_SAMPLES = 8
# Розмах струму у вікні. Нахил регресії по вузькому діапазону погано визначений:
# на пілоті послаблення вимоги з 10 А до 1 А роздуває розкид оцінки з 3.8 до
# 10.8 мОм при медіані 32 мОм, тобто оцінка стає шумом, а детектор — хибним.
MIN_CURRENT_SPAN_A = 10.0
# Межа фізичності для пакета 51.2 В: сотні міліом — це вже не старіння, а обрив.
MAX_RESISTANCE_OHM = 0.5


def _payload(row: dict[str, Any]) -> dict[str, Any]:
    raw = row.get("payload")
    if isinstance(raw, dict):
        return raw
    if isinstance(raw, str):
        try:
            return json.loads(raw)
        except ValueError:
            return {}
    return {}


def frame(rows: list[dict[str, Any]]) -> pd.DataFrame:
    """Телеметрія в кадр із розгорнутими комірками й температурами."""
    if not rows:
        return pd.DataFrame()
    records = []
    for row in rows:
        p = _payload(row)
        t = p.get("telemetry") or {}
        cells = [v for v in (p.get("cells") or []) if v]
        records.append({
            "ts": row["ts"],
            "status": row.get("status"),
            "soc": row.get("soc"),
            "battery_v": row.get("battery_v"),
            "battery_w": row.get("battery_w"),
            "load_w": row.get("load_w"),
            "grid_v": row.get("grid_v"),
            "pv_w": row.get("pv_w"),
            "bms_voltage": t.get("bms_voltage"),
            "bms_temp": t.get("bms_temp"),
            "inverter_temp": t.get("inverter_temp"),
            "dcdc_temp": t.get("dcdc_temp"),
            "pv1_power": t.get("pv1_power"),
            "pv2_power": t.get("pv2_power"),
            "pv1_voltage": t.get("pv1_voltage"),
            "pv2_voltage": t.get("pv2_voltage"),
            "cells": cells,
        })
    frame = pd.DataFrame(records)
    frame["ts"] = pd.to_datetime(frame["ts"])
    return frame.set_index("ts").sort_index()


def hidden_cell_v(cells: list[float], bms_voltage: float | None) -> float | None:
    """Напруга невидимої комірки — різниця між пакетом і сумою видимих.

    Повертає None, коли відновити нема з чого: без напруги пакета або коли
    комірок прийшло не 15 (інша збірка — трюк не застосовний).
    """
    if bms_voltage is None or len(cells) != VISIBLE_CELLS:
        return None
    rest = float(bms_voltage) - float(np.sum(cells))
    # Відсікаємо явну нефізичність: якщо різниця не схожа на одну комірку
    # LiFePO4, значить напруга пакета або комірки прийшли неузгоджені.
    return rest if 2.0 <= rest <= 4.0 else None


def all_cells(cells: list[float], bms_voltage: float | None) -> list[float]:
    """Усі комірки пакета: видимі плюс відновлена шістнадцята."""
    hidden = hidden_cell_v(cells, bms_voltage)
    return [*cells, hidden] if hidden is not None else list(cells)


def cell_signals(frame: pd.DataFrame) -> pd.DataFrame:
    """Розбіг комірок із урахуванням невидимої."""
    rows = []
    for cells, bms_v in zip(frame["cells"], frame["bms_voltage"]):
        full = all_cells(list(cells), bms_v)
        if not full:
            rows.append((np.nan, np.nan, np.nan, np.nan, 0))
            continue
        arr = np.asarray(full, dtype=float)
        rows.append((arr.min(), arr.max(), arr.max() - arr.min(), arr.mean(), len(arr)))
    return pd.DataFrame(rows, index=frame.index,
                        columns=["cell_min", "cell_max", "cell_spread", "cell_mean", "cell_count"])


def battery_current_a(frame: pd.DataFrame) -> pd.Series:
    """Струм АКБ за потужністю й напругою, А (знак — як у потужності)."""
    v = frame["battery_v"].replace(0, np.nan)
    return (frame["battery_w"] / v).rename("battery_i")


def resistance_trend(frame: pd.DataFrame, window: str = RESISTANCE_WINDOW) -> pd.Series:
    """Внутрішній опір пакета за просадкою напруги на струмі, Ом.

    У межах години SOC майже не змінюється, тож напругу можна вважати функцією
    лише струму: `U = OCV − I·R`. Нахил регресії по вікну й дає R. Зростання R —
    класична ознака старіння або поганого контакту, і воно повільне, тож тренд
    видно задовго до того, як просадка доведе до відсічки.
    """
    current = battery_current_a(frame)
    data = pd.DataFrame({"v": frame["battery_v"], "i": current}).dropna()
    data = data[data["i"].abs() >= MIN_CURRENT_A]
    if data.empty:
        return pd.Series(dtype="float64", name="resistance_ohm")

    out: dict[pd.Timestamp, float] = {}
    for stamp, chunk in data.resample(window):
        # Заряд і розряд в одному вікні перевертають знак нахилу: при заряді
        # напруга зі струмом росте, при розряді падає. Змішавши їх, отримаємо
        # «від'ємний опір», тож вікно зводиться до переважного напрямку.
        sign = np.sign(chunk["i"].median())
        same = chunk[np.sign(chunk["i"]) == sign]
        if len(same) < MIN_RESISTANCE_SAMPLES:
            continue
        if float(same["i"].max() - same["i"].min()) < MIN_CURRENT_SPAN_A:
            continue
        # U = a + b·I, де b = −R: опір додатний, коли напруга падає зі струмом.
        b, _a = np.polyfit(same["i"].to_numpy(), same["v"].to_numpy(), 1)
        resistance = -float(b) * float(sign)
        # Нефізичні значення відкидаємо: для пакета 51.2 В це одиниці-десятки
        # мілиом, а не омів, і від'ємного опору не буває.
        if 0.0 < resistance < MAX_RESISTANCE_OHM:
            out[stamp] = resistance
    return pd.Series(out, name="resistance_ohm").sort_index()


def soc_per_kwh(frame: pd.DataFrame, window: str = "4h",
                min_kwh: float = 0.4) -> pd.Series:
    """Скільки відсотків заряду коштує кіловат-година відбору, %/кВт·год.

    Для здорової батареї це стала величина: 100 % поділити на корисну ємність.
    Коли ємність тане, та сама кВт·год знімає більше відсотків — і це видно
    задовго до того, як дім уперше згасне раніше обіцяного.

    Беруться лише вікна чистого розряду: якщо всередині був заряд, відношення
    описує не ємність, а те, що батарею встигли підзарядити. Вікно й мінімальна
    енергія навмисно великі: SOC інвертор віддає цілими відсотками, тож на
    короткому вікні відношення стрибає на самому квантуванні.

    Абсолютне значення зміщене: регістр потужності АКБ занижує відбір, бо
    частину інвертор бере повз власний датчик. Для виявлення це не важливо —
    детектор дивиться на зміну, а не на величину.
    """
    data = pd.DataFrame({"soc": frame["soc"], "w": frame["battery_w"]}).dropna()
    if data.empty:
        return pd.Series(dtype="float64", name="soc_per_kwh")
    step_h = (data.index.to_series().diff().dt.total_seconds().median() or 600) / 3600

    out: dict[pd.Timestamp, float] = {}
    for stamp, chunk in data.resample(window):
        if len(chunk) < 4 or (chunk["w"] < 0).any():
            continue
        delivered = float(chunk["w"].clip(lower=0).sum()) * step_h / 1000
        drop = float(chunk["soc"].iloc[0] - chunk["soc"].iloc[-1])
        if delivered >= min_kwh and drop > 0:
            out[stamp] = drop / delivered
    return pd.Series(out, name="soc_per_kwh").sort_index()


def thermal_residual(frame: pd.DataFrame, ambient_c: pd.Series | None = None,
                     fit_until: pd.Timestamp | None = None) -> pd.Series:
    """Перегрів інвертора над очікуваним за навантаженням, °C.

    Температура корпуса складається з трьох частин: довкілля, нагрів від
    перекачаної потужності і — те, що нам потрібно — погіршення охолодження.
    Перші дві треба зняти, інакше детектор спіймає осінь: за два тижні довкілля
    змінюється на градуси, і залишок від фіксованої регресії поїде разом із ним.

    Довкілля знімається **незалежним** датчиком, і це тут головне. Спокусливо
    взяти добовий мінімум самої температури інвертора або температуру DCDC
    (розкид залишку виходить найменший, 0.37 °C), але обидві опори рухаються
    разом із несправністю: добовий мінімум повзе слідом за монотонним дрейфом і
    насичує залишок на денному прирості, а DCDC сидить під тим самим радіатором
    і тим самим вентилятором. На першому прогоні KPI 4 перегрів +14 °C/добу так
    і лишився непоміченим — залишок стояв на місці.

    Тому опора — температура BMS: батарея в окремому корпусі, гріється власним
    струмом, і погіршення охолодження інвертора на неї не впливає. Розкид
    залишку трохи більший (1.13 проти 0.37 °C), зате дрейф видно. Коли
    накопичиться прогноз погоди, опорою стане температура повітря — вона
    незалежна остаточно. Застереження: перегрів самої батареї цією опорою
    маскується, тож він потребує власного детектора.

    Гріє інвертор **не лише дім**. Коли повертається мережа, він заряджає АКБ
    кіловатами, яких у `load_w` немає зовсім: на пілоті 31.10 після повернення
    світла заряд 32 → 100 % за годину підняв корпус із 28 до 48 °C, і модель на
    одному навантаженні дому визнала це несправністю. Тому регресія будується
    на повній перекачаній потужності — дім плюс заряд батареї.

    І головне: втрати залежать від **режиму**. У DISCHARGE інвертор перетворює
    постійний струм батареї в змінний і гріється, у AC_CHARGE_BYPASS він
    пропускає мережу майже без втрат. За тієї самої потужності нагрів різний,
    тож коефіцієнти знімаються окремо на кожен режим: на пілоті це зменшує
    розкид залишку з 1.61 до 0.49 °C, тобто втричі підвищує чутливість.
    """
    charge_w = (-frame["battery_w"]).clip(lower=0)
    data = pd.DataFrame({
        "t": frame["inverter_temp"],
        "load": frame["load_w"].fillna(0) + charge_w.fillna(0),
        "mode": frame["status"] if "status" in frame else 0.0,
    }).dropna()
    if data.empty:
        return pd.Series(dtype="float64", name="thermal_residual")
    if ambient_c is not None and not ambient_c.empty:
        amb = ambient_c.reindex(data.index.union(ambient_c.index)).interpolate(
            method="time", limit_direction="both").reindex(data.index)
    elif "bms_temp" in frame and frame["bms_temp"].notna().sum() > 10:
        amb = frame["bms_temp"].reindex(data.index).interpolate(limit_direction="both")
    else:
        # Остання надія: без жодної незалежної опори дрейф невидимий, і це
        # треба знати, а не вважати, що детектор працює.
        amb = data["t"].rolling("24h", min_periods=10).min()
    data["t"] = data["t"] - amb
    data = data.dropna()
    if len(data) < 30 or data["load"].std() < 10:
        return pd.Series(dtype="float64", name="thermal_residual")

    # Коефіцієнти знімаються лише з чистого періоду. Якщо навчати регресію на
    # всьому записі, вона вбере несправність у себе: перегрів стане «нормою»,
    # залишок лишиться плоским, і детектор не побачить нічого. Так і було на
    # першому прогоні KPI 4 — модель на 19 добах із внесеним перегрівом
    # показала, що все гаразд.
    fit = data.loc[:fit_until] if fit_until is not None else data
    if len(fit) < 30 or fit["load"].std() < 10:
        fit = data

    # Спільна модель — запас на режим, якого в чистому періоді не було. Вона
    # гірша (на пілоті розкид 1.61 проти 0.49 °C), але сліпота гірша за неї:
    # відмова оцінювати незнайомий режим обертається тим, що несправність,
    # яка розвивається саме в ньому, лишається непоміченою. На пілоті так і
    # сталося: калібрування припало на роботу від мережі, перегрів розвивався
    # під розрядом, і детектор молчав доки режим не повернувся — 11 діб.
    pooled = np.polyfit(fit["load"].to_numpy(), fit["t"].to_numpy(), 1)

    residual = pd.Series(np.nan, index=data.index, name="thermal_residual")
    for mode, chunk in data.groupby("mode"):
        learn = fit[fit["mode"] == mode]
        if len(learn) >= 30 and learn["load"].std() >= 10:
            slope, offset = np.polyfit(learn["load"].to_numpy(), learn["t"].to_numpy(), 1)
        else:
            slope, offset = pooled
        residual.loc[chunk.index] = chunk["t"] - (offset + slope * chunk["load"])
    return residual


def string_asymmetry(frame: pd.DataFrame, min_total_w: float = 200.0) -> pd.Series:
    """Розбіжність двох стрінгів PV, частка від їхньої суми.

    Порівнювати має сенс лише коли обидва входи під схожою напругою: інакше
    різниця означає, що MPPT працює в різних точках, а не що стрінг помер.
    """
    p1, p2 = frame["pv1_power"], frame["pv2_power"]
    v1, v2 = frame["pv1_voltage"], frame["pv2_voltage"]
    total = (p1 + p2)
    usable = (total >= min_total_w) & v1.notna() & v2.notna() & (v1 > 50) & (v2 > 50)
    usable &= (v1 - v2).abs() <= 0.25 * pd.concat([v1, v2], axis=1).max(axis=1)
    value = ((p1 - p2).abs() / total.replace(0, np.nan)).where(usable)
    return value.rename("string_asymmetry")


def stuck_runs(series: pd.Series, min_samples: int = 30,
               moving: pd.Series | None = None) -> pd.Series:
    """Скільки проб підряд значення не змінювалось — ознака застиглого датчика.

    Застиглий датчик найгірший тим, що виглядає здоровим: керування спирається
    на число, якого вже немає. Шукається саме незмінність, а не вихід за межі.

    `moving` відсікає законну нерухомість: SOC на повній батареї годинами
    показує 100 %, і це норма, а не несправність. Рахуються лише проби, коли
    величина мусила змінюватись — тобто коли через батарею йде струм.
    """
    data = series.dropna()
    if data.empty:
        return pd.Series(dtype="float64", name=f"stuck_{series.name}")
    changed = data.diff().abs() > 1e-9
    if moving is None:
        block = changed.cumsum()
        allowed = pd.Series(True, index=data.index)
    else:
        # Плато рахується лише в межах маски, а не по всьому ряду: інакше
        # законне плато абсорбції переносилось би в розряд уже готовим
        # «застиганням» — щойно струм змінює напрямок, лічильник показував би
        # години нерухомості, яких під розрядом не було. Тому новий відрізок
        # починається і на зміні значення, і на вмиканні-вимиканні маски.
        allowed = moving.reindex(data.index).fillna(False).astype(bool)
        switched = allowed.ne(allowed.shift(1, fill_value=False))
        block = (changed | switched).cumsum()
    run_length = data.groupby(block).cumcount() + 1
    return run_length.where(allowed & (run_length >= min_samples), 0.0).rename(
        f"stuck_{series.name}")


def build(rows: list[dict[str, Any]], ambient_c: pd.Series | None = None,
          fit_until: pd.Timestamp | None = None) -> pd.DataFrame:
    """Повний набір діагностичних ознак на одній сітці часу.

    `fit_until` — межа чистого періоду, на якому вчаться параметри моделей.
    Без неї модель нагріву навчиться й на самій несправності.
    """
    base = frame(rows)
    if base.empty:
        return pd.DataFrame()
    cells = cell_signals(base)
    out = pd.concat([base.drop(columns=["cells"]), cells], axis=1)
    out["battery_i"] = battery_current_a(base)
    out["string_asymmetry"] = string_asymmetry(base)
    # Нерухомий SOC має сенс лише **під розрядом**. Під зарядом плато законне:
    # на абсорбції BMS годинами тримає 100 %, перш ніж відсоток зрушить. А ось
    # розряд струмом у кілька амперів годинами без зміни відсотка неможливий
    # фізично — і це видно незалежно від того, на якому значенні датчик замер.
    # Попередня умова «відсоток у середині діапазону» саме тут і провалювалась:
    # датчик, що застиг на 100 %, назовсім випадав із-під спостереження.
    current = out["battery_i"] >= 2.0
    out["stuck_soc"] = stuck_runs(base["soc"], moving=current).reindex(out.index).fillna(0.0)

    # Опір і перегрів рахуються по вікнах, тож розтягуються на сітку вперед:
    # між замірами значення не змінюється, і вгадувати його нічим.
    res = resistance_trend(base)
    out["resistance_ohm"] = (res.reindex(out.index.union(res.index)).ffill()
                             .reindex(out.index) if not res.empty else np.nan)
    thermal = thermal_residual(base, ambient_c, fit_until)
    out["thermal_residual"] = (thermal.reindex(out.index) if not thermal.empty else np.nan)
    fade = soc_per_kwh(base)
    out["soc_per_kwh"] = (fade.reindex(out.index.union(fade.index)).ffill()
                          .reindex(out.index) if not fade.empty else np.nan)
    return out
