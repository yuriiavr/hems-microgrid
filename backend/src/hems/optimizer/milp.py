"""MILP-планувальник режимів off-grid інвертора на ковзному горизонті.

На кожному кроці t обирається один режим інвертора (SBU / UTI / SOL) і
потужність заряду АКБ від мережі. Мінімізуються: оплата електроенергії,
вартість зносу АКБ, штраф за недопостачання, штраф за перемикання режимів
(кожне перемикання — запис у пам'ять інвертора) і нестача резерву SOC.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass

import numpy as np
import pandas as pd
import pulp

from hems.config import Config
from hems.control.commands import InverterCommand
from hems.devices.growatt_spf import ChargerPriority, OutputPriority

MODES = (OutputPriority.SBU, OutputPriority.UTI, OutputPriority.SOL)
_MIN_GRID_CHARGE_KW = 0.05
_CURRENT_STEP_A = 5  # квантування струму заряду, щоб не перезаписувати регістр щокроку


@dataclass
class PlanInputs:
    index: pd.DatetimeIndex
    pv_dc_kw: np.ndarray
    load_ac_kw: np.ndarray
    price: np.ndarray
    grid_ok: np.ndarray
    soc0_kwh: float
    prev_mode: OutputPriority | None = None


@dataclass
class Plan:
    index: pd.DatetimeIndex
    modes: list[OutputPriority]
    grid_charge_ac_kw: np.ndarray
    soc_kwh: np.ndarray  # довжина T+1: SOC на початку кожного кроку і в кінці горизонту
    objective: float
    status: str
    solve_time_s: float
    cfg: Config

    def command_at(self, k: int) -> InverterCommand:
        """Перетворює k-й крок плану на налаштування інвертора."""
        bat, inv, ctl = self.cfg.battery, self.cfg.inverter, self.cfg.control
        reserve = int(ctl.reserve_soc_pct)
        mode = self.modes[k]
        if mode == OutputPriority.SBU:
            # Якщо план свідомо йде нижче резерву (перед відключенням), знижуємо поріг переходу на мережу.
            planned_pct = 100 * self.soc_kwh[k + 1] / bat.capacity_kwh
            to_uti = reserve if planned_pct >= reserve else max(int(bat.soc_cutoff_pct), 5 * math.floor((planned_pct - 1) / 5))
            return InverterCommand(OutputPriority.SBU, ChargerPriority.OSO, 0, to_uti, min(100, to_uti + 10))
        charge_dc = self.grid_charge_ac_kw[k] * inv.charger_efficiency
        if charge_dc > _MIN_GRID_CHARGE_KW:
            amps = _CURRENT_STEP_A * math.ceil(charge_dc * 1000 / bat.nominal_voltage_v / _CURRENT_STEP_A)
            return InverterCommand(mode, ChargerPriority.SNU, amps, reserve, min(100, reserve + 10))
        return InverterCommand(mode, ChargerPriority.OSO, 0, reserve, min(100, reserve + 10))


def _solver(time_limit_s: float) -> pulp.LpSolver:
    highs = pulp.HiGHS(msg=False, timeLimit=time_limit_s)
    if highs.available():
        return highs
    return pulp.PULP_CBC_CMD(msg=False, timeLimit=time_limit_s)


def fallback_plan(inp: PlanInputs, cfg: Config, status: str) -> Plan:
    """Безпечний план на випадок збою розв'язувача: штатний SBU."""
    T = len(inp.index)
    return Plan(inp.index, [OutputPriority.SBU] * T, np.zeros(T), np.full(T + 1, inp.soc0_kwh), math.nan, status, 0.0, cfg)


def solve_plan(inp: PlanInputs, cfg: Config) -> Plan:
    bat, inv, ctl = cfg.battery, cfg.inverter, cfg.control
    T = len(inp.index)
    dt = ctl.dt_h
    cap = bat.capacity_kwh
    e_min = cap * bat.soc_cutoff_pct / 100
    e_max = cap * bat.soc_max_pct / 100
    e_reserve = cap * ctl.reserve_soc_pct / 100
    soc0 = min(max(inp.soc0_kwh, e_min), e_max)
    ac_charge_dc_max = min(inv.max_ac_charge_current_a, bat.max_charge_current_a) * bat.nominal_voltage_v / 1000
    pv_cap = float(max(inp.pv_dc_kw.max(), 0.0)) + 1.0
    # Знос: вартість циклу на кожну кВт·год, віддану з комірок.
    wear = ctl.degradation_weight * bat.cycle_cost_uah / cap / bat.discharge_efficiency
    eta_inv, eta_chg = inv.inverter_efficiency, inv.charger_efficiency
    eta_c, eta_d = bat.charge_efficiency, bat.discharge_efficiency

    prob = pulp.LpProblem("hems_plan", pulp.LpMinimize)
    R = range(T)

    def nonneg(name: str, ub: float | None = None) -> list[pulp.LpVariable]:
        return [pulp.LpVariable(f"{name}_{t}", lowBound=0, upBound=ub) for t in R]

    pv_load, pv_bat, curt = nonneg("pvl"), nonneg("pvb"), nonneg("cur")
    dis = nonneg("dis", bat.max_discharge_kw)
    g_load, g_chg = nonneg("gl"), nonneg("gc")
    unserved, short, sw = nonneg("uns"), nonneg("short"), nonneg("sw")
    soc = [pulp.LpVariable(f"soc_{t}", lowBound=e_min, upBound=e_max) for t in range(T + 1)]
    m = {k: [pulp.LpVariable(f"m{k.name}_{t}", cat="Binary") for t in R] for k in MODES}

    prob += soc[0] == soc0
    cost = []
    for t in R:
        load = float(inp.load_ac_kw[t]) + inv.idle_power_kw
        grid_mode = m[OutputPriority.UTI][t] + m[OutputPriority.SOL][t]
        prob += pulp.lpSum(m[k][t] for k in MODES) == 1
        prob += pv_load[t] + pv_bat[t] + curt[t] == float(inp.pv_dc_kw[t])
        prob += eta_inv * (pv_load[t] + dis[t]) + g_load[t] + unserved[t] == load
        prob += eta_inv * (pv_load[t] + dis[t]) <= inv.rated_power_kw
        prob += pv_bat[t] + eta_chg * g_chg[t] <= bat.max_charge_kw
        prob += soc[t + 1] == soc[t] + dt * (eta_c * (pv_bat[t] + eta_chg * g_chg[t]) - dis[t] / eta_d)
        if inp.grid_ok[t]:
            prob += g_load[t] <= inv.grid_max_kw * grid_mode
            prob += g_load[t] + g_chg[t] <= inv.grid_max_kw
            prob += eta_chg * g_chg[t] <= ac_charge_dc_max * grid_mode
            prob += pv_load[t] <= pv_cap * (m[OutputPriority.SBU][t] + m[OutputPriority.SOL][t])
            prob += dis[t] <= bat.max_discharge_kw * m[OutputPriority.SBU][t]
            prob += soc[t + 1] + short[t] >= e_reserve
        else:  # відключення: інвертор автоматично працює від PV/АКБ
            prob += m[OutputPriority.SBU][t] == 1
            prob += g_load[t] == 0
            prob += g_chg[t] == 0
        for k in MODES:
            prev = (1 if inp.prev_mode == k else 0) if t == 0 else m[k][t - 1]
            if t > 0 or inp.prev_mode is not None:
                prob += sw[t] >= m[k][t] - prev
        cost += [
            dt * float(inp.price[t]) * (g_load[t] + g_chg[t]),
            dt * wear * dis[t],
            dt * ctl.unserved_penalty_uah_per_kwh * unserved[t],
            dt * ctl.reserve_penalty_uah_per_kwh_h * short[t],
            ctl.switch_cost_uah * sw[t],
        ]
    # Залишок енергії в АКБ наприкінці горизонту має цінність (щоб не «спустошувати» батарею).
    terminal_value = max(float(np.mean(inp.price)) * eta_inv - wear * eta_d, 0.0) * eta_d
    prob += pulp.lpSum(cost) - terminal_value * soc[T]

    t0 = time.perf_counter()
    prob.solve(_solver(ctl.solver_time_limit_s))
    elapsed = time.perf_counter() - t0
    status = pulp.LpStatus[prob.status]
    if soc[T].value() is None:
        return fallback_plan(inp, cfg, status)

    modes = [max(MODES, key=lambda k: m[k][t].value() or 0.0) for t in R]
    return Plan(
        index=inp.index,
        modes=modes,
        grid_charge_ac_kw=np.array([g_chg[t].value() or 0.0 for t in R]),
        soc_kwh=np.array([s.value() for s in soc]),
        objective=float(pulp.value(prob.objective)),
        status=status,
        solve_time_s=elapsed,
        cfg=cfg,
    )
