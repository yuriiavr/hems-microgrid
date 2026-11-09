"""Підгонка моделі СЕС під конкретний дах.

Прогноз погоди однаковий на весь район, а дах у кожного свій: в одного тінь від
сусіднього будинку після обіду, в іншого панелі повертаються за Сонцем, у
третього вони просто брудні або поставлені не під тим кутом, що в налаштуваннях.
Модель цього не знає й знати не може — це треба виміряти.

Поправка прив'язана до **положення Сонця**, а не до години доби. Тінь від
будинку — функція геометрії неба: вона з'являється, коли Сонце приходить у певну
точку, а не коли годинник показує шістнадцяту. Та сама точка неба повторюється в
різні дати, тому затінення, виміряне в листопаді, лишається справедливим і в
лютому — чого не було б із прив'язкою до годин.

Три пастки, через які підгонка легко вчиться на вигадці:

1. **Обмеження збору.** За повної батареї інвертор сам зменшує відбір із
   панелей — генерація падає не через небо, а через те, що її нікуди подіти.
   Такі проби викидаються, інакше модель виглядала б завищеною щосонячного дня.
2. **Похибка прогнозу погоди.** Вона не має стосунку до даху, тож геометрія
   вчиться лише на пробах, коли небо було ясним: саме тоді прогнозу опромінення
   можна вірити, і залишок різниці — це вже властивість місця.
3. **Несиметрична ціна помилки.** Поправка, що знижує прогноз, безпечна:
   планувальник дозаряджає з мережі. Поправка, що його підвищує, залишає
   батарею пустішою перед відключенням, тому вимагає більше підтверджень.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

import numpy as np
import pandas as pd

from hems.config import PVConfig, SiteConfig
from hems.twin.solar import clear_sky_ghi, pv_dc_from_ghi, sun_position

AZ_STEP = 15.0   # комірка неба: 15° за азимутом
EL_STEP = 10.0   # і 10° за висотою
CLEAR_KT = 0.75  # вище цього індексу ясності прогнозу опромінення можна вірити
# Нижче цієї частки від потужності масиву ділення на модель дає шум, не поправку.
MIN_MODELLED_FRACTION = 0.05
# Проби за майже повної батареї не годяться: збір обмежує не небо, а інвертор.
CURTAIL_SOC_PCT = 97.0
# Несиметрична довіра: знизити прогноз можна на меншій кількості проб, ніж підняти.
MIN_SAMPLES_DOWN = 6
MIN_SAMPLES_UP = 16
MIN_GLOBAL_CLEAR = 24
FACTOR_CEIL = 1.6   # стеля: трекер за Сонцем дає помітно більше, але не вдвічі
STEP_MINUTES = 15


@dataclass(frozen=True)
class SkyCell:
    azimuth_deg: float
    elevation_deg: float
    factor: float
    samples: int


@dataclass(frozen=True)
class PvCorrection:
    """Поправка «модель → цей дах» за комірками неба."""

    cells: dict[tuple[int, int], tuple[float, int]] = field(default_factory=dict)
    global_factor: float = 1.0
    global_samples: int = 0
    # На чому побудовано загальний коефіцієнт: ясне небо надійніше.
    basis: str = "немає даних"
    days: float = 0.0
    # Скільки проб придатні до підгонки: за вирахуванням нічних, слабких і тих,
    # де збір обмежив сам інвертор.
    samples_total: int = 0
    samples_clear: int = 0
    samples_curtailed: int = 0
    measured_kwh: float = 0.0
    modelled_kwh: float = 0.0

    @property
    def ready(self) -> bool:
        return self.global_samples >= MIN_SAMPLES_DOWN

    @property
    def energy_bias_pct(self) -> float | None:
        """На скільки відсотків модель розійшлася з фактом за вибраний період."""
        if self.modelled_kwh <= 0:
            return None
        return round(100 * (self.measured_kwh - self.modelled_kwh) / self.modelled_kwh, 1)

    def _trusted(self, factor: float, samples: int) -> bool:
        return samples >= (MIN_SAMPLES_UP if factor > 1.0 else MIN_SAMPLES_DOWN)

    def factor_at(self, azimuth_deg: float, elevation_deg: float) -> float:
        """Поправка для конкретної точки неба. 1.0 — коли вірити ще нічому."""
        if elevation_deg <= 0:
            return 1.0
        cell = self.cells.get((int(azimuth_deg // AZ_STEP), int(elevation_deg // EL_STEP)))
        if cell and self._trusted(*cell):
            return float(np.clip(cell[0], 0.0, FACTOR_CEIL))
        if self._trusted(self.global_factor, self.global_samples):
            return float(np.clip(self.global_factor, 0.0, FACTOR_CEIL))
        return 1.0

    def apply(self, index: pd.DatetimeIndex, modelled_kw: np.ndarray, site: SiteConfig) -> np.ndarray:
        """Прикладає поправку до модельної кривої."""
        if not self.ready or len(index) == 0:
            return np.asarray(modelled_kw, dtype=float)
        sun = sun_position(index, site)
        k = np.array([self.factor_at(a, e) for a, e in zip(sun["azimuth"], sun["elevation"])])
        return np.asarray(modelled_kw, dtype=float) * k

    def shade_cells(self, threshold: float = 0.6) -> list[SkyCell]:
        """Комірки неба, де генерації стабільно бракує — тобто ймовірна тінь."""
        out = [
            SkyCell((a + 0.5) * AZ_STEP, (e + 0.5) * EL_STEP, round(k, 3), n)
            for (a, e), (k, n) in self.cells.items()
            if k < threshold and n >= MIN_SAMPLES_DOWN
        ]
        return sorted(out, key=lambda c: (c.azimuth_deg, c.elevation_deg))

    def as_dict(self) -> dict[str, Any]:
        return {
            "ready": self.ready,
            "days": round(self.days, 1),
            "basis": self.basis,
            "global_factor": round(self.global_factor, 3),
            "global_samples": self.global_samples,
            "energy_bias_pct": self.energy_bias_pct,
            "measured_kwh": round(self.measured_kwh, 2),
            "modelled_kwh": round(self.modelled_kwh, 2),
            "samples_total": self.samples_total,
            "samples_clear": self.samples_clear,
            "samples_curtailed": self.samples_curtailed,
            "cells": [
                {"azimuth_deg": (a + 0.5) * AZ_STEP, "elevation_deg": (e + 0.5) * EL_STEP,
                 "factor": round(k, 3), "samples": n, "trusted": self._trusted(k, n)}
                for (a, e), (k, n) in sorted(self.cells.items())
            ],
            "shade": [c.__dict__ for c in self.shade_cells()],
            "verdict": self.verdict(),
        }

    def verdict(self) -> str:
        """Один рядок людською мовою — що саме виміряно на цьому даху."""
        if not self.ready:
            return ("Даних для підгонки ще мало. Поки система користується самою моделлю "
                    "без поправок.")
        bias = self.energy_bias_pct
        parts: list[str] = []
        if bias is not None and abs(bias) >= 5:
            parts.append(f"модель {'занижує' if bias > 0 else 'завищує'} генерацію на {abs(bias):.0f} %")
        else:
            parts.append("модель збігається з фактом у межах 5 %")
        shade = self.shade_cells()
        if shade:
            az = sorted({round(c.azimuth_deg) for c in shade})
            el = max(c.elevation_deg for c in shade)
            parts.append(f"видно затінення на азимуті {min(az):.0f}–{max(az):.0f}° "
                         f"при висоті Сонця до {el:.0f}°")
        if self.global_factor > 1.15:
            parts.append("масив дає більше, ніж нерухомий під заданим кутом — схоже на поворотну систему")
        return "; ".join(parts) + "."


def _resample(rows: list[dict], column: str, how: str = "mean") -> pd.Series:
    if not rows:
        return pd.Series(dtype="float64")
    frame = pd.DataFrame(rows)
    frame["ts"] = pd.to_datetime(frame["ts"])
    series = frame.set_index("ts")[column].astype("float64")
    return getattr(series.resample(f"{STEP_MINUTES}min"), how)()


def fit(
    pv_rows: list[dict],
    weather_rows: list[dict],
    site: SiteConfig,
    pv: PVConfig,
    mppt_efficiency: float,
) -> PvCorrection:
    """Будує поправку з телеметрії та збереженої погоди."""
    # Без панелей підгонці нема що підганяти: телеметрія віддає чесний нуль, і
    # модель на його тлі виглядала б завищеною в нескінченність. Поправка 0
    # потім помножила б і довідкову криву потенціалу — тобто сторінка «Сонце»
    # перестала б показувати те, для чого вона й потрібна до встановлення.
    if not pv.installed or not pv_rows or not weather_rows or pv.peak_power_kw <= 0:
        return PvCorrection()

    measured = _resample(pv_rows, "pv_w") / 1000
    soc = _resample(pv_rows, "soc", "max")
    ghi = _resample(weather_rows, "ghi")
    temp = _resample(weather_rows, "temp_air")

    index = measured.index.intersection(ghi.index)
    if len(index) < MIN_SAMPLES_DOWN:
        return PvCorrection()

    measured = measured.reindex(index)
    soc = soc.reindex(index)
    ghi = ghi.reindex(index).interpolate(limit=2)
    temp = temp.reindex(index).interpolate(limit=2).ffill().bfill()

    modelled = pv_dc_from_ghi(index, ghi.to_numpy(), temp.to_numpy(), site, pv, mppt_efficiency)
    clear = clear_sky_ghi(index, site)
    kt = np.where(clear.to_numpy() > 20, ghi.to_numpy() / np.maximum(clear.to_numpy(), 1e-6), np.nan)

    floor = MIN_MODELLED_FRACTION * pv.peak_power_kw
    usable = (modelled.to_numpy() >= floor) & np.isfinite(measured.to_numpy())
    curtailed = usable & (soc.to_numpy() >= CURTAIL_SOC_PCT)
    usable &= ~curtailed

    days = (index[-1] - index[0]).total_seconds() / 86400 if len(index) > 1 else 0.0
    step_h = STEP_MINUTES / 60
    energy_mask = usable
    totals = {
        "measured_kwh": float(measured.to_numpy()[energy_mask].sum() * step_h),
        "modelled_kwh": float(modelled.to_numpy()[energy_mask].sum() * step_h),
    }
    if not usable.any():
        # `samples_total` усюди означає одне — скільки проб придатні до підгонки.
        return PvCorrection(days=days, samples_total=0,
                            samples_curtailed=int(curtailed.sum()),
                            basis="усі проби відкинуто", **totals)

    ratio = measured.to_numpy()[usable] / modelled.to_numpy()[usable]
    sun = sun_position(index, site)
    az = sun["azimuth"].to_numpy()[usable]
    el = sun["elevation"].to_numpy()[usable]
    is_clear = np.nan_to_num(kt[usable], nan=0.0) >= CLEAR_KT

    # Геометрію вчимо лише на ясних пробах: інакше в комірку неба потрапить
    # хмара, яка до даху не має стосунку.
    cells: dict[tuple[int, int], tuple[float, int]] = {}
    if is_clear.any():
        keys = list(zip((az[is_clear] // AZ_STEP).astype(int), (el[is_clear] // EL_STEP).astype(int)))
        clear_ratio = ratio[is_clear]
        buckets: dict[tuple[int, int], list[float]] = {}
        for key, value in zip(keys, clear_ratio):
            buckets.setdefault(key, []).append(float(value))
        cells = {k: (float(np.median(v)), len(v)) for k, v in buckets.items()}

    if int(is_clear.sum()) >= MIN_GLOBAL_CLEAR:
        global_factor, global_samples, basis = float(np.median(ratio[is_clear])), int(is_clear.sum()), "ясне небо"
    else:
        global_factor, global_samples, basis = float(np.median(ratio)), int(usable.sum()), "усі проби (ясних ще мало)"

    return PvCorrection(
        cells=cells,
        global_factor=global_factor,
        global_samples=global_samples,
        basis=basis,
        days=days,
        samples_total=int(usable.sum()),
        samples_clear=int(is_clear.sum()),
        samples_curtailed=int(curtailed.sum()),
        **totals,
    )
