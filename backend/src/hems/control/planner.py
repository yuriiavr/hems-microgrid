"""Планувальник на живих даних пілоту: той самий MILP, що й у двійнику.

Відмінність від `hems.control.loop` у глибині рішення. Правило з loop.py
відповідає на одне питання — заряджати зараз чи ні. Планувальник будує режими на
весь горизонт, тому вміє те, чого правило не вміє: завчасно набрати заряд під
вікно, яке почнеться за кілька годин, і не долити дорогої енергії, якщо до вікна
ще встигне дешева зона.

Поки що працює в тіньовому режимі: повертає команду, яку записав би в інвертор,
але нічого не записує. Так і має бути до того, як власник подивиться журнал
рішень і погодиться з ними.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

import numpy as np
import pandas as pd

from hems.analysis.profile import LoadProfile
from hems.config import Config
from hems.control.commands import InverterCommand
from hems.analysis.pv_fit import PvCorrection
from hems.control.flexible import FlexibleLoad, window_summary
from hems.control.horizon import apply_ongoing_outage, plan_load_kw, windows_to_mask
from hems.devices.growatt_spf import OutputPriority
from hems.forecast import WeatherPVForecaster
from hems.optimizer.milp import Plan, PlanInputs, solve_plan
from hems.outages.schedule import DaySchedule
from hems.tariffs import make_tariff


@dataclass(frozen=True)
class LivePlan:
    """План на горизонт і команда, яку він диктує на поточний крок."""

    at: str
    command: InverterCommand
    reason: str
    status: str
    solve_time_s: float
    horizon_hours: float
    soc_now_pct: float
    outage_hours_ahead: float
    index: list[str]
    modes: list[str]
    soc_pct: list[float]
    grid_charge_kw: list[float]
    price: list[float]
    grid_ok: list[bool]
    pv_kw: list[float]
    # Запланований розряд АКБ: за ним видно добові цикли, яких власник не бачив
    # ніде, хоч межа в одну добову циклічність і є умовою KPI 3.
    discharge_kw: list[float]
    pv_source: str
    pv_corrected: bool
    pv_kwh_today: float
    pv_kwh_tomorrow: float
    flex: list[dict[str, Any]]
    # Сирий розв'язок лишаємо для теплого старту наступного планування.
    # У `as_dict` він не потрапляє: інтерфейсу з нього користі немає.
    raw: Plan | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "at": self.at,
            "reason": self.reason,
            "status": self.status,
            "solve_time_s": round(self.solve_time_s, 3),
            "horizon_hours": self.horizon_hours,
            "soc_now_pct": round(self.soc_now_pct, 1),
            "outage_hours_ahead": round(self.outage_hours_ahead, 2),
            "command": {
                "output_priority": self.command.output_priority.name,
                "charger_priority": self.command.charger_priority.name,
                "ac_charge_current_a": self.command.ac_charge_current_a,
                "bat_to_uti_pct": self.command.bat_to_uti_pct,
                "uti_to_bat_pct": self.command.uti_to_bat_pct,
            },
            "solar": {
                "source": self.pv_source,
                "kwh_today": round(self.pv_kwh_today, 2),
                "kwh_tomorrow": round(self.pv_kwh_tomorrow, 2),
                "corrected": self.pv_corrected,
            },
            "flex": self.flex,
            "horizon": [
                {"t": t, "mode": m, "soc_pct": round(s, 1), "grid_charge_kw": round(g, 3),
                 "price": round(p, 3), "grid_ok": ok, "pv_kw": round(v, 3),
                 "discharge_kw": round(d, 3)}
                for t, m, s, g, p, ok, v, d in zip(
                    self.index, self.modes, self.soc_pct, self.grid_charge_kw, self.price,
                    self.grid_ok, self.pv_kw, self.discharge_kw
                )
            ],
        }

    @property
    def flex_now(self) -> dict[str, bool]:
        """Які гнучкі прилади мають працювати на поточному кроці."""
        return {f["entity_id"]: bool(f["on_now"]) for f in self.flex}


def outage_windows(schedules: list[DaySchedule], include_maybe: bool = True) -> list[tuple[datetime, datetime]]:
    """Межі всіх вікон із розкладу.

    «Можливі» вікна за замовчуванням вважаються відключеннями: помилитися в бік
    зайвого заряду дешевше, ніж залишити дім без світла (KPI 2 проти KPI 1).
    """
    out = []
    for s in schedules:
        for w in s.windows:
            if include_maybe or w.kind == "off":
                out.append(w.bounds(s.day))
    return out


def _load_kw(index: pd.DatetimeIndex, profile: LoadProfile | None, fallback_w: float, step_minutes: int) -> np.ndarray:
    if profile is None:
        return np.full(len(index), fallback_w / 1000)
    step = timedelta(minutes=step_minutes)
    return np.array([profile.expected_w(t.to_pydatetime(), t.to_pydatetime() + step) / 1000 for t in index])


def _pv_kwh_on(index: pd.DatetimeIndex, pv: np.ndarray, day: pd.Timestamp, dt_h: float) -> float:
    """Скільком кВт·год відповідає прогноз на вказану добу в межах горизонту.

    Горизонт коротший за дві доби, тож «на завтра» — це часткова сума: якщо
    план будується опівдні, завтрашній день у ньому є цілком, а позавчорашній
    хвіст нікому не цікавий.
    """
    mask = index.normalize() == day
    return float(np.asarray(pv)[mask].sum() * dt_h)


def _reason(plan: Plan, cmd: InverterCommand, grid_ok: np.ndarray, soc_pct: float, step_h: float,
            pv_kwh: float = 0.0) -> str:
    """Коротке пояснення для журналу й інтерфейсу."""
    off_steps = int((~grid_ok).sum())
    # Прогноз генерації згадуємо лише там, де він справді змінює рішення: коли
    # система не доливає з мережі, бо розраховує на сонце. У решті випадків це
    # шум, а журнал читає людина.
    sun = f"; сонце має дати {pv_kwh:.1f} кВт·год" if pv_kwh >= 0.5 else ""
    if not grid_ok[0]:
        return f"відключення триває, заряд {soc_pct:.0f} % — живимо дім з батареї"
    if cmd.output_priority == OutputPriority.SBU:
        return f"заряду {soc_pct:.0f} % вистачає — живимо дім з батареї, мережу не чіпаємо{sun}"
    if cmd.ac_charge_current_a > 0:
        if off_steps:
            first_off = int(np.flatnonzero(~grid_ok)[0])
            return (f"заряджаємо від мережі: за {first_off * step_h:.1f} год вікно відключення "
                    f"на {off_steps * step_h:.1f} год, заряд {soc_pct:.0f} %")
        return f"заряджаємо від мережі в дешеву зону, заряд {soc_pct:.0f} %{sun}"
    return f"живимо дім від мережі, заряд {soc_pct:.0f} % тримаємо резервом{sun}"


def plan_live(
    now: datetime,
    soc_pct: float | None,
    grid_ok: bool,
    schedules: list[DaySchedule],
    profile: LoadProfile | None,
    cfg: Config,
    *,
    fallback_load_w: float,
    cutoff_pct: float | None = None,
    prev_mode: OutputPriority | None = None,
    warm: Plan | None = None,
    flex: list[FlexibleLoad] | None = None,
    flex_delivered_kwh: dict[str, float] | None = None,
    pv_correction: PvCorrection | None = None,
) -> LivePlan | None:
    """Будує план на горизонт за реальним станом. None — якщо заряд невідомий."""
    if soc_pct is None:
        return None

    ctl, bat = cfg.control, cfg.battery
    if cutoff_pct is not None:
        # Відсічка належить інвертору: власник міняє її з панелі, і план мусить
        # рахуватися за тим значенням, яке насправді стоїть у пристрої.
        bat = bat.model_copy(update={"soc_cutoff_pct": cutoff_pct})
        cfg = cfg.model_copy(update={"battery": bat})

    steps = max(1, round(ctl.horizon_hours / ctl.dt_h))
    start = pd.Timestamp(now).floor(f"{ctl.step_minutes}min")
    index = pd.date_range(start, periods=steps, freq=f"{ctl.step_minutes}min")

    off = windows_to_mask(index, outage_windows(schedules))
    assumed = max(1, round(ctl.unannounced_outage_assumed_h / ctl.dt_h))
    grid_ok_h = ~apply_ongoing_outage(off, grid_ok, assumed)

    load = plan_load_kw(
        _load_kw(index, profile, fallback_load_w, ctl.step_minutes),
        grid_ok_h,
        cfg.household.critical_load_kw,
    )
    price = make_tariff(cfg.tariff, index).prices(index).to_numpy()
    # Прогноз генерації за реальною погодою. Без панелей forecaster віддає нулі,
    # тож код один і той самий — відрізняється лише те, що стоїть у дворі.
    pv_forecaster = WeatherPVForecaster(cfg.site, cfg.pv, cfg.inverter.mppt_efficiency, pv_correction)
    pv = pv_forecaster.forecast(pd.Timestamp(now), index)
    flex = [f for f in (flex or []) if f.enabled]

    plan = solve_plan(
        PlanInputs(
            index=index,
            pv_dc_kw=pv,
            load_ac_kw=load,
            price=price,
            grid_ok=grid_ok_h,
            soc0_kwh=bat.capacity_kwh * soc_pct / 100,
            prev_mode=prev_mode,
            flex=flex,
            flex_delivered_kwh=flex_delivered_kwh or {},
        ),
        cfg,
        warm=warm,
    )
    cmd = plan.command_at(0)
    return LivePlan(
        at=now.isoformat(timespec="minutes"),
        command=cmd,
        reason=_reason(plan, cmd, grid_ok_h, soc_pct, ctl.dt_h, float(np.sum(pv) * ctl.dt_h)),
        status=plan.status,
        solve_time_s=plan.solve_time_s,
        horizon_hours=float(ctl.horizon_hours),
        soc_now_pct=float(soc_pct),
        outage_hours_ahead=float((~grid_ok_h).sum()) * ctl.dt_h,
        index=[t.isoformat(timespec="minutes") for t in index],
        modes=[m.name for m in plan.modes],
        soc_pct=[100 * v / bat.capacity_kwh for v in plan.soc_kwh[:steps]],
        grid_charge_kw=[float(v) for v in plan.grid_charge_ac_kw],
        price=[float(v) for v in price],
        grid_ok=[bool(v) for v in grid_ok_h],
        pv_kw=[float(v) for v in pv],
        discharge_kw=[float(v) for v in plan.discharge_kw],
        pv_source=pv_forecaster.last_source,
        pv_corrected=pv_forecaster.corrected,
        pv_kwh_today=_pv_kwh_on(index, pv, pd.Timestamp(now).normalize(), ctl.dt_h),
        pv_kwh_tomorrow=_pv_kwh_on(index, pv, pd.Timestamp(now).normalize() + pd.Timedelta(days=1), ctl.dt_h),
        raw=plan,
        flex=[
            {
                "entity_id": f.entity_id,
                "name": f.name,
                "power_kw": f.power_kw,
                "need_kwh": f.need_kwh,
                "source": f.source,
                "by_hour": f.by_hour,
                "on_now": bool(plan.flex_on.get(f.entity_id, [False])[0]),
                "missing_kwh": plan.flex_missing_kwh.get(f.entity_id, 0.0),
                **window_summary(index, plan.flex_on.get(f.entity_id, [False] * steps),
                                 ctl.step_minutes, f.power_kw),
            }
            for f in flex
        ],
    )
