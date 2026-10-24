"""Профіль споживання домогосподарства за годиною доби.

Навіщо: прогноз, побудований на «середньому за останню годину», помиляється
щоразу, коли попереду інша частина доби. Саме так прогноз залишку заряду
промахнувся на 18 пунктів 18.10.2026 — він узяв спокійні 232 Вт нічного рівня
і розтягнув їх на вечірній пік, де насправді було майже 600 Вт.

Профіль рахується з накопиченої телеметрії й окремо тримає будні та вихідні:
у ці дні дім живе по-різному.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from statistics import mean

HOURS = 24
MIN_SAMPLES_PER_HOUR = 5  # менше — статистики немає, беремо загальне середнє


@dataclass(frozen=True)
class LoadProfile:
    """Середнє і «песимістичне» (p80) навантаження на кожну годину доби, Вт."""

    workday_mean: list[float]
    workday_p80: list[float]
    weekend_mean: list[float]
    weekend_p80: list[float]
    counts: list[int]
    overall_mean: float
    days: float

    def _pick(self, moment: datetime, conservative: bool) -> float:
        weekend = moment.weekday() >= 5
        series = (self.weekend_p80 if conservative else self.weekend_mean) if weekend \
            else (self.workday_p80 if conservative else self.workday_mean)
        value = series[moment.hour]
        return value if value > 0 else self.overall_mean

    def expected_w(self, start: datetime, end: datetime, conservative: bool = False) -> float:
        """Середнє очікуване навантаження на проміжку, Вт.

        `conservative=True` бере вищу з двох оцінок — p80 чи середнє — для планування
        резерву, щоб не пообіцяти більше, ніж батарея витягне.
        """
        if end <= start:
            return self._pick(start, conservative)
        weights: list[tuple[float, float]] = []
        cursor = start
        while cursor < end:
            nxt = min(end, (cursor + timedelta(hours=1)).replace(minute=0, second=0, microsecond=0))
            if nxt <= cursor:
                nxt = min(end, cursor + timedelta(hours=1))
            weights.append(((nxt - cursor).total_seconds() / 3600, self._pick(cursor, conservative)))
            cursor = nxt
        total = sum(w for w, _ in weights)
        return sum(w * v for w, v in weights) / total if total else self._pick(start, conservative)

    def energy_kwh(self, start: datetime, end: datetime, overhead_w: float = 0.0,
                   conservative: bool = False) -> float:
        hours = max(0.0, (end - start).total_seconds() / 3600)
        return (self.expected_w(start, end, conservative) + overhead_w) / 1000 * hours


def _percentile(values: list[float], q: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = min(len(ordered) - 1, int(round(q * (len(ordered) - 1))))
    return ordered[idx]


def build(rows: list[dict]) -> LoadProfile | None:
    """Профіль із телеметрії. None — поки даних замало навіть на одне середнє."""
    buckets: dict[tuple[bool, int], list[float]] = {}
    stamps: list[datetime] = []
    for r in rows:
        load = r.get("load_w")
        if load is None:
            continue
        moment = datetime.fromisoformat(r["ts"])
        stamps.append(moment)
        buckets.setdefault((moment.weekday() >= 5, moment.hour), []).append(float(load))

    if not stamps:
        return None
    overall = mean(v for vals in buckets.values() for v in vals)

    def series(weekend: bool, conservative: bool) -> list[float]:
        out = []
        for h in range(HOURS):
            vals = buckets.get((weekend, h), [])
            if len(vals) < MIN_SAMPLES_PER_HOUR:
                out.append(0.0)  # позначка «даних немає» — підміниться загальним середнім
                continue
            avg = mean(vals)
            # Обережна оцінка — не нижча за середнє: один великий викид тягне
            # середнє вгору, і тоді сам по собі p80 виявляється оптимістичнішим.
            out.append(round(max(_percentile(vals, 0.8), avg) if conservative else avg, 1))
        return out

    span = (max(stamps) - min(stamps)).total_seconds() / 86400
    return LoadProfile(
        workday_mean=series(False, conservative=False),
        workday_p80=series(False, conservative=True),
        weekend_mean=series(True, conservative=False),
        weekend_p80=series(True, conservative=True),
        counts=[len(buckets.get((False, h), [])) + len(buckets.get((True, h), [])) for h in range(HOURS)],
        overall_mean=round(overall, 1),
        days=round(span, 2),
    )
