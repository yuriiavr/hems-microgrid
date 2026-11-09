"""Перерахунок потужності в заряд із поправкою на приховане споживання інвертора.

Growatt SPF частину живлення бере з АКБ повз власний датчик струму, тож регістр
потужності батареї занижує витрату. Міра поправки виміряна на пілоті й винесена
в конфігурацію: у спокої та під інвертуванням вона різна.

Під інвертуванням витрата не стала: регресія по 32 056 пробах роботи від АКБ
(05.11.2026, R² = 0.975) дає `з АКБ = 32 Вт + навантаження / 0.959`. Попередня
модель додавала сталі 116 Вт незалежно від навантаження — вона збігається з
реальністю лише при ~2 кВт, а на типових для дому 150–350 Вт завищує витрату
в п'ять-вісім разів і відповідно занижує автономність.
"""

from __future__ import annotations


def battery_draw_w(load_w: float, fixed_w: float, efficiency: float = 1.0) -> float:
    """Скільки насправді тягнеться з АКБ, коли інвертор живить дім.

    `fixed_w` — власне споживання інвертора, яке не залежить від навантаження;
    `efficiency` — ККД перетворення, через який проходить саме навантаження.
    """
    return fixed_w + max(0.0, load_w) / max(efficiency, 1e-6)


def soc_drop_pct(draw_w: float, hours: float, usable_kwh: float) -> float:
    """На скільки відсотків просяде заряд за `hours` при сталій витраті."""
    if usable_kwh <= 0 or hours <= 0 or draw_w <= 0:
        return 0.0
    return draw_w / 1000 * hours / usable_kwh * 100


def runtime_hours(soc_pct: float, cutoff_pct: float, draw_w: float, usable_kwh: float) -> float | None:
    """Скільки протримає АКБ до відсічки. None — коли витрати немає."""
    if draw_w <= 0 or usable_kwh <= 0:
        return None
    available = max(0.0, (soc_pct - cutoff_pct) / 100 * usable_kwh)
    return available / (draw_w / 1000)


def soc_after_idle(soc_pct: float, hours: float, idle_w: float, usable_kwh: float) -> float:
    """Заряд через `hours` спокою з мережею.

    Навіть коли дім живиться від мережі, інвертор продовжує тягти з батареї —
    за ніч це помітні відсотки, і прогноз на майбутнє вікно без цього бреше.
    """
    return max(0.0, soc_pct - soc_drop_pct(idle_w, hours, usable_kwh))


def runtime_with_profile(
    soc_pct: float,
    cutoff_pct: float,
    usable_kwh: float,
    start,
    load_at,
    fixed_w: float,
    efficiency: float = 1.0,
    step_minutes: int = 15,
    max_hours: float = 48,
) -> float | None:
    """Скільки протримає АКБ, коли навантаження міняється за годиною доби.

    Крокуємо по чверть години й списуємо фактичне очікуване споживання: множити
    одне середнє на весь інтервал не можна — саме так прогноз і помиляється,
    коли попереду вечірній пік.
    """
    from datetime import timedelta

    if usable_kwh <= 0:
        return None
    available = max(0.0, (soc_pct - cutoff_pct) / 100 * usable_kwh)
    if available <= 0:
        return 0.0

    dt = step_minutes / 60
    moment, elapsed = start, 0.0
    while elapsed < max_hours:
        draw_kw = battery_draw_w(load_at(moment), fixed_w, efficiency) / 1000
        if draw_kw <= 0:
            return None
        if available <= draw_kw * dt:
            return round(elapsed + available / draw_kw, 3)
        available -= draw_kw * dt
        elapsed += dt
        moment = moment + timedelta(hours=dt)
    return max_hours
