import pandas as pd

from hems.config import load_config
from hems.strategies.baseline import NightChargeStrategy, ReserveOnlyStrategy
from hems.twin.load import synthetic_load
from hems.twin.scenario import build_synthetic_scenario
from hems.twin.simulator import simulate


def test_synthetic_load_builds_on_current_pandas():
    """Події приладів мають лягати на сітку індексу, а не між його вузлами."""
    index = pd.date_range("2026-12-01", periods=96 * 3, freq="15min", tz="Europe/Kyiv")
    load = synthetic_load(index, daily_energy_kwh=10.0, seed=1)
    assert len(load) == len(index)
    assert load.min() > 0 and load.max() < 10


def test_night_window_crosses_midnight():
    cfg = load_config()
    s = NightChargeStrategy(cfg)
    assert s.is_night(23) and s.is_night(2) and s.is_night(6)
    assert not s.is_night(12) and not s.is_night(22)


def test_baselines_run_end_to_end():
    cfg = load_config()
    sc = build_synthetic_scenario(cfg, "2026-12-01", days=2)
    for strategy in (ReserveOnlyStrategy(cfg), NightChargeStrategy(cfg)):
        r = simulate(sc, strategy, cfg)
        assert len(r.log) == sc.sim_steps
        assert r.log["soc_pct"].min() >= cfg.battery.soc_cutoff_pct - 1
        assert r.log["unserved_kw"].min() >= 0


def test_scenario_has_no_pv_when_panels_are_not_installed():
    """Пілот без панелей: двійник не має вигадувати генерацію."""
    cfg = load_config()
    assert cfg.pv.installed is False
    sc = build_synthetic_scenario(cfg, "2026-12-01", days=2)
    assert sc.pv_dc_kw.sum() == 0

    cfg.pv.installed = True
    assert build_synthetic_scenario(cfg, "2026-06-01", days=2).pv_dc_kw.sum() > 0
