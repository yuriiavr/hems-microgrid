"""MPC-агент: перепланування за подіями і межа Oracle.

Планові відключення агент бачить заздалегідь, тому на них перепланування за
подією не потрібне — воно потрібне саме на аварійних, про які ніхто не
попереджав. Щоб це перевірити, тут навмисно піднімається частота аварійних
відключень: за штатних 0,5 на тиждень подія може не трапитися жодного разу,
і перевірка нічого б не показала.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from hems.config import load_config
from hems.forecast import PerfectForecaster
from hems.strategies.mpc import MpcStrategy, OracleStrategy
from hems.twin.scenario import build_synthetic_scenario
from hems.twin.simulator import simulate


def _scenario(cfg, days: int = 3, emergencies_per_week: float = 14.0, seed: int = 7):
    cfg.outages.emergency_per_week = emergencies_per_week
    # Логіку перепланування видно і на короткому горизонті, а повні 36 годин
    # лишаються для експериментів: інакше набір тестів іде хвилини.
    cfg.control.horizon_hours = 12
    return build_synthetic_scenario(cfg, "2026-12-01", days=days, seed=seed)


def test_unannounced_outage_triggers_replan():
    """Аварійне відключення має викликати перепланування, не чекаючи розкладу."""
    cfg = load_config()
    sc = _scenario(cfg)
    emergency = [e for e in sc.outages.events if not e.announced]
    assert emergency, "сценарій мусить містити аварійні відключення, інакше тест нічого не перевіряє"

    agent = MpcStrategy(cfg, sc)
    simulate(sc, agent, cfg)

    event_replans = sum(n for reason, n in agent.replan_reasons.items() if "мережа" in reason or "відключення" in reason)
    assert event_replans > 0, f"перепланування за подією не спрацювало: {agent.replan_reasons}"


def test_agent_sees_only_announced_outages():
    """Агент не має права знати про аварійне відключення до його початку."""
    cfg = load_config()
    sc = _scenario(cfg)
    agent = MpcStrategy(cfg, sc)
    emergency = next(e for e in sc.outages.events if not e.announced)

    # Прогноз, зроблений за добу до аварійного відключення, не містить його.
    before = emergency.start - np.timedelta64(24, "h")
    index = sc.index[(sc.index >= before) & (sc.index < emergency.end)]
    grid_ok = agent._grid_forecast(before, index, grid_ok_now=True)
    during = (index >= emergency.start) & (index < emergency.end)
    assert grid_ok[during].all(), "аварійне відключення не має бути видним у прогнозі заздалегідь"

    # Oracle, навпаки, бачить усе — саме тому він і верхня межа, а не стратегія.
    oracle = OracleStrategy(cfg, sc)
    assert not oracle._grid_forecast(before, index, grid_ok_now=True)[during].any()


def test_assumed_duration_for_ongoing_unannounced_outage():
    """Поки аварійне відключення триває, агент не планує живлення від мережі."""
    cfg = load_config()
    sc = _scenario(cfg)
    agent = MpcStrategy(cfg, sc)
    emergency = next(e for e in sc.outages.events if not e.announced)

    index = sc.index[sc.index >= emergency.start][:48]
    grid_ok = agent._grid_forecast(emergency.start, index, grid_ok_now=False)
    steps = round(cfg.control.unannounced_outage_assumed_h / cfg.control.dt_h)
    assert not grid_ok[:steps].any()


def test_oracle_is_not_worse_than_mpc_on_cost():
    """Ідеальний прогноз не може програти прогнозу з похибкою.

    Порівнювати треба те, що мінімізує сам оптимізатор: гроші плюс ціну
    недопостачання. За самими грошима перевірка безглузда — агент, який
    залишив дім без світла, виглядає дешевшим саме тому, що не купив енергію.
    На цьому сценарії так і виходить: MPC економить 5 грн, не покривши три
    відключення з семи.
    """
    from hems.experiments.kpi import evaluate

    cfg = load_config()
    sc = _scenario(cfg, days=3)
    penalty = cfg.control.unserved_penalty_uah_per_kwh

    def full_cost(strategy) -> float:
        k = evaluate(simulate(sc, strategy, cfg), cfg)
        return k.total_cost_uah + k.unserved_kwh * penalty

    mpc = full_cost(MpcStrategy(cfg, sc))
    oracle = full_cost(OracleStrategy(cfg, sc))
    # Допуск: обидва агенти обрізають горизонт, тож ідеальне знання майбутнього
    # поза горизонтом нічого не дає, а розв'язувач спиняється на допуску 1 %.
    assert oracle <= mpc * 1.02, f"Oracle {oracle:.1f} грн проти MPC {mpc:.1f} грн"


def test_perfect_load_forecast_matches_actual_during_grid_on():
    """Прогноз навантаження Oracle дорівнює факту — інакше межа була б завищена."""
    cfg = load_config()
    sc = _scenario(cfg, days=2)
    fc = PerfectForecaster(sc.load_ac_kw)
    index = sc.sim_index[:96]
    assert np.allclose(fc.forecast(index[0], index), sc.load_ac_kw.reindex(index).to_numpy())


def test_plan_respects_battery_cutoff():
    """План не має опускати SOC під відсічку навіть за браку мережі."""
    cfg = load_config()
    sc = _scenario(cfg, days=3)
    r = simulate(sc, MpcStrategy(cfg, sc), cfg)
    assert r.log["soc_pct"].min() >= cfg.battery.soc_cutoff_pct - 1


def test_warm_start_feeds_the_previous_plan_without_spoiling_it():
    """Теплий старт мусить підсунути попередній розв'язок і не зіпсувати нового.

    Швидкість тут свідомо не перевіряється: час розв'язку залежить від
    завантаження машини, і під паралельними прогонами в лімітер упирається
    навіть теплий старт. Прискорення заміряне окремо (4.9× за медіаною на 60
    однакових задачах, див. docs/PLAN.md), а в наборі лишається те, що від
    машини не залежить: значення справді передаються, план лишається
    допустимим, а ціль не виходить за допуск розв'язувача.
    """
    from hems.optimizer.milp import PlanInputs, solve_plan

    cfg = load_config()
    cfg.tariff.kind = "two_zone"
    cfg.control.reserve_soc_pct = 30.0
    sc = _scenario(cfg, days=3, emergencies_per_week=2.0)
    steps = round(cfg.control.horizon_hours / cfg.control.dt_h)
    every = round(cfg.control.replan_minutes / cfg.control.step_minutes)

    def inputs(k: int, soc_kwh: float) -> PlanInputs:
        start = sc.sim_start + k
        index = sc.index[start:start + steps]
        return PlanInputs(
            index=index,
            pv_dc_kw=np.zeros(len(index)),
            load_ac_kw=sc.load_ac_kw.iloc[start:start + steps].to_numpy(),
            price=sc.prices.iloc[start:start + steps].to_numpy(),
            grid_ok=sc.grid_ok[start:start + steps],
            soc0_kwh=soc_kwh,
        )

    previous = solve_plan(inputs(0, cfg.battery.capacity_kwh * 0.6), cfg)
    later = inputs(every, float(previous.soc_kwh[every]))

    # Значення справді доходять до змінних: функція повертає True лише коли
    # горизонти перетинаються й початкове наближення виставлено.
    from hems.devices.growatt_spf import OutputPriority
    from hems.optimizer.milp import MODES, _warm_start

    # Заглушка мусить бути схожа на справжню змінну PuLP: теплий старт звіряє
    # підказку з межами, і заглушка без межі приховала б саме цю перевірку.
    V = type("V", (), {"lowBound": None, "upBound": None,
                       "setInitialValue": lambda self, v: None})
    probe_modes = {k: [V() for _ in range(steps)] for k in MODES}
    probe_charge = [V() for _ in range(steps)]
    probe_soc = [V() for _ in range(steps + 1)]
    assert _warm_start(previous, later, probe_modes, probe_charge, probe_soc)

    cold = solve_plan(later, cfg)
    warm = solve_plan(later, cfg, warm=previous)

    # План лишається допустимим незалежно від того, чи дорахував розв'язувач
    # до оптимуму: межі АКБ порушувати не можна ніколи.
    floor = cfg.battery.capacity_kwh * cfg.battery.soc_cutoff_pct / 100
    assert warm.soc_kwh.min() >= floor - 1e-6
    assert all(m in set(MODES) for m in warm.modes)
    assert warm.modes[0] in (OutputPriority.SBU, OutputPriority.UTI, OutputPriority.SOL)

    if cold.status == warm.status == "Optimal":
        # Допуск розв'язувача — 1 %, тож у цих межах відповіді й мусять збігтися.
        assert warm.objective <= cold.objective * 1.01 + 1e-6


def test_warm_start_survives_a_shifted_or_ragged_horizon():
    """Невідповідний попередній план не має ламати планування.

    Після відключення чи перезапуску горизонт може не збігтися з попереднім
    зовсім. Такий теплий старт мусить просто не дати виграшу, а не зробити
    план недопустимим.
    """
    from hems.optimizer.milp import PlanInputs, solve_plan

    cfg = load_config()
    sc = _scenario(cfg, days=3)
    steps = round(cfg.control.horizon_hours / cfg.control.dt_h)

    def inputs(k: int) -> PlanInputs:
        start = sc.sim_start + k
        index = sc.index[start:start + steps]
        return PlanInputs(
            index=index,
            pv_dc_kw=np.zeros(len(index)),
            load_ac_kw=sc.load_ac_kw.iloc[start:start + steps].to_numpy(),
            price=sc.prices.iloc[start:start + steps].to_numpy(),
            grid_ok=sc.grid_ok[start:start + steps],
            soc0_kwh=cfg.battery.capacity_kwh * 0.5,
        )

    stale = solve_plan(inputs(0), cfg)
    # Беремо горизонт, що починається далеко за межами попереднього плану.
    far = solve_plan(inputs(steps * 2), cfg, warm=stale)
    _assert_real_plan(far)
    assert far.soc_kwh.min() >= cfg.battery.capacity_kwh * cfg.battery.soc_cutoff_pct / 100 - 1e-6


def test_warm_start_accepts_a_plan_that_sits_on_the_battery_ceiling():
    """Траєкторія заряду на самій межі не має валити планування.

    Повний заряд у плані — це сума кроків, і у верхній точці вона лежить на
    межі з похибкою в останньому розряді. PuLP відкидає таке початкове
    наближення винятком, і 90-добовий прогін падав на 140-му кроці:
    `initial value 5.120001 is greater than upBound 5.12`. Підказка не має
    права виходити за межі змінної, навіть на 1e-6.
    """
    from hems.optimizer.milp import PlanInputs, solve_plan

    cfg = load_config()
    sc = _scenario(cfg, days=2)
    steps = round(cfg.control.horizon_hours / cfg.control.dt_h)
    index = sc.index[sc.sim_start:sc.sim_start + steps]
    inp = PlanInputs(
        index=index,
        pv_dc_kw=np.zeros(len(index)),
        load_ac_kw=sc.load_ac_kw.iloc[sc.sim_start:sc.sim_start + steps].to_numpy(),
        price=sc.prices.iloc[sc.sim_start:sc.sim_start + steps].to_numpy(),
        grid_ok=sc.grid_ok[sc.sim_start:sc.sim_start + steps],
        soc0_kwh=cfg.battery.capacity_kwh * 0.6,
    )
    previous = solve_plan(inp, cfg)

    cap = cfg.battery.capacity_kwh * cfg.battery.soc_max_pct / 100
    previous.soc_kwh[:] = cap + 1e-6
    previous.grid_charge_ac_kw[:] += 1e-6

    plan = solve_plan(inp, cfg, warm=previous)
    _assert_real_plan(plan)
    assert plan.soc_kwh.max() <= cap + 1e-6


def _plan_inputs(cfg, hours: int, night_price: float, day_price: float,
                 grid_ok: bool = True, **kw):
    """Горизонт із сильним тарифним спредом: нічна ціна проти денної."""
    from hems.optimizer.milp import PlanInputs

    steps = round(hours / cfg.control.dt_h)
    index = pd.date_range("2026-12-01 20:00", periods=steps, freq=f"{cfg.control.step_minutes}min")
    price = np.array([night_price if (h.hour >= 23 or h.hour < 7) else day_price for h in index])
    return PlanInputs(
        index=index,
        pv_dc_kw=np.zeros(steps),
        load_ac_kw=np.full(steps, 0.3),
        price=price,
        grid_ok=np.full(steps, grid_ok),
        soc0_kwh=kw.pop("soc0_kwh", cfg.battery.capacity_kwh * 0.9),
        **kw,
    )


def _assert_real_plan(plan):
    """Відрізняє справжній розв'язок від аварійного плану-заглушки.

    `solve_plan` на збої повертає `fallback_plan` із нульовим розрядом — на
    такому плані будь-яка перевірка межі пройшла б сама собою. Ознака
    заглушки — ціль NaN. Статус при цьому може бути й `TimeLimit`: на
    навмисно загостреному спреді розв'язувач упирається в лімітер, але
    знайдене рішення все одно мусить задовольняти обмеження.
    """
    import math
    assert not math.isnan(plan.objective), f"план аварійний, статус {plan.status}"


def _per_day_cycles(plan, cfg):
    out = {}
    for ts, kw in zip(plan.index, plan.discharge_kw):
        out[ts.date()] = out.get(ts.date(), 0.0) + kw * cfg.control.dt_h / cfg.battery.capacity_kwh
    return out


def test_daily_cycle_limit_is_a_constraint_not_only_a_check():
    """Добова межа циклів мусить діяти в самій моделі.

    KPI-3 обмежує один цикл на добу, але в оптимізаторі цієї межі не було —
    тільки ціна зносу в цілі. На тризонному тарифі різниця цін перебивала знос,
    і матриця 90-добових прогонів давала 1.10–1.21 цикла на добу: перевірка
    фіксувала порушення вже після того, як агент його зробив.
    """
    from hems.optimizer.milp import solve_plan

    cfg = load_config()
    plan = solve_plan(_plan_inputs(cfg, 36, night_price=2.16, day_price=6.48), cfg)
    _assert_real_plan(plan)
    limit = cfg.control.max_cycles_per_day
    assert max(_per_day_cycles(plan, cfg).values()) <= limit + 1e-6


def test_the_daily_budget_counts_what_was_already_spent_today():
    """Витрачене до початку горизонту не має повертатися з новим переплануванням.

    MPC переплановує щогодини, а межа міряється по календарній добі: без
    переданого лічильника кожен новий план отримував би повний добовий бюджет.
    """
    from hems.optimizer.milp import solve_plan

    cfg = load_config()
    budget = cfg.battery.capacity_kwh * cfg.control.max_cycles_per_day
    inp = _plan_inputs(cfg, 36, night_price=2.16, day_price=6.48, discharged_today_kwh=budget)
    plan = solve_plan(inp, cfg)
    _assert_real_plan(plan)
    first_day = inp.index[0].date()
    spent = _per_day_cycles(plan, cfg)[first_day] * cfg.battery.capacity_kwh
    assert spent <= 1e-6, f"бюджет доби вичерпано, а план усе одно розряджає {spent:.3f} кВт·год"


def test_an_outage_is_not_limited_by_the_daily_budget():
    """Під відключенням межі не діють: батарея стоїть саме для цього.

    Добова межа й резерв обмежують лише кроки з мережею, де розряд
    необов'язковий. Інакше ресурс АКБ економився б за рахунок світла в домі.
    """
    from hems.optimizer.milp import solve_plan

    cfg = load_config()
    budget = cfg.battery.capacity_kwh * cfg.control.max_cycles_per_day
    inp = _plan_inputs(cfg, 24, night_price=4.0, day_price=4.0, grid_ok=False,
                       discharged_today_kwh=budget)
    plan = solve_plan(inp, cfg)
    _assert_real_plan(plan)
    # Дім живиться, попри вичерпаний бюджет і резерв нижче порогу.
    assert plan.discharge_kw.sum() * cfg.control.dt_h > 0.5


def test_the_reserve_is_not_sold_for_a_price_difference():
    """Поки мережа є, виходити під резерв заради різниці цін не можна.

    Резерв лишається м'якою межею (під час відключення батарея мусить мати
    право піти нижче), але його ціна навмисно вища за будь-який тарифний
    спред. При 1 грн/кВт·год·год тризонний тариф викуповував резерв, і
    покриття відключень у матриці падало до 94.7 % — нижче за KPI-2.
    """
    from hems.optimizer.milp import solve_plan

    cfg = load_config()
    plan = solve_plan(_plan_inputs(cfg, 36, night_price=2.16, day_price=6.48), cfg)
    _assert_real_plan(plan)
    reserve = cfg.battery.capacity_kwh * cfg.control.reserve_soc_pct / 100
    assert plan.soc_kwh.min() >= reserve - 1e-6, (
        f"план опустив SOC до {plan.soc_kwh.min():.3f} кВт·год при резерві {reserve:.3f}")
