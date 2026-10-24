"""Прогін стратегій на сценарії та порівняння за KPI.

    uv run hems-experiment --days 30 --start 2026-12-01
    uv run hems-experiment --days 90 --tariff two_zone --pv
"""

from __future__ import annotations

import argparse

from hems.config import Config, load_config
from hems.experiments.kpi import Kpi, evaluate, savings_pct, verdict
from hems.strategies.base import Strategy
from hems.strategies.baseline import NightChargeStrategy, ReserveOnlyStrategy
from hems.twin.scenario import build_synthetic_scenario
from hems.twin.simulator import simulate

STRATEGIES: dict[str, type[Strategy]] = {
    "B0": ReserveOnlyStrategy,
    "B1": NightChargeStrategy,
}


def run(cfg: Config, start: str, days: int, seed: int = 42) -> list[Kpi]:
    scenario = build_synthetic_scenario(cfg, start, days=days, seed=seed)
    return [evaluate(simulate(scenario, cls(cfg), cfg), cfg) for cls in STRATEGIES.values()]


def _table(rows: list[Kpi], baseline: Kpi) -> str:
    head = (f"{'стратегія':24} {'грн':>7} {'знос':>6} {'разом':>7} {'економія':>9} "
            f"{'мережа':>8} {'недопост.':>10} {'відключення':>12} {'циклів/добу':>12} {'SOC мін':>8}")
    lines = [head, "-" * len(head)]
    for k in rows:
        lines.append(
            f"{k.strategy:24} {k.energy_cost_uah:7.0f} {k.degradation_uah:6.0f} {k.total_cost_uah:7.0f} "
            f"{savings_pct(k, baseline):8.1f}% {k.grid_kwh:8.1f} {k.unserved_kwh:10.2f} "
            f"{k.outages_covered:5}/{k.outages:<6} {k.cycles_per_day_max:12.2f} {k.soc_min_pct:7.1f}%"
        )
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description="Порівняння стратегій керування за KPI.")
    p.add_argument("--start", default="2026-12-01", help="початок періоду оцінювання")
    p.add_argument("--days", type=int, default=30)
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--tariff", choices=["flat", "two_zone", "three_zone", "dynamic"])
    p.add_argument("--pv", action="store_true", help="змоделювати сонячну станцію (на пілоті її немає)")
    args = p.parse_args(argv)

    cfg = load_config()
    if args.tariff:
        cfg.tariff.kind = args.tariff
    if args.pv:
        cfg.pv.installed = True

    rows = run(cfg, args.start, args.days, args.seed)
    baseline = rows[0]
    pv_note = f"СЕС {cfg.pv.peak_power_kw} кВт" if cfg.pv.installed else "без СЕС"
    print(f"Сценарій: {args.days} діб від {args.start}, тариф {cfg.tariff.kind}, {pv_note}, "
          f"резерв {cfg.control.reserve_soc_pct:.0f} %, відсічка {cfg.battery.soc_cutoff_pct:.0f} %\n")
    print(_table(rows, baseline))

    print(f"\nПеревірка KPI (базова — «{baseline.strategy}»):")
    for k in rows[1:]:
        print(f"  {k.strategy}")
        for name, ok in verdict(k, baseline).items():
            print(f"    {'✓' if ok else '✗'} {name}")


if __name__ == "__main__":
    main()
