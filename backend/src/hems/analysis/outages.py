"""Виявлення реальних відключень у телеметрії та розрахунок потрібного резерву.

Під час відключення інвертор втрачає мережу й живить дім з АКБ. У телеметрії це
видно як нульова напруга мережі, тож окремий датчик не потрібен — відключення
відновлюються з того самого потоку, який ми й так пишемо.
"""

from __future__ import annotations

from dataclasses import dataclass, asdict
from datetime import datetime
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
        if v is not None and v < GRID_PRESENT_V:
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
