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
    cfg = load_config()
    base = _kpi(_log([True] * 4, [0] * 4, [0] * 4))
    base = Kpi(**{**base.as_dict(), "total_cost_uah": 1000})
    good = Kpi(**{**base.as_dict(), "total_cost_uah": 800, "coverage_pct": 96.0,
                  "soc_violations": 0, "cycles_per_day_max": 0.8})
    assert all(verdict(good, base, cfg).values())
    assert savings_pct(good, base) == 20.0

    weak = Kpi(**{**good.as_dict(), "coverage_pct": 90.0,
                  "cycles_per_day_max": 1.4, "cycles_per_day_max_on_grid": 1.4})
    v = verdict(weak, base, cfg)
    assert v["KPI-1 витрати нижчі на ≥15 %"]
    assert not v["KPI-2 покрито ≥95 % відключень"] and not v["KPI-3 межі АКБ дотримані"]


def test_cycling_through_an_outage_is_not_a_violation():
    """Доба з довгим відключенням вимагає більше за один цикл — і це не порушення.

    KPI-3 обмежує один цикл на добу, KPI-2 вимагає пережити ≥95 % відключень.
    На пілоті трапилася доба з 16.5 години без мережі: план віддав 1.18 цикла,
    з них **нуль** під мережею — усе пішло на живлення дому. Міряючи сумарний
    розряд, критерій оголосив би порушенням саме те, заради чого батарею й
    купили. Тому межа стосується лише розряду, коли мережа є.
    """
    cfg = load_config()
    steps = 96
    # Доба: 66 кроків (16.5 год) без мережі, розряд лише в цей час.
    grid = [i >= 66 for i in range(steps)]
    kw = cfg.battery.capacity_kwh * 1.18 / (66 * cfg.control.dt_h)
    k = _kpi(_log(grid, [0.0] * steps, [0.0 if ok else kw for ok in grid]))

    assert k.cycles_per_day_max > cfg.control.max_cycles_per_day
    assert k.cycles_per_day_max_on_grid == 0.0
    assert k.cycles_per_day_max_in_outage == k.cycles_per_day_max

    base = Kpi(**{**k.as_dict(), "total_cost_uah": 1000})
    assert verdict(k, base, cfg)["KPI-3 межі АКБ дотримані"]


def test_oracle_share_measures_distance_to_ideal():
    base = Kpi(**{**_kpi(_log([True], [0], [0])).as_dict(), "total_cost_uah": 1000})
    oracle = Kpi(**{**base.as_dict(), "total_cost_uah": 600})
    mid = Kpi(**{**base.as_dict(), "total_cost_uah": 700})
    assert oracle_share_pct(mid, base, oracle) == 75.0
    assert oracle_share_pct(mid, base, base) is None
