"""Виявлення реальних відключень у телеметрії та розрахунок потрібного резерву.

Під час відключення інвертор втрачає мережу й живить дім з АКБ. У телеметрії це
видно як нульова напруга мережі, тож окремий датчик не потрібен — відключення
відновлюються з того самого потоку, який ми й так пишемо.
"""

from __future__ import annotations

from dataclasses import dataclass, asdict
from datetime import datetime, timedelta
from typing import Any

GRID_PRESENT_V = 150.0  # нижче цього вважаємо, що мережі немає
MIN_SAMPLES = 2  # поодинокий викид не вважаємо відключенням


@dataclass(frozen=True)
class Outage:
    start: str
    end: str | None
    minutes: float
    soc_start: float | None
    soc_end: float | None
    soc_used_pct: float | None
    energy_kwh: float
    avg_load_w: float
    ongoing: bool

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def _ts(row: dict) -> datetime:
    return datetime.fromisoformat(row["ts"])


def _summarise(block: list[dict], ongoing: bool) -> Outage:
    start, end = _ts(block[0]), _ts(block[-1])
    minutes = (end - start).total_seconds() / 60

    # Енергія з АКБ: інтегруємо потужність розряду (додатна) по фактичних інтервалах.
    energy_wh = 0.0
    for a, b in zip(block, block[1:]):
        dt_h = (_ts(b) - _ts(a)).total_seconds() / 3600
        w = [v for v in (a.get("battery_w"), b.get("battery_w")) if v is not None]
        if w and dt_h > 0:
            energy_wh += max(0.0, sum(w) / len(w)) * dt_h

    loads = [r["load_w"] for r in block if r.get("load_w") is not None]
    socs = [r["soc"] for r in block if r.get("soc") is not None]
    soc_start, soc_end = (socs[0], socs[-1]) if socs else (None, None)
    return Outage(
        start=block[0]["ts"],
        end=None if ongoing else block[-1]["ts"],
        minutes=round(minutes, 1),
        soc_start=soc_start,
        soc_end=soc_end,
        soc_used_pct=None if soc_start is None else round(soc_start - soc_end, 1),
        energy_kwh=round(energy_wh / 1000, 3),
        avg_load_w=round(sum(loads) / len(loads), 1) if loads else 0.0,
        ongoing=ongoing,
    )


def detect(rows: list[dict]) -> list[Outage]:
    """Відключення у хронологічному зрізі телеметрії."""
    outages: list[Outage] = []
    block: list[dict] = []
    for row in rows:
        v = row.get("grid_v")
        if v is None:
            # Неповне зчитування (блок регістрів не відповів): стан мережі невідомий.
            # Пропускаємо рядок, а не обриваємо відключення — інакше один збій
            # опитування розріже одну подію на дві й зіпсує всю статистику.
            continue
        if v < GRID_PRESENT_V:
            block.append(row)
        else:
            if len(block) >= MIN_SAMPLES:
                outages.append(_summarise(block, ongoing=False))
            block = []
    if len(block) >= MIN_SAMPLES:
        outages.append(_summarise(block, ongoing=True))
    return outages


def recommend_reserve_pct(
    outages: list[Outage], usable_kwh: float, cutoff_pct: float, cover: float = 0.9
) -> dict[str, Any]:
    """Який резерв покрив би задану частку зафіксованих відключень.

    Рахуємо від реально витраченої енергії, а не від паспортних цифр: резерв має
    покрити відключення плюс відсічку інвертора, нижче якої розряд неможливий.
    """
    done = [o for o in outages if not o.ongoing and o.energy_kwh > 0]
    if not done or usable_kwh <= 0:
        return {"outages": len(done), "reserve_pct": None, "covered": None,
                "longest_minutes": None, "worst_kwh": None}

    energies = sorted(o.energy_kwh for o in done)
    idx = min(len(energies) - 1, int(round(cover * (len(energies) - 1))))
    target_kwh = energies[idx]
    reserve = cutoff_pct + target_kwh / usable_kwh * 100
    return {
        "outages": len(done),
        "reserve_pct": round(min(100.0, reserve), 1),
        "covered": cover,
        "longest_minutes": max(o.minutes for o in done),
        "worst_kwh": energies[-1],
        "median_kwh": energies[len(energies) // 2],
    }


def summarise(outages: list[Outage], usable_kwh: float, cutoff_pct: float) -> dict[str, Any]:
    """Зведення по зафіксованих відключеннях для сторінки статистики.

    `by_hour` — скільки разів світла не було в кожну годину доби: саме з цього
    видно, що відключення ходять у передбачувані вікна, а не рівномірно.
    """
    done = [o for o in outages if not o.ongoing]
    by_hour = [0] * 24
    for o in done:
        start = datetime.fromisoformat(o.start)
        end = datetime.fromisoformat(o.end) if o.end else start
        hour = start.replace(minute=0, second=0, microsecond=0)
        while hour < end:
            by_hour[hour.hour] += 1
            hour += timedelta(hours=1)

    if not done:
        return {"count": 0, "total_minutes": 0, "avg_minutes": 0, "longest_minutes": 0,
                "energy_kwh": 0.0, "worst_kwh": 0.0, "median_kwh": 0.0,
                "by_hour": by_hour, "usable_kwh": round(usable_kwh, 2), "cutoff_pct": cutoff_pct}

    minutes = [o.minutes for o in done]
    energies = sorted(o.energy_kwh for o in done)
    return {
        "count": len(done),
        "total_minutes": round(sum(minutes)),
        "avg_minutes": round(sum(minutes) / len(minutes)),
        "longest_minutes": round(max(minutes)),
        "energy_kwh": round(sum(energies), 2),
        "worst_kwh": energies[-1],
        "median_kwh": energies[len(energies) // 2],
        "by_hour": by_hour,
        "usable_kwh": round(usable_kwh, 2),
        "cutoff_pct": cutoff_pct,
    }


def classify_ongoing(
    start: datetime, now: datetime, windows: list[tuple[datetime, datetime]]
) -> tuple[str, datetime | None]:
    """Планове відключення чи аварійне, і коли на нього чекати кінця.

    Планове впізнається за збігом із офіційним вікном: тоді кінець відомий.
    Аварійне в графіку не значиться, і коли дадуть світло — невідомо нікому,
    тож система мусить поводитись обережніше, а не вдавати, що все гаразд.
    """
    for w_start, w_end in windows:
        # Оператор рідко вимикає хвилина в хвилину, тож допускаємо піврічний зсув
        if w_start - timedelta(minutes=30) <= start <= w_end and now < w_end + timedelta(minutes=30):
            return "planned", w_end
    return "emergency", None


def assumed_end(start: datetime, history: list[Outage], quantile: float = 0.8) -> datetime | None:
    """Коли орієнтовно скінчиться аварійне відключення — за минулими випадками."""
    done = sorted(o.minutes for o in history if not o.ongoing)
    if not done:
        return None
    idx = min(len(done) - 1, int(round(quantile * (len(done) - 1))))
    return start + timedelta(minutes=done[idx])
