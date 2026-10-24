"""Критерії успіху з плану роботи, пораховані з журналу симуляції.

KPI 1 — сукупні витрати: електроенергія плюс знос АКБ. Без зносу порівняння
нечесне: стратегія, що ганяє батарею вдвічі більше, виглядала б вигіднішою.
KPI 2 — частка відключень, які система пережила без недопостачання.
KPI 3 — дотримання меж АКБ: не нижче відсічки і не більше циклу на добу.
"""

from __future__ import annotations

from dataclasses import dataclass, asdict
from typing import Any

import numpy as np
import pandas as pd

from hems.config import Config
from hems.twin.simulator import SimulationResult

SOC_TOLERANCE_PCT = 0.5  # допуск на похибку кроку інтегрування


@dataclass(frozen=True)
class Kpi:
    strategy: str
    days: float
    grid_kwh: float
    energy_cost_uah: float
    degradation_uah: float
    total_cost_uah: float
    unserved_kwh: float
    outages: int
    outages_covered: int
    coverage_pct: float
    cycles: float
    cycles_per_day_max: float
    soc_min_pct: float
    soc_violations: int
    register_writes: int

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def _outage_coverage(log: pd.DataFrame) -> tuple[int, int]:
    """Скільки відключень було і скільки з них пережито без недопостачання."""
    off = ~log["grid_ok"].to_numpy(dtype=bool)
    if not off.any():
        return 0, 0
    # Межі суцільних проміжків без мережі
    edges = np.diff(np.concatenate(([0], off.view(np.int8), [0])))
    starts = np.flatnonzero(edges == 1)
    ends = np.flatnonzero(edges == -1)
    unserved = log["unserved_kw"].to_numpy()
    covered = sum(1 for a, b in zip(starts, ends) if unserved[a:b].max(initial=0.0) <= 0)
    return len(starts), covered


def evaluate(result: SimulationResult, cfg: Config) -> Kpi:
    log, dt = result.log, cfg.control.dt_h
    days = len(log) * dt / 24

    energy_cost = float((log["grid_import_kw"] * log["price"] * dt).sum())
    discharged_kwh = float(log["battery_discharge_kw"].sum() * dt)
    cycles = discharged_kwh / cfg.battery.capacity_kwh
    degradation = cycles * cfg.battery.cycle_cost_uah

    per_day = (log["battery_discharge_kw"] * dt).groupby(log.index.date).sum() / cfg.battery.capacity_kwh
    outages, covered = _outage_coverage(log)

    return Kpi(
        strategy=result.strategy,
        days=round(days, 1),
        grid_kwh=round(float(log["grid_import_kw"].sum() * dt), 1),
        energy_cost_uah=round(energy_cost),
        degradation_uah=round(degradation),
        total_cost_uah=round(energy_cost + degradation),
        unserved_kwh=round(float(log["unserved_kw"].sum() * dt), 3),
        outages=outages,
        outages_covered=covered,
        coverage_pct=round(100 * covered / outages, 1) if outages else 100.0,
        cycles=round(cycles, 2),
        cycles_per_day_max=round(float(per_day.max()) if len(per_day) else 0.0, 2),
        soc_min_pct=round(float(log["soc_pct"].min()), 1),
        soc_violations=int((log["soc_pct"] < cfg.battery.soc_cutoff_pct - SOC_TOLERANCE_PCT).sum()),
        register_writes=result.register_writes,
    )


def savings_pct(kpi: Kpi, baseline: Kpi) -> float:
    """Економія сукупних витрат проти базової стратегії, %."""
    if baseline.total_cost_uah <= 0:
        return 0.0
    return round(100 * (baseline.total_cost_uah - kpi.total_cost_uah) / baseline.total_cost_uah, 1)


def oracle_share_pct(kpi: Kpi, baseline: Kpi, oracle: Kpi) -> float | None:
    """Яку частку досяжної економії взяла стратегія (100 % — рівень ідеального прогнозу)."""
    best = baseline.total_cost_uah - oracle.total_cost_uah
    if best <= 0:
        return None
    return round(100 * (baseline.total_cost_uah - kpi.total_cost_uah) / best, 1)


def verdict(kpi: Kpi, baseline: Kpi) -> dict[str, bool]:
    """Чи виконані KPI 1–3 у тому формулюванні, що в плані роботи."""
    return {
        "KPI-1 витрати нижчі на ≥15 %": savings_pct(kpi, baseline) >= 15,
        "KPI-2 покрито ≥95 % відключень": kpi.coverage_pct >= 95,
        "KPI-3 межі АКБ дотримані": kpi.soc_violations == 0 and kpi.cycles_per_day_max <= 1.0,
    }
