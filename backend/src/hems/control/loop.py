"""Контур керування: коли дозволяти заряд АКБ від мережі.

Інвертор уміє лише статичне вікно заряду — або завжди дозволено, або завжди ні.
Обидва варіанти погані: перший купує енергію за денним тарифом, другий лишає
батарею розрядженою після денного відключення. На даних пілоту видно, що другий
справді небезпечний: у 5 випадках із 10 наступне відключення приходило раніше,
ніж відкрилось би нічне вікно.

Контур вирішує щоразу заново, бо знає те, чого інвертор не знає: офіційний
графік відключень і звички споживання. Правило просте й у такому порядку:
безпека, потім ціна.
"""

from __future__ import annotations

from dataclasses import dataclass, asdict
from datetime import datetime
from typing import Any

from hems.analysis.energy import battery_draw_w, soc_drop_pct
from hems.analysis.profile import LoadProfile

SAFETY_MARGIN_PCT = 5.0  # запас понад розрахунок: профіль не знає про чайник


@dataclass(frozen=True)
class ControlDecision:
    at: str
    charge: bool
    reason: str
    soc_pct: float | None
    required_soc_pct: float | None
    cheap_hour: bool
    outage_now: bool
    window_start: str | None
    window_end: str | None

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def required_soc_for_window(
    start: datetime,
    end: datetime,
    profile: LoadProfile | None,
    fallback_load_w: float,
    fixed_w: float,
    efficiency: float,
    usable_kwh: float,
    cutoff_pct: float,
) -> float:
    """Скільки заряду треба на початок вікна, щоб пережити його до кінця."""
    load = profile.expected_w(start, end, conservative=True) if profile else fallback_load_w
    hours = max(0.0, (end - start).total_seconds() / 3600)
    drop = soc_drop_pct(battery_draw_w(load, fixed_w, efficiency), hours, usable_kwh)
    return min(100.0, cutoff_pct + drop + SAFETY_MARGIN_PCT)


def decide(
    now: datetime,
    soc_pct: float | None,
    outage_now: bool,
    next_window: tuple[datetime, datetime] | None,
    cheap_hours: set[int],
    profile: LoadProfile | None,
    fallback_load_w: float,
    fixed_w: float,
    efficiency: float,
    usable_kwh: float,
    cutoff_pct: float,
    full_pct: float = 99.0,
) -> ControlDecision:
    """Чи дозволяти зараз заряд від мережі."""
    required = None
    if next_window is not None:
        required = round(required_soc_for_window(
            *next_window, profile, fallback_load_w, fixed_w, efficiency, usable_kwh, cutoff_pct), 1)
    cheap = now.hour in cheap_hours

    def result(charge: bool, reason: str) -> ControlDecision:
        return ControlDecision(
            at=now.isoformat(timespec="minutes"), charge=charge, reason=reason,
            soc_pct=soc_pct, required_soc_pct=required, cheap_hour=cheap, outage_now=outage_now,
            window_start=next_window[0].isoformat(timespec="minutes") if next_window else None,
            window_end=next_window[1].isoformat(timespec="minutes") if next_window else None,
        )

    if outage_now:
        return result(False, "відключення триває — заряджати нічим")
    if soc_pct is None:
        return result(True, "заряд невідомий — лишаємо як є, безпечніше заряджати")
    if required is not None and soc_pct < required:
        return result(True, f"бракує заряду на вікно {next_window[0]:%H:%M}: треба {required} %, є {soc_pct} %")
    if soc_pct >= full_pct:
        return result(False, "батарея повна")
    if cheap:
        return result(True, "дешева зона — доливаємо")
    return result(False, "заряду вистачає, а година дорога — чекаємо на дешеву зону")
