"""Покрокова симуляція роботи системи під керуванням обраної стратегії."""

from __future__ import annotations

from dataclasses import dataclass, field

import pandas as pd

from hems.config import Config
from hems.control.safety import SafetyEnvelope
from hems.devices.growatt_spf import Holding
from hems.strategies.base import DecisionContext, Strategy
from hems.twin.inverter import SPFInverterModel
from hems.twin.scenario import Scenario

_LOG_FIELDS = (
    "pv_to_load_kw",
    "pv_to_battery_kw",
    "pv_curtailed_kw",
    "battery_discharge_kw",
    "grid_charge_kw",
    "grid_to_load_kw",
    "grid_to_battery_kw",
    "unserved_kw",
    "soc_kwh",
)


@dataclass
class SimulationResult:
    strategy: str
    log: pd.DataFrame
    register_writes: int
    rejected_commands: int
    solve_times_s: list[float] = field(default_factory=list)


def simulate(scenario: Scenario, strategy: Strategy, cfg: Config, soc0_pct: float | None = None) -> SimulationResult:
    dt_h = cfg.control.dt_h
    model = SPFInverterModel(cfg.inverter, cfg.battery, soc0_pct if soc0_pct is not None else cfg.control.initial_soc_pct)
    safety = SafetyEnvelope.from_config(cfg)
    strategy.reset()

    rows: dict[str, list] = {name: [] for name in (*_LOG_FIELDS, "pv_kw", "load_kw", "grid_ok", "price", "source",
                                                   "output_priority", "charger_priority", "ac_charge_current_a")}
    registers: dict[Holding, int] = {}
    writes = rejected = 0
    previous = None
    discharged_today_kwh = 0.0
    today = scenario.index[scenario.sim_start].date()

    for pos in range(scenario.sim_start, scenario.sim_start + scenario.sim_steps):
        grid_ok = bool(scenario.grid_ok[pos])
        # Під час відключення домогосподарство обмежується критичним навантаженням.
        load = float(scenario.load_ac_kw.iat[pos]) if grid_ok else scenario.critical_load_kw
        pv = float(scenario.pv_dc_kw.iat[pos])
        if scenario.index[pos].date() != today:
            today, discharged_today_kwh = scenario.index[pos].date(), 0.0
        ctx = DecisionContext(
            now=scenario.index[pos],
            pos=pos,
            soc_kwh=model.soc_kwh,
            soc_pct=model.soc_pct,
            grid_ok=grid_ok,
            previous=previous,
            discharged_today_kwh=discharged_today_kwh,
        )
        cmd, issues = safety.enforce(strategy.decide(ctx))
        rejected += len(issues)
        changed = cmd.changed_registers(registers)
        writes += len(changed)
        registers.update(changed)

        r = model.step(cmd, pv, load, grid_ok, dt_h)
        discharged_today_kwh += r.battery_discharge_kw * dt_h
        for name in _LOG_FIELDS:
            rows[name].append(getattr(r, name))
        rows["pv_kw"].append(pv)
        rows["load_kw"].append(load)
        rows["grid_ok"].append(grid_ok)
        rows["price"].append(float(scenario.prices.iat[pos]))
        rows["source"].append(str(r.source))
        rows["output_priority"].append(cmd.output_priority.name)
        rows["charger_priority"].append(cmd.charger_priority.name)
        rows["ac_charge_current_a"].append(cmd.ac_charge_current_a)
        previous = cmd

    log = pd.DataFrame(rows, index=scenario.sim_index)
    log["grid_import_kw"] = log["grid_to_load_kw"] + log["grid_to_battery_kw"]
    log["soc_pct"] = 100 * log["soc_kwh"] / cfg.battery.capacity_kwh
    return SimulationResult(
        strategy=strategy.name,
        log=log,
        register_writes=writes,
        rejected_commands=rejected,
        solve_times_s=list(getattr(strategy, "solve_times_s", [])),
    )
