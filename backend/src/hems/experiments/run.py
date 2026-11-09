"""Прогін стратегій на сценарії та порівняння за KPI.

    uv run hems-experiment --days 30 --start 2026-12-01
    uv run hems-experiment --days 90 --tariff two_zone --pv
    uv run hems-experiment --days 90 --tariff dynamic --json results/zima-dynamic.json
"""

from __future__ import annotations

import argparse
import json
import os
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

from hems.config import Config, load_config
from hems.experiments.kpi import Kpi, evaluate, oracle_share_pct, savings_pct, verdict
from hems.strategies.base import Strategy
from hems.strategies.baseline import NightChargeStrategy, ReserveOnlyStrategy
from hems.strategies.mpc import MpcStrategy, OracleStrategy
from hems.twin.scenario import Scenario, build_synthetic_scenario
from hems.twin.simulator import simulate

# Oracle стоїть останнім: він не реалізовний і потрібен лише як верхня межа.
STRATEGIES: dict[str, Callable[[Config, Scenario], Strategy]] = {
    "B0": lambda cfg, sc: ReserveOnlyStrategy(cfg),
    "B1": lambda cfg, sc: NightChargeStrategy(cfg),
    "MPC": lambda cfg, sc: MpcStrategy(cfg, sc),
    "Oracle": lambda cfg, sc: OracleStrategy(cfg, sc),
}

ORACLE_SHARE_TARGET_PCT = 75.0  # KPI 1: яку частку досяжної економії має взяти агент
COMMAND_BUDGET_S = 5.0  # KPI 5: від зміни стану до записаної в інвертор команди


@dataclass
class Row:
    """KPI стратегії разом із показниками самого обчислення (для KPI 5)."""

    key: str
    kpi: Kpi
    replans: int = 0
    solve_p95_s: float = 0.0
    solve_max_s: float = 0.0
    reasons: dict[str, int] = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {
            "key": self.key,
            "replans": self.replans,
            "solve_p95_s": round(self.solve_p95_s, 3),
            "solve_max_s": round(self.solve_max_s, 3),
            "replan_reasons": self.reasons,
            **self.kpi.as_dict(),
        }


def run(cfg: Config, start: str, days: int, seed: int = 42, only: list[str] | None = None) -> list[Row]:
    scenario = build_synthetic_scenario(cfg, start, days=days, seed=seed)
    rows = []
    for key in only or list(STRATEGIES):
        strategy = STRATEGIES[key](cfg, scenario)
        result = simulate(scenario, strategy, cfg)
        row = Row(key=key, kpi=evaluate(result, cfg), reasons=dict(getattr(strategy, "replan_reasons", {})))
        if result.solve_times_s:
            t = np.asarray(result.solve_times_s)
            row.replans = len(t)
            row.solve_p95_s = float(np.percentile(t, 95))
            row.solve_max_s = float(t.max())
        rows.append(row)
    return rows


def _table(rows: list[Row], baseline: Kpi) -> str:
    head = (f"{'стратегія':24} {'грн':>7} {'знос':>6} {'разом':>7} {'економія':>9} "
            f"{'мережа':>8} {'недопост.':>10} {'відключення':>12} {'циклів/добу':>12} {'SOC мін':>8}")
    lines = [head, "-" * len(head)]
    for r in rows:
        k = r.kpi
        lines.append(
            f"{k.strategy:24} {k.energy_cost_uah:7.0f} {k.degradation_uah:6.0f} {k.total_cost_uah:7.0f} "
            f"{savings_pct(k, baseline):8.1f}% {k.grid_kwh:8.1f} {k.unserved_kwh:10.2f} "
            f"{k.outages_covered:5}/{k.outages:<6} {k.cycles_per_day_max:12.2f} {k.soc_min_pct:7.1f}%"
        )
    return "\n".join(lines)


def _planning_table(rows: list[Row]) -> str:
    lines = [f"{'стратегія':24} {'перепланувань':>14} {'p95 розв.':>10} {'макс':>7}   причини"]
    for r in rows:
        if not r.replans:
            continue
        lines.append(f"{r.kpi.strategy:24} {r.replans:14} {r.solve_p95_s:9.2f}с {r.solve_max_s:6.2f}с   "
                     + ", ".join(f"{k}: {v}" for k, v in sorted(r.reasons.items(), key=lambda kv: -kv[1])))
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> None:
    p = argparse.ArgumentParser(description="Порівняння стратегій керування за KPI.")
    p.add_argument("--start", default="2026-12-01", help="початок періоду оцінювання")
    p.add_argument("--days", type=int, default=30)
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--tariff", choices=["flat", "two_zone", "three_zone", "dynamic"])
    p.add_argument("--pv", action="store_true", help="змоделювати сонячну станцію (на пілоті її немає)")
    p.add_argument("--no-outages", action="store_true",
                   help="мережа без відключень: ізолює тарифний арбітраж від готовності до відключення")
    p.add_argument("--battery-kwh", type=float,
                   help="інша ємність АКБ; ціна й струми масштабуються, щоб грн/кВт·год зносу не змінювалась")
    p.add_argument("--reserve-pct", type=float,
                   help="недоторканий резерв SOC; він тримається заради відключень, тож без них його знижують")
    p.add_argument("--only", nargs="+", choices=list(STRATEGIES), help="прогнати лише ці стратегії")
    p.add_argument("--json", type=Path, help="записати результати у файл для подальших таблиць")
    args = p.parse_args(argv)

    cfg = load_config()
    if args.tariff:
        cfg.tariff.kind = args.tariff
    if args.pv:
        cfg.pv.installed = True
    if args.no_outages:
        # Питання «чи корисна система, коли відключень немає» вимагає сценарію,
        # де їх справді немає: інакше економія й готовність змішані в одному числі.
        cfg.outages.winter_day_probability = 0.0
        cfg.outages.summer_day_probability = 0.0
        cfg.outages.emergency_per_week = 0.0
    if args.reserve_pct is not None:
        cfg.control.reserve_soc_pct = args.reserve_pct
    if args.battery_kwh:
        # Ємність без масштабування ціни зробила б велику батарею дешевшою на
        # кВт·год зносу, і виграш від арбітражу вийшов би завищеним.
        k = args.battery_kwh / cfg.battery.capacity_kwh
        cfg.battery.capacity_kwh = args.battery_kwh
        cfg.battery.price_uah *= k
        cfg.battery.max_charge_current_a *= k
        cfg.battery.max_discharge_current_a *= k

    pv_note = f"СЕС {cfg.pv.peak_power_kw} кВт" if cfg.pv.installed else "без СЕС"
    grid_note = "мережа без відключень" if args.no_outages else "з відключеннями"
    header = (f"Сценарій: {args.days} діб від {args.start}, тариф {cfg.tariff.kind}, {pv_note}, "
              f"{grid_note}, АКБ {cfg.battery.capacity_kwh:.2f} кВт·год, "
              f"резерв {cfg.control.reserve_soc_pct:.0f} %, відсічка {cfg.battery.soc_cutoff_pct:.0f} %")
    print(header, flush=True)

    # Час розв'язку (KPI 5) залежить від завантаження машини, тож прогін сам
    # записує, на чому його зробили: p95, знятий під кількома паралельними
    # прогонами, порівнювати з бюджетом команди не можна.
    host = {"cpus": os.cpu_count(), "load1_before": round(os.getloadavg()[0], 2),
            "solver_time_limit_s": cfg.control.solver_time_limit_s}
    rows = run(cfg, args.start, args.days, args.seed, args.only)
    host["load1_after"] = round(os.getloadavg()[0], 2)
    baseline = rows[0].kpi
    oracle = next((r.kpi for r in rows if r.key == "Oracle"), None)

    print()
    print(_table(rows, baseline))
    planning = _planning_table(rows)
    if planning.count("\n"):
        print("\nПланування:")
        print(planning)

    print(f"\nПеревірка KPI (базова — «{baseline.strategy}»):")
    checks: dict[str, dict[str, bool]] = {}
    for r in rows[1:]:
        k = r.kpi
        print(f"  {k.strategy}")
        result = dict(verdict(k, baseline, cfg))
        if oracle is not None and k is not oracle:
            share = oracle_share_pct(k, baseline, oracle)
            if share is not None:
                result[f"KPI-1 взято ≥75 % досяжної економії ({share:.0f} %)"] = share >= ORACLE_SHARE_TARGET_PCT
        if r.replans:
            result[f"KPI-5 команда за ≤{COMMAND_BUDGET_S:.0f} с (p95 {r.solve_p95_s:.2f} с)"] = (
                r.solve_p95_s <= COMMAND_BUDGET_S)
        for name, ok in result.items():
            print(f"    {'✓' if ok else '✗'} {name}")
        checks[r.key] = result

    if args.json:
        args.json.parent.mkdir(parents=True, exist_ok=True)
        args.json.write_text(json.dumps({
            "scenario": {
                "start": args.start, "days": args.days, "seed": args.seed,
                "tariff": cfg.tariff.kind, "pv_installed": cfg.pv.installed,
                "pv_peak_kw": cfg.pv.peak_power_kw if cfg.pv.installed else 0.0,
                "reserve_soc_pct": cfg.control.reserve_soc_pct,
                "horizon_hours": cfg.control.horizon_hours,
                "replan_minutes": cfg.control.replan_minutes,
            },
            "host": host,
            "rows": [r.as_dict() for r in rows],
            "checks": checks,
        }, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"\nРезультати записано: {args.json}")


if __name__ == "__main__":
    main()
