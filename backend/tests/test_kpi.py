import numpy as np
import pandas as pd

from hems.config import load_config
from hems.experiments.kpi import Kpi, evaluate, oracle_share_pct, savings_pct, verdict
from hems.twin.simulator import SimulationResult


def _log(grid_ok: list[bool], unserved: list[float], discharge: list[float]) -> pd.DataFrame:
    n = len(grid_ok)
    idx = pd.date_range("2026-12-01", periods=n, freq="15min", tz="Europe/Kyiv")
    return pd.DataFrame({
        "grid_ok": grid_ok, "unserved_kw": unserved, "battery_discharge_kw": discharge,
        "grid_import_kw": np.zeros(n), "price": np.full(n, 4.32),
        "soc_pct": np.full(n, 80.0),
    }, index=idx)


def _kpi(log: pd.DataFrame) -> Kpi:
    return evaluate(SimulationResult("тест", log, register_writes=0, rejected_commands=0), load_config())


def test_outage_coverage_counts_separate_events():
    """Два відключення, друге пережите з недопостачанням."""
    k = _kpi(_log(
        grid_ok=[True, False, False, True, False, False, True],
        unserved=[0, 0, 0, 0, 0, 0.4, 0],
        discharge=[0, 1, 1, 0, 1, 1, 0],
    ))
    assert k.outages == 2 and k.outages_covered == 1 and k.coverage_pct == 50.0


def test_full_coverage_when_nothing_unserved():
    k = _kpi(_log([True, False, False, True], [0, 0, 0, 0], [0, 1, 1, 0]))
    assert k.outages == 1 and k.coverage_pct == 100.0


def test_no_outages_counts_as_full_coverage():
    assert _kpi(_log([True] * 4, [0] * 4, [0] * 4)).coverage_pct == 100.0


def test_degradation_is_part_of_total_cost():
    """Знос АКБ входить у витрати: інакше стратегія, що її вбиває, виглядає вигідною."""
    cfg = load_config()
    log = _log([True] * 96, [0] * 96, [cfg.battery.capacity_kwh / (96 * cfg.control.dt_h)] * 96)
    k = _kpi(log)
    assert k.cycles == 1.0
    assert k.degradation_uah == round(cfg.battery.cycle_cost_uah)
    assert k.total_cost_uah == k.energy_cost_uah + k.degradation_uah


def test_verdict_follows_plan_thresholds():
    base = _kpi(_log([True] * 4, [0] * 4, [0] * 4))
    base = Kpi(**{**base.as_dict(), "total_cost_uah": 1000})
    good = Kpi(**{**base.as_dict(), "total_cost_uah": 800, "coverage_pct": 96.0,
                  "soc_violations": 0, "cycles_per_day_max": 0.8})
    assert all(verdict(good, base).values())
    assert savings_pct(good, base) == 20.0

    weak = Kpi(**{**good.as_dict(), "coverage_pct": 90.0, "cycles_per_day_max": 1.4})
    v = verdict(weak, base)
    assert v["KPI-1 витрати нижчі на ≥15 %"]
    assert not v["KPI-2 покрито ≥95 % відключень"] and not v["KPI-3 межі АКБ дотримані"]


def test_oracle_share_measures_distance_to_ideal():
    base = Kpi(**{**_kpi(_log([True], [0], [0])).as_dict(), "total_cost_uah": 1000})
    oracle = Kpi(**{**base.as_dict(), "total_cost_uah": 600})
    mid = Kpi(**{**base.as_dict(), "total_cost_uah": 700})
    assert oracle_share_pct(mid, base, oracle) == 75.0
    assert oracle_share_pct(mid, base, base) is None
