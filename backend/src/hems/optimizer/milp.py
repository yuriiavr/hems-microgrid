"""MILP-планувальник режимів off-grid інвертора на ковзному горизонті.

На кожному кроці t обирається один режим інвертора (SBU / UTI / SOL),
потужність заряду АКБ від мережі і стан гнучких навантажень. Мінімізуються:
оплата електроенергії, вартість зносу АКБ, штраф за недопостачання, штраф за
перемикання режимів (кожне перемикання — запис у пам'ять інвертора), нестача
резерву SOC і недоданa гнучким приладам енергія.
"""

from __future__ import annotations

import math
import time
from dataclasses import dataclass, field

import numpy as np
import pandas as pd
import pulp

from hems.config import Config
from hems.control.commands import InverterCommand
from hems.control.flexible import FlexibleLoad, deadline_position, remaining_kwh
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
    flex: list[FlexibleLoad] = field(default_factory=list)
    # Скільки кожен гнучкий прилад уже отримав за цю добу: без цього план
    # щоразу вимагав би повну добову потребу, скільки б уже не залив.
    flex_delivered_kwh: dict[str, float] = field(default_factory=dict)
    # Скільки вже віддано з АКБ за поточну добу. Добовий ліміт циклів міряється
    # по календарній добі, а горизонт починається її серединою: без цього
    # кожне перепланування отримувало б повний добовий бюджет заново.
    discharged_today_kwh: float = 0.0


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
    # Коли кожен гнучкий прилад має працювати: entity_id -> стан на кожен крок.
    flex_on: dict[str, list[bool]] = field(default_factory=dict)
    flex_missing_kwh: dict[str, float] = field(default_factory=dict)
    # Запланований розряд АКБ на кожен крок, кВт DC на клемах — те саме, що
    # KPI-3 міряє після прогону. Без нього добову межу циклів видно лише в
    # результаті симуляції, а не в самому плані.
    discharge_kw: np.ndarray = field(default_factory=lambda: np.zeros(0))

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


def _solver(time_limit_s: float, gap_rel: float, warm: bool = False) -> pulp.LpSolver:
    highs = pulp.HiGHS(msg=False, timeLimit=time_limit_s, gapRel=gap_rel, warmStart=warm)
    if highs.available():
        return highs
    return pulp.PULP_CBC_CMD(msg=False, timeLimit=time_limit_s, gapRel=gap_rel, warmStart=warm)


def fallback_plan(inp: PlanInputs, cfg: Config, status: str) -> Plan:
    """Безпечний план на випадок збою розв'язувача: штатний SBU."""
    T = len(inp.index)
    return Plan(inp.index, [OutputPriority.SBU] * T, np.zeros(T), np.full(T + 1, inp.soc0_kwh), math.nan, status, 0.0, cfg,
                flex_on={f.entity_id: [False] * T for f in inp.flex},
                flex_missing_kwh={f.entity_id: remaining_kwh(f, inp.flex_delivered_kwh.get(f.entity_id, 0.0))
                                  for f in inp.flex},
                discharge_kw=np.zeros(T))


def groupby_day(index: pd.DatetimeIndex) -> list[tuple[object, list[int]]]:
    """Номери кроків горизонту, розкладені по календарних добах."""
    days: dict[object, list[int]] = {}
    for t, ts in enumerate(index):
        days.setdefault(ts.date(), []).append(t)
    return list(days.items())


def _seed(var, value: float) -> None:
    """Початкове наближення для змінної, втиснуте в її ж межі."""
    v = round(float(value), 6)
    if var.upBound is not None:
        v = min(v, var.upBound)
    if var.lowBound is not None:
        v = max(v, var.lowBound)
    var.setInitialValue(v)


def _warm_start(warm: Plan, inp: PlanInputs, m, g_chg, soc) -> bool:
    """Підсовує розв'язувачу попередній план як початкове наближення.

    MPC перепланує щогодини, а горизонт зсувається лише на кілька кроків —
    попередній розв'язок майже готовий. Без цього HiGHS щоразу шукає з нуля,
    і на типовому стані це секунди замість десятків мілісекунд.

    Значення з минулого плану заводяться через `_seed`: підказка не має права
    вийти за межі змінної. Траєкторія заряду в плані — результат послідовного
    додавання, тож у верхній точці вона лежить на межі з похибкою в останньому
    розряді (5.120001 проти 5.12), і PuLP таку підказку відкидає винятком.
    """
    shift = int(warm.index.searchsorted(inp.index[0]))
    if shift < 0 or shift >= len(warm.index):
        return False
    T, W = len(inp.index), len(warm.modes)
    for t in range(T):
        src = min(shift + t, W - 1)  # хвіст горизонту добиваємо останнім відомим кроком
        for k in MODES:
            m[k][t].setInitialValue(1 if warm.modes[src] == k else 0)
        _seed(g_chg[t], warm.grid_charge_ac_kw[src])
    for t in range(T + 1):
        src = min(shift + t, len(warm.soc_kwh) - 1)
        _seed(soc[t], warm.soc_kwh[src])
    return True


def solve_plan(inp: PlanInputs, cfg: Config, warm: Plan | None = None) -> Plan:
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
        return [prob.add_variable(f"{name}_{t}", lowBound=0, upBound=ub) for t in R]

    pv_load, pv_bat, curt = nonneg("pvl"), nonneg("pvb"), nonneg("cur")
    dis = nonneg("dis", bat.max_discharge_kw)
    g_load, g_chg = nonneg("gl"), nonneg("gc")
    unserved, short, sw = nonneg("uns"), nonneg("short"), nonneg("sw")
    soc = [prob.add_variable(f"soc_{t}", lowBound=e_min, upBound=e_max) for t in range(T + 1)]
    m = {k: [prob.add_variable(f"m{k.name}_{t}", cat="Binary") for t in R] for k in MODES}

    # Гнучкі навантаження: на кожному дозволеному кроці прилад або працює, або
    # ні — тому бінарна змінна, а не частка кроку. План через Home Assistant
    # виконується реле «увімкнути/вимкнути», і обіцяти «40 % кроку» означало б
    # видати план, який нічим не виконати.
    flex_on: dict[str, dict[int, pulp.LpVariable]] = {}
    flex_miss: dict[str, pulp.LpVariable] = {}
    flex_starts: list[pulp.LpVariable] = []
    fixed_load = [float(inp.load_ac_kw[t]) + inv.idle_power_kw for t in R]
    for j, f in enumerate(inp.flex):
        need = remaining_kwh(f, inp.flex_delivered_kwh.get(f.entity_id, 0.0))
        if not f.enabled or need <= 0:
            continue
        until = deadline_position(inp.index, f.by_hour, ctl.step_minutes)
        allowed = []
        for t in range(min(until, T)):
            # Під час відключення гнучкі прилади не вмикаємо взагалі: заряд АКБ
            # тоді коштує не грошей, а світла в домі (KPI 2 проти KPI 1).
            if not inp.grid_ok[t]:
                continue
            # «Тільки з сонця» має сенс лише там, де надлишок узагалі можливий.
            if f.source == "sun_only" and eta_inv * float(inp.pv_dc_kw[t]) <= fixed_load[t]:
                continue
            allowed.append(t)
        if not allowed:
            continue
        on_j = {t: prob.add_variable(f"fx{j}_{t}", cat="Binary") for t in allowed}
        flex_on[f.entity_id] = on_j
        flex_miss[f.entity_id] = prob.add_variable(f"fxm{j}", lowBound=0, upBound=need)
        prob += dt * f.power_kw * pulp.lpSum(on_j.values()) + flex_miss[f.entity_id] >= need
        # Ввімкнення коштує: інакше рівноцінні кроки з надлишком розв'язувач
        # обирає як завгодно, і суцільне вікно розпадається на клацання.
        for t in allowed:
            start = prob.add_variable(f"fxs{j}_{t}", lowBound=0)
            prob += start >= on_j[t] - (on_j[t - 1] if (t - 1) in on_j else 0)
            flex_starts.append(start)

    prob += soc[0] == soc0
    cost = []
    for t in R:
        load = fixed_load[t]
        sun_at = [(f.power_kw, flex_on[f.entity_id][t]) for f in inp.flex
                  if f.source == "sun_only" and t in flex_on.get(f.entity_id, {})]
        any_at = [(f.power_kw, flex_on[f.entity_id][t]) for f in inp.flex
                  if f.source != "sun_only" and t in flex_on.get(f.entity_id, {})]
        sun_flex = pulp.lpSum(p * v for p, v in sun_at)
        any_flex = pulp.lpSum(p * v for p, v in any_at)
        grid_mode = m[OutputPriority.UTI][t] + m[OutputPriority.SOL][t]
        prob += pulp.lpSum(m[k][t] for k in MODES) == 1
        prob += pv_load[t] + pv_bat[t] + curt[t] == float(inp.pv_dc_kw[t])
        prob += eta_inv * (pv_load[t] + dis[t]) + g_load[t] + unserved[t] == load + sun_flex + any_flex
        prob += eta_inv * (pv_load[t] + dis[t]) <= inv.rated_power_kw
        # Обмеження джерела діють лише тоді, коли прилад справді працює, тому
        # обидва множать навантаження дому на індикатор `running`: інакше вони
        # вимагали б покриття дому сонцем щокроку — і вночі задача стала б
        # нерозв'язною, а розряд АКБ забороненим назавжди.
        if sun_at:
            y = prob.add_variable(f"fxy_{t}", lowBound=0, upBound=1)
            for _, v in sun_at:
                prob += y >= v
            # «Тільки з сонця»: сонця має вистачити і на дім, і на прилад.
            # Без цього прилад «записав би на сонце» енергію, яку насправді
            # довелося купити, бо дім у цей момент споживав теж.
            prob += sun_flex + load * y <= eta_inv * pv_load[t]
        if sun_at or any_at:
            z = prob.add_variable(f"fxz_{t}", lowBound=0, upBound=1)
            for _, v in sun_at + any_at:
                prob += z >= v
            # Гнучкий прилад живиться із сонця або з мережі, але ніколи з АКБ:
            # батарею тримають для відключень, і возити нею авто — це платити
            # зносом за те, що мережа віддає дешевше. Разом із балансом ця
            # нерівність і означає «поки прилад працює, АКБ не розряджається».
            prob += sun_flex + any_flex + load * z <= eta_inv * pv_load[t] + g_load[t]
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
    # Добовий ліміт циклів. KPI-3 міряє віддану з комірок енергію за календарну
    # добу, поділену на ємність, — тут те саме обмеження, але в самій моделі.
    # Накладається лише на кроки з мережею: під відключенням розряд — це те, для
    # чого батарея й стоїть, і обмежувати його означало б гасити світло заради
    # ресурсу АКБ. Поки мережа є, розряд необов'язковий (дім можна живити з неї),
    # тож обмеження завжди здійсненне й не потребує слабини.
    budget = cap * ctl.max_cycles_per_day
    today = inp.index[0].date()
    for day, steps in groupby_day(inp.index):
        spent = inp.discharged_today_kwh if day == today else 0.0
        on_grid = [t for t in steps if inp.grid_ok[t]]
        if on_grid:
            # Вичерпаний бюджет означає нуль, а не «межі немає»: інакше
            # перевитрата до початку горизонту знімала б обмеження взагалі.
            prob += dt * pulp.lpSum(dis[t] for t in on_grid) <= max(budget - spent, 0.0)
    # Недодана гнучким приладам енергія. Штраф свідомо вищий за денну ціну
    # (інакше авто не зарядилось би ніколи) і на порядки нижчий за штраф за
    # недопостачання дому: якщо вибір між світлом і зарядкою авто, виграє світло.
    cost += [ctl.flex_miss_penalty_uah_per_kwh * v for v in flex_miss.values()]
    cost += [ctl.flex_switch_cost_uah * v for v in flex_starts]
    # Залишок енергії в АКБ наприкінці горизонту має цінність (щоб не «спустошувати» батарею).
    terminal_value = max(float(np.mean(inp.price)) * eta_inv - wear * eta_d, 0.0) * eta_d
    prob += pulp.lpSum(cost) - terminal_value * soc[T]

    warmed = False
    if warm is not None and len(warm.index) and not math.isnan(warm.objective):
        warmed = _warm_start(warm, inp, m, g_chg, soc)

    t0 = time.perf_counter()
    stats = prob.solve(_solver(ctl.solver_time_limit_s, ctl.solver_gap_rel, warmed))
    elapsed = time.perf_counter() - t0
    status = stats.status_str
    if not stats.has_solution:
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
        flex_on={f.entity_id: [bool((flex_on.get(f.entity_id, {}).get(t).value() or 0) > 0.5)
                               if t in flex_on.get(f.entity_id, {}) else False
                               for t in R]
                 for f in inp.flex},
        flex_missing_kwh={f.entity_id: round(float(flex_miss[f.entity_id].value() or 0.0), 3)
                          if f.entity_id in flex_miss
                          else remaining_kwh(f, inp.flex_delivered_kwh.get(f.entity_id, 0.0))
                          for f in inp.flex},
        discharge_kw=np.array([dis[t].value() or 0.0 for t in R]),
    )
