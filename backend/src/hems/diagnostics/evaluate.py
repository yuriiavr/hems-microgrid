"""Оцінка KPI 4: повнота виявлення, хибні тривоги, запас часу.

KPI 4 ставить три умови разом: повнота ≥ 90 %, не більше однієї хибної тривоги
на тиждень, попередження щонайменше за 24 години до спрацювання захисту. Усі
три міряються тут, і міряються на різних даних, бо інакше вийде самообман:

* **повнота й запас часу** — на телеметрії пілоту з внесеною несправністю, де
  момент спрацювання захисту відомий точно;
* **хибні тривоги** — на тій самій телеметрії **без** внесень. Це й робить
  оцінку чесною: детектор, налаштований ловити все, тут одразу покаже ціну.

Запас часу визначений лише для несправностей, що мають захист. Мертвий стрінг
або застиглий датчик захисту не мають: інвертор працюватиме далі й нічого не
вимкне. Для них вимога «за 24 години» безпредметна, і вони враховуються лише
повнотою — інакше KPI вийшов би вигаданим.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import pandas as pd

from hems.diagnostics.detectors import RULES, Alarm, Rule, detect
from hems.diagnostics.faults import CATALOGUE, Injection, with_synthetic_pv
from hems.diagnostics.signals import build, frame

LEAD_REQUIRED_H = 24.0
RECALL_REQUIRED_PCT = 90.0
FALSE_ALARMS_PER_WEEK = 1.0

# Який детектор мусить спрацювати на яку несправність. Повнота рахується за
# фактом тривоги, а правильність адресування — окремо: тривога «щось не так»
# без причини змушує власника шукати наосліп.
EXPECTED: dict[str, tuple[str, ...]] = {
    "cell_imbalance_fast": ("cell_spread", "cell_min"),
    "cell_imbalance_slow": ("cell_spread", "cell_min"),
    "hidden_cell": ("cell_spread", "cell_min"),
    "resistance_rise": ("resistance",),
    "resistance_rise_slow": ("resistance",),
    "overheating": ("thermal",),
    "capacity_fade": ("capacity",),
    "string_loss": ("string",),
    "stuck_soc": ("stuck",),
}


@dataclass(frozen=True)
class FaultResult:
    name: str
    description: str
    detected: bool
    attributed: bool
    detector: str | None
    first_alarm: pd.Timestamp | None
    onset: pd.Timestamp
    trip: pd.Timestamp | None
    has_protection: bool

    @property
    def lead_h(self) -> float | None:
        """Запас часу до спрацювання захисту, год. None — захисту немає."""
        if self.trip is None or self.first_alarm is None:
            return None
        return (self.trip - self.first_alarm).total_seconds() / 3600

    @property
    def reaction_h(self) -> float | None:
        """Скільком годинам деградації детектор дав себе переконати."""
        if self.first_alarm is None:
            return None
        return (self.first_alarm - self.onset).total_seconds() / 3600

    def as_dict(self) -> dict:
        return {
            "name": self.name,
            "description": self.description,
            "detected": self.detected,
            "attributed": self.attributed,
            "detector": self.detector,
            "first_alarm": self.first_alarm.isoformat(timespec="minutes") if self.first_alarm else None,
            "trip": self.trip.isoformat(timespec="minutes") if self.trip else None,
            "has_protection": self.has_protection,
            "lead_h": round(self.lead_h, 1) if self.lead_h is not None else None,
            "reaction_h": round(self.reaction_h, 1) if self.reaction_h is not None else None,
        }


@dataclass(frozen=True)
class Report:
    faults: list[FaultResult]
    false_alarms: list[Alarm]
    clean_days: float
    baseline_h: float
    checks: dict[str, bool] = field(default_factory=dict)

    @property
    def recall_pct(self) -> float:
        if not self.faults:
            return 0.0
        return round(100 * sum(f.detected for f in self.faults) / len(self.faults), 1)

    @property
    def attributed_pct(self) -> float:
        if not self.faults:
            return 0.0
        return round(100 * sum(f.attributed for f in self.faults) / len(self.faults), 1)

    @property
    def false_per_week(self) -> float:
        if self.clean_days <= 0:
            return 0.0
        return round(len(self.false_alarms) / self.clean_days * 7, 2)

    @property
    def leads_h(self) -> list[float]:
        return [f.lead_h for f in self.faults if f.lead_h is not None]

    @property
    def worst_lead_h(self) -> float | None:
        leads = self.leads_h
        return round(min(leads), 1) if leads else None

    def as_dict(self) -> dict:
        return {
            "recall_pct": self.recall_pct,
            "attributed_pct": self.attributed_pct,
            "false_alarms": len(self.false_alarms),
            "false_per_week": self.false_per_week,
            "clean_days": round(self.clean_days, 1),
            "baseline_h": self.baseline_h,
            "worst_lead_h": self.worst_lead_h,
            # Самі вимоги KPI 4 віддаємо поруч із результатом: інтерфейс не
            # мусить тримати власну копію порогів, яка з часом розійдеться з
            # цим модулем.
            "required": {
                "recall_pct": RECALL_REQUIRED_PCT,
                "false_per_week": FALSE_ALARMS_PER_WEEK,
                "lead_h": LEAD_REQUIRED_H,
            },
            "faults": [f.as_dict() for f in self.faults],
            "false_alarm_list": [a.as_dict() for a in self.false_alarms],
            "checks": self.checks,
        }


def _first_after(alarms: list[Alarm], onset: pd.Timestamp,
                 names: tuple[str, ...] | None = None) -> Alarm | None:
    for alarm in sorted(alarms, key=lambda a: a.at):
        if alarm.at < onset:
            continue  # тривога до початку деградації — це хибна, не виявлення
        if names is None or alarm.detector in names:
            return alarm
    return None


# Скільки годин після калібрування чекати, перш ніж вносити несправність.
# Запас потрібен, щоб деградація почалася вже після того, як норму знято:
# несправність, що визріває під час пусконалагодження, вчиться як норма — і це
# не вада детектора, а властивість будь-якого навчання на власній історії.
ONSET_MARGIN_H = 6.0

# Несправності, які без панелей перевіряти нема на чому: телеметрія пілоту
# віддає нульову генерацію, і детектор асиметрії стрінгів не має входу.
NEEDS_PV = frozenset({"string_loss"})


def evaluate(rows: list[dict], baseline_h: float = 120.0,
             rules: tuple[Rule, ...] | None = None,
             catalogue: dict | None = None,
             pv_for_strings: tuple | None = None) -> Report:
    """Повний прогін KPI 4 на заданій телеметрії.

    Протокол повторює реальне розгортання: перші `baseline_h` годин система
    знімає норму об'єкта (пусконалагодження), і лише після цього починається
    деградація. Інакше вийшов би самообман в обидва боки — модель, навчена на
    записі з несправністю, вбирає її в себе й нічого не бачить.
    """
    # None тут означає «бери робочий набір», як і для каталогу: виклик із
    # None приходить з API, де обидва параметри необов'язкові.
    rules = rules or RULES
    raw = frame(rows)
    if raw.empty:
        return Report([], [], 0.0, baseline_h, {})
    fit_until = raw.index[0] + pd.Timedelta(hours=baseline_h)
    onset = fit_until + pd.Timedelta(hours=ONSET_MARGIN_H)

    clean = build(rows, fit_until=fit_until)
    false_alarms = detect(clean, baseline_h, rules)
    clean_days = (clean.index[-1] - clean.index[0]).total_seconds() / 86400

    results: list[FaultResult] = []
    for name, make in (catalogue or CATALOGUE).items():
        base = raw
        if name in NEEDS_PV and pv_for_strings is not None:
            base = with_synthetic_pv(raw, *pv_for_strings)
        injection: Injection = make(base, onset)
        signals = _rebuild(injection, fit_until)
        alarms = detect(signals, baseline_h, rules)
        any_alarm = _first_after(alarms, injection.onset)
        right = _first_after(alarms, injection.onset, EXPECTED.get(name))
        results.append(FaultResult(
            name=name,
            description=injection.description,
            detected=any_alarm is not None,
            attributed=right is not None,
            detector=(right or any_alarm).detector if (right or any_alarm) else None,
            first_alarm=(right or any_alarm).at if (right or any_alarm) else None,
            onset=injection.onset,
            trip=injection.trip,
            has_protection=injection.has_protection,
        ))

    report = Report(results, false_alarms, clean_days, baseline_h)
    leads = report.leads_h
    report.checks.update({
        f"KPI-4 повнота ≥ {RECALL_REQUIRED_PCT:.0f} % ({report.recall_pct} %)":
            report.recall_pct >= RECALL_REQUIRED_PCT,
        f"KPI-4 хибних тривог ≤ {FALSE_ALARMS_PER_WEEK:.0f} на тиждень ({report.false_per_week})":
            report.false_per_week <= FALSE_ALARMS_PER_WEEK,
        f"KPI-4 запас ≥ {LEAD_REQUIRED_H:.0f} год (найгірший {report.worst_lead_h})":
            bool(leads) and min(leads) >= LEAD_REQUIRED_H,
    })
    return report


def _rebuild(injection: Injection, fit_until: pd.Timestamp | None = None) -> pd.DataFrame:
    """Похідні ознаки для телеметрії з внесеною несправністю.

    Перераховувати треба все: несправність змінює напругу, і за нею — опір,
    розбіг комірок та решту. Підсунути детектору чисті похідні означало б
    перевірити не його, а себе.
    """
    from hems.diagnostics.signals import (
        battery_current_a,
        cell_signals,
        soc_per_kwh,
        string_asymmetry,
        stuck_runs,
        thermal_residual,
    )
    from hems.diagnostics.signals import resistance_trend

    base = injection.frame
    cells = cell_signals(base)
    out = pd.concat([base.drop(columns=["cells"]), cells], axis=1)
    out["battery_i"] = battery_current_a(base)
    out["string_asymmetry"] = string_asymmetry(base)
    moving = out["battery_i"] >= 2.0
    out["stuck_soc"] = stuck_runs(base["soc"], moving=moving).reindex(out.index).fillna(0.0)
    res = resistance_trend(base)
    out["resistance_ohm"] = (res.reindex(out.index.union(res.index)).ffill()
                             .reindex(out.index) if not res.empty else float("nan"))
    thermal = thermal_residual(base, None, fit_until)
    out["thermal_residual"] = thermal.reindex(out.index) if not thermal.empty else float("nan")
    fade = soc_per_kwh(base)
    out["soc_per_kwh"] = (fade.reindex(out.index.union(fade.index)).ffill()
                          .reindex(out.index) if not fade.empty else float("nan"))
    return out
