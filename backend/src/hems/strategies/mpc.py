"""MPC-агент: MILP на ковзному горизонті з переплануванням за подіями.

Відмінність від одноразового плану — агент перераховує план не лише за
розкладом, а й тоді, коли реальність розійшлася з планом: зникла або
повернулася мережа, або SOC відхилився від розрахункової траєкторії. Саме
короткозорість одноразового планування і є тим обмеженням, через яке в
літературі переходять до MPC.

Прогнози агент бачить такими, якими вони доступні в житті: СЕС — із похибкою
погодного прогнозу, навантаження — з профілю минулих діб, відключення — лише
ті, що вже оголошені. Аварійне відключення агент бачить тільки тоді, коли воно
вже почалося, і припускає для нього типову тривалість із конфігурації.

Oracle працює тим самим кодом, але з ідеальними прогнозами. Він не є
реалізовною стратегією — він задає верхню межу досяжної економії, щоб було з
чим порівнювати частку, яку взяв реальний агент (KPI 1).
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from hems.config import Config
from hems.control.commands import InverterCommand
from hems.control.horizon import apply_ongoing_outage, plan_load_kw
from hems.forecast import Forecaster, NoisyForecaster, PerfectForecaster, ProfileForecaster
from hems.optimizer.milp import Plan, PlanInputs, solve_plan
from hems.strategies.base import DecisionContext, Strategy
from hems.twin.scenario import Scenario


@dataclass
class _ActivePlan:
    """Чинний план і те, що агент припускав про мережу, коли його будував."""

    plan: Plan
    pos0: int
    grid_ok: np.ndarray


class MpcStrategy(Strategy):
    name = "MPC · прогноз з похибкою"

    def __init__(
        self,
        cfg: Config,
        scenario: Scenario,
        *,
        pv_forecaster: Forecaster | None = None,
        load_forecaster: Forecaster | None = None,
        announced_outages_only: bool = True,
        name: str | None = None,
        seed: int = 0,
    ):
        self.cfg = cfg
        self.scenario = scenario
        ctl = cfg.control
        self.pv_forecaster = pv_forecaster or NoisyForecaster(scenario.pv_dc_kw, seed=seed)
        self.load_forecaster = load_forecaster or ProfileForecaster(scenario.load_ac_kw, ctl.step_minutes)
        self.announced_outages_only = announced_outages_only
        if name:
            self.name = name

        self._horizon_steps = max(1, round(ctl.horizon_hours / ctl.dt_h))
        self._replan_steps = max(1, round(ctl.replan_minutes / 60 / ctl.dt_h))
        self._soc_tolerance_kwh = cfg.battery.capacity_kwh * ctl.replan_soc_tolerance_pct / 100
        self._assumed_outage_steps = max(1, round(ctl.unannounced_outage_assumed_h / ctl.dt_h))

        self.solve_times_s: list[float] = []
        self.replans = 0
        self.replan_reasons: dict[str, int] = {}
        self._active: _ActivePlan | None = None

    def reset(self) -> None:
        self.solve_times_s = []
        self.replans = 0
        self.replan_reasons = {}
        self._active = None

    # ── прогнози на горизонт ──────────────────────────────────────────────

    def _horizon(self, pos: int) -> pd.DatetimeIndex:
        end = min(pos + self._horizon_steps, len(self.scenario.index))
        return self.scenario.index[pos:end]

    def _grid_forecast(self, now: pd.Timestamp, index: pd.DatetimeIndex, grid_ok_now: bool) -> np.ndarray:
        known_at = now if self.announced_outages_only else None
        off = self.scenario.outages.mask(index, known_at=known_at)
        return ~apply_ongoing_outage(off, grid_ok_now, self._assumed_outage_steps)

    def _prices(self, index: pd.DatetimeIndex) -> np.ndarray:
        i = self.scenario.prices.index.searchsorted(index[0])
        return self.scenario.prices.to_numpy()[i : i + len(index)]

    # ── перепланування ────────────────────────────────────────────────────

    def _replan_reason(self, ctx: DecisionContext) -> str | None:
        active = self._active
        if active is None:
            return "старт"
        k = ctx.pos - active.pos0
        if k >= len(active.plan.modes) - 1:
            return "горизонт вичерпано"
        if k >= self._replan_steps:
            return "за розкладом"
        if bool(active.grid_ok[k]) != ctx.grid_ok:
            return "мережа змінилася" if ctx.grid_ok else "відключення"
        if abs(ctx.soc_kwh - float(active.plan.soc_kwh[k])) > self._soc_tolerance_kwh:
            return "SOC відхилився від плану"
        return None

    def _replan(self, ctx: DecisionContext, reason: str) -> None:
        index = self._horizon(ctx.pos)
        grid_ok = self._grid_forecast(ctx.now, index, ctx.grid_ok)
        pv = self.pv_forecaster.forecast(ctx.now, index)
        load = plan_load_kw(self.load_forecaster.forecast(ctx.now, index), grid_ok, self.scenario.critical_load_kw)

        plan = solve_plan(
            PlanInputs(
                index=index,
                pv_dc_kw=np.asarray(pv, dtype=float),
                load_ac_kw=np.asarray(load, dtype=float),
                price=self._prices(index),
                grid_ok=grid_ok,
                soc0_kwh=ctx.soc_kwh,
                prev_mode=ctx.previous.output_priority if ctx.previous else None,
                discharged_today_kwh=ctx.discharged_today_kwh,
            ),
            self.cfg,
            # Горизонт зсувається лише на кілька кроків, тож попередній план —
            # майже готовий розв'язок. Без цього HiGHS щоразу шукає з нуля.
            warm=self._active.plan if self._active is not None else None,
        )
        self.solve_times_s.append(plan.solve_time_s)
        self.replans += 1
        self.replan_reasons[reason] = self.replan_reasons.get(reason, 0) + 1
        self._active = _ActivePlan(plan, ctx.pos, grid_ok)

    def decide(self, ctx: DecisionContext) -> InverterCommand:
        reason = self._replan_reason(ctx)
        if reason is not None:
            self._replan(ctx, reason)
        active = self._active
        assert active is not None  # _replan завжди лишає чинний план
        k = min(ctx.pos - active.pos0, len(active.plan.modes) - 1)
        return active.plan.command_at(k)


class OracleStrategy(MpcStrategy):
    """Верхня межа: той самий агент, але з ідеальним знанням майбутнього."""

    name = "Oracle · ідеальний прогноз"

    def __init__(self, cfg: Config, scenario: Scenario, **kwargs):
        super().__init__(
            cfg,
            scenario,
            pv_forecaster=PerfectForecaster(scenario.pv_dc_kw),
            load_forecaster=PerfectForecaster(scenario.load_ac_kw),
            announced_outages_only=False,
            **kwargs,
        )
