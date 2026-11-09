"""Гнучкі навантаження: приладу важливо скільки енергії, а не коли саме.

Зарядка авто, бойлер, насос — їм байдуже, в яку годину вони отримають свої
кіловати. Саме цим вони цінні для СЕС: Growatt SPF не вміє віддавати в мережу,
тож надлишок сонця при повній батареї просто зникає — інвертор зменшує
генерацію. Гнучкий прилад — єдина адреса, куди цей надлишок можна подіти.

Прилад тут не «вимикається, коли треба економити» (це `shedding.py`), а
навпаки — вмикається, коли енергія дешева або дарма. Тому правила окремі.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal

from pydantic import BaseModel, Field

# sun_only — тільки з надлишку сонця: не буде сонця, не буде й заряду;
# anytime — коли дешевше: планувальник сам обере надлишок або нічну зону.
Source = Literal["sun_only", "anytime"]

SOURCE_TEXT: dict[Source, str] = {
    "sun_only": "тільки з надлишку сонця",
    "anytime": "коли дешевше (сонце або нічна зона)",
}


class FlexibleLoad(BaseModel):
    """Гнучке навантаження під керуванням через Home Assistant."""

    entity_id: str
    name: str
    power_kw: float = Field(3.0, gt=0, le=20)
    need_kwh: float = Field(10.0, ge=0, le=200)
    # До якої години потрібну енергію має бути подано. За замовчуванням — кінець
    # світлового дня, бо це єдиний термін, сумісний із «тільки з сонця»: з
    # ранковим терміном такий прилад не зарядився б ніколи. Кому потрібне авто
    # до ранку — ставить 7 і режим «коли дешевше», тоді працює нічна зона.
    by_hour: int = Field(21, ge=0, le=23)
    source: Source = "sun_only"
    enabled: bool = True


@dataclass(frozen=True)
class FlexAction:
    """Що зробити з гнучким приладом просто зараз."""

    entity_id: str
    name: str
    turn_on: bool
    reason: str


def deadline_position(
    index, by_hour: int, step_minutes: int
) -> int:
    """Номер кроку, до якого має бути подана енергія.

    Перший перетин години `by_hour` у межах горизонту. Якщо горизонт її не
    досягає, цілі в цьому плані немає — повертаємо всю довжину: прилад
    отримає енергію тоді, коли вона найдешевша, без жорсткого терміну.
    """
    for i, t in enumerate(index):
        if i > 0 and t.hour == by_hour and t.minute < step_minutes:
            return i
    return len(index)


def remaining_kwh(load: FlexibleLoad, delivered_kwh: float) -> float:
    """Скільки ще треба подати з урахуванням уже поданого за добу."""
    return max(0.0, load.need_kwh - max(0.0, delivered_kwh))


def actions_now(
    loads: list[FlexibleLoad],
    on_now: dict[str, bool],
    currently_on: set[str] | None = None,
) -> list[FlexAction]:
    """Різниця між планом на поточний крок і фактичним станом приладів.

    Повертаються лише ті прилади, яким справді треба змінити стан: кожне
    зайве перемикання реле — зношена техніка власника, а не наша.
    """
    actions: list[FlexAction] = []
    for load in loads:
        if not load.enabled:
            continue
        want = bool(on_now.get(load.entity_id, False))
        if currently_on is not None and want == (load.entity_id in currently_on):
            continue
        reason = ("план: є надлишок дешевої енергії" if want
                  else "план: дешевої енергії немає — чекаємо")
        actions.append(FlexAction(load.entity_id, load.name, want, reason))
    return actions


def window_summary(
    index, on: list[bool], step_minutes: int, power_kw: float
) -> dict:
    """Коли й скільки прилад отримає за планом — для інтерфейсу."""
    dt = step_minutes / 60
    runs: list[tuple[datetime, datetime]] = []
    start: datetime | None = None
    for t, flag in zip(index, on):
        if flag and start is None:
            start = t
        elif not flag and start is not None:
            runs.append((start, t))
            start = None
    if start is not None:
        runs.append((start, index[-1] + timedelta(minutes=step_minutes)))
    return {
        "hours": round(sum(on) * dt, 2),
        "kwh": round(sum(on) * dt * power_kw, 2),
        "windows": [{"from": a.isoformat(timespec="minutes"), "to": b.isoformat(timespec="minutes")}
                    for a, b in runs],
    }
