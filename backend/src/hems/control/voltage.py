"""Захист дому від поганої напруги в мережі.

Навіщо це окремо від планувальника. Планувальник вирішує, звідки живитися,
з огляду на ціну й найближче відключення, і прокидається раз на пів години.
Напруга стільки не чекає: на пілоті 03.11.2026 вона просіла до 122 В і
трималася нижче 180 В вісім хвилин. У режимі UTI інвертор просто пропускає
мережу в будинок — заміряно, що вхід і вихід у ці хвилини збігалися до
десятої вольта, тобто 122 В прийшли прямо в розетки. Від такої напруги
страдають не електроніка, а мотори: компресор холодильника не запускається і
продовжує тягати пусковий струм, доки не згорить обмотка.

Сам інвертор має на це лише грубу відповідь, і обидва його варіанти погані:
APL терпить до 90 В (тобто пропускає все), UPS рубає на 170 В — порогом,
зашитим у прошивку, без гістерезису й без знання про заряд АКБ. Цей модуль
робить те саме, але з порогами власника, витримкою на повернення та журналом.

Автомат має два стани і не робить нічого, крім переходів між ними:

    НОРМА ──(напруга погана `trip_samples` проб підряд)──> ЗАХИСТ
    ЗАХИСТ ──(напруга в межах `release_s` секунд підряд)──> НОРМА

Головне правило, через яке захист не стає небезпечнішим за проблему: світло
важливіше за його якість. Якщо заряду в АКБ немає, захист не вмикається, а
якщо він вичерпався під час захисту — дім повертається на погану мережу.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Literal

from hems.devices.growatt_spf import ChargerPriority, Holding, OutputPriority

# Межі, в яких постачальник зобовʼязаний тримати напругу: 230 В ±10 %
# (ДСТУ EN 50160). Поза ними ми вже маємо право вважати мережу несправною.
NOMINAL_V = 230.0
STANDARD_MIN_V = 207.0
STANDARD_MAX_V = 253.0

# Попередження інвертора, яке він супроводжує звуковим сигналом, коли не може
# віддати потужність через поганий вхід. Самого його для рішення не досить:
# те саме попередження зʼявляється від перевантаження й перегріву, а в цих
# випадках перехід на батарею нічого не лікує. Тож воно працює лише як
# підтвердження до вже поганої напруги — зате миттєве, без витримки.
DERATING_WARNING = "Output power derating"

GuardState = Literal["normal", "protect"]


@dataclass(frozen=True)
class VoltageLimits:
    """Пороги захисту. Належать власнику, тож приходять з налаштувань.

    Пороги спрацювання і повернення різні навмисне: мережа в просіданні
    «дрижить» (03.11 о 10:52 вона стрибала 172 → 186 → 176 В за 40 с), і без
    гістерезису захист перемикав би дім туди-сюди десятки разів на годину.
    """

    trip_low_v: float = 200.0
    release_low_v: float = 215.0
    trip_high_v: float = 253.0
    release_high_v: float = 245.0
    trip_samples: int = 2
    release_s: float = 300.0
    # Нижче цього заряду захист не вмикається: погана напруга краща за темряву.
    min_soc_pct: float = 20.0

    def is_bad(self, volts: float) -> bool:
        return volts < self.trip_low_v or volts > self.trip_high_v

    def is_good(self, volts: float) -> bool:
        return self.release_low_v <= volts <= self.release_high_v


@dataclass(frozen=True)
class GuardEvent:
    """Перехід автомата — рядок журналу і, можливо, запис у регістри."""

    at: str
    kind: Literal["trip", "release", "blocked", "forced_release"]
    reason: str
    grid_v: float
    soc_pct: float
    registers: dict[int, int] = field(default_factory=dict)
    # Що стояло в інверторі до спрацювання. Мусить переживати перезапуск
    # служби: без цього захист після перезапуску «повертав» би дім у той самий
    # захисний режим і вже ніколи не віддав живлення мережі.
    restore: dict[int, int] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {
            "at": self.at,
            "kind": self.kind,
            "reason": self.reason,
            "grid_v": round(self.grid_v, 1),
            "soc_pct": round(self.soc_pct, 1),
            "registers": {str(k): v for k, v in self.registers.items()},
            "restore": {str(k): v for k, v in self.restore.items()},
        }


# Що захист ставить в інверторі: живлення з АКБ і жодного заряду з мережі.
# Друге не менш важливе за перше — саме власний заряд на 1,1 кВт додавив
# напругу з 217 до 122 В 03.11 о 14:42, бо інвертор міряє її на своїх клемах.
PROTECT_REGISTERS: dict[Holding, int] = {
    Holding.OUTPUT_PRIORITY: int(OutputPriority.SBU),
    Holding.CHARGER_PRIORITY: int(ChargerPriority.OSO),
}


class VoltageGuard:
    """Автомат захисту. Нічого не читає й не пише — лише вирішує."""

    def __init__(self, limits: VoltageLimits | None = None):
        self.limits = limits or VoltageLimits()
        self.state: GuardState = "normal"
        self.since: datetime | None = None
        self.trips = 0
        self._bad_samples = 0
        self._good_since: datetime | None = None
        self._blocked_logged = False
        # Що стояло в інверторі до спрацювання — щоб повернути саме це, а не
        # наші уявлення про «правильний» режим.
        self._restore: dict[Holding, int] = {}
        # Режим власника, який ми бачимо, поки захист не працює. Запам'ятовувати
        # його лише в мить спрацювання ненадійно: якщо саме тоді зчитування
        # застаріле або його нема, повертати буде нічого.
        self._baseline: dict[Holding, int] = {}

    def observe_normal(self, holding: dict[int, int]) -> None:
        """Поки мережа справна — тримати в пам'яті режим, який обрав власник.

        Викликається щоцикла в стані «норма». У стані захисту не викликається:
        інакше за режим власника взявся б наш же захисний режим.
        """
        if self.state != "normal":
            return
        for reg in PROTECT_REGISTERS:
            if int(reg) in holding:
                self._baseline[reg] = holding[int(reg)]

    def resume(self, since: datetime | None, restore: dict[int, int]) -> None:
        """Повернутися в стан захисту після перезапуску служби.

        Інвертор зберігає записані регістри, тож після перезапуску дім і далі
        живиться з АКБ. Якщо не відновити стан, автомат вважав би це нормою:
        події повернення не буде, а наступне спрацювання запише як «те, що
        стояло до нього», уже власний захисний режим — і мережу дім не
        отримає, доки інвертор сам не впреться в поріг програми 37.
        """
        self.state = "protect"
        self.since = since
        self._restore = {Holding(int(r)): v for r, v in restore.items()}
        self._bad_samples = 0
        self._good_since = None

    # ── стан ──────────────────────────────────────────────────────────────

    @property
    def active(self) -> bool:
        return self.state == "protect"

    def status(self, now: datetime | None = None) -> dict[str, Any]:
        held_s = None
        if self.since is not None and now is not None:
            held_s = (now - self.since).total_seconds()
        return {
            "state": self.state,
            "since": self.since.isoformat(timespec="seconds") if self.since else None,
            "held_s": held_s,
            "trips": self.trips,
            "limits": {
                "trip_low_v": self.limits.trip_low_v,
                "release_low_v": self.limits.release_low_v,
                "trip_high_v": self.limits.trip_high_v,
                "release_high_v": self.limits.release_high_v,
                "trip_samples": self.limits.trip_samples,
                "release_s": self.limits.release_s,
                "min_soc_pct": self.limits.min_soc_pct,
            },
            "restore": {str(k): v for k, v in self._restore.items()},
        }

    def override(self, registers: dict[Holding, int]) -> dict[Holding, int]:
        """Накласти захист на команду планувальника.

        Поки захист тримає дім на батареї, економіка не має права це скасувати:
        планувальник оптимізує гроші, а тут мова про цілість обладнання.
        Пороги SOC лишаємо планувальникові — захист чіпає лише джерело.
        """
        if not self.active:
            return registers
        return {**registers, **PROTECT_REGISTERS}

    # ── рішення ───────────────────────────────────────────────────────────

    def _trip(self, now: datetime, volts: float, soc: float, reason: str, holding: dict[int, int]) -> GuardEvent:
        # Беремо збережений режим власника; свіже зчитування — лише доповнення
        # для регістрів, яких у ньому немає. І жодного разу не записуємо як
        # «режим власника» значення, що дорівнює нашому захисному: саме так
        # захист одного разу отруїв собі дані й перестав віддавати мережу.
        self._restore = {
            reg: v for reg, v in {
                **{reg: holding[int(reg)] for reg in PROTECT_REGISTERS if int(reg) in holding},
                **self._baseline,
            }.items()
            if v != PROTECT_REGISTERS[reg]
        }
        self.state = "protect"
        self.since = now
        self.trips += 1
        self._bad_samples = 0
        self._good_since = None
        return GuardEvent(
            at=now.isoformat(timespec="seconds"), kind="trip", reason=reason,
            grid_v=volts, soc_pct=soc,
            registers={int(k): v for k, v in PROTECT_REGISTERS.items()},
            restore={int(k): v for k, v in self._restore.items()},
        )

    def _back_to_normal(
        self, now: datetime, volts: float, soc: float,
        kind: Literal["release", "forced_release"], reason: str,
    ) -> GuardEvent:
        registers = {int(k): v for k, v in self._restore.items()}
        self.state = "normal"
        self.since = now
        self._baseline = dict(self._restore)
        self._restore = {}
        self._bad_samples = 0
        self._good_since = None
        self._blocked_logged = False
        return GuardEvent(
            at=now.isoformat(timespec="seconds"), kind=kind, reason=reason,
            grid_v=volts, soc_pct=soc, registers=registers,
        )

    def decide(
        self,
        now: datetime,
        grid_v: float | None,
        soc_pct: float | None,
        warnings: list[str] | None = None,
        holding: dict[int, int] | None = None,
    ) -> GuardEvent | None:
        """Один крок автомата. None — стан не змінився, робити нічого."""
        if grid_v is None or soc_pct is None:
            # Без зчитування рішення немає. Стан тримаємо: якщо захист уже
            # працює, дім і далі живиться з АКБ — це безпечна сторона.
            return None

        holding = holding or {}
        derating = DERATING_WARNING in (warnings or [])

        if self.state == "normal":
            if not self.limits.is_bad(grid_v):
                self._bad_samples = 0
                return None

            if soc_pct < self.limits.min_soc_pct:
                if self._blocked_logged:
                    return None
                self._blocked_logged = True
                return GuardEvent(
                    at=now.isoformat(timespec="seconds"), kind="blocked",
                    reason=(f"напруга {grid_v:.0f} В, але заряду {soc_pct:.0f} % мало "
                            f"(треба від {self.limits.min_soc_pct:.0f} %) — лишаємо дім на мережі"),
                    grid_v=grid_v, soc_pct=soc_pct,
                )

            self._bad_samples += 1
            # Інвертор уже сигналізує, що не тягне через вхід, і напруга поза
            # нормою — чекати підтверджень немає сенсу.
            if derating and not STANDARD_MIN_V <= grid_v <= STANDARD_MAX_V:
                return self._trip(
                    now, grid_v, soc_pct,
                    f"напруга {grid_v:.0f} В і сигнал інвертора «{DERATING_WARNING}»",
                    holding,
                )
            if self._bad_samples >= self.limits.trip_samples:
                side = "просіла до" if grid_v < self.limits.trip_low_v else "піднялася до"
                return self._trip(
                    now, grid_v, soc_pct,
                    f"напруга {side} {grid_v:.0f} В {self._bad_samples} проби підряд",
                    holding,
                )
            return None

        # Захист працює.
        if soc_pct < self.limits.min_soc_pct:
            return self._back_to_normal(
                now, grid_v, soc_pct, "forced_release",
                f"заряд упав до {soc_pct:.0f} % — повертаємо дім на мережу, "
                f"хоч там {grid_v:.0f} В: світло важливіше за його якість",
            )

        if not self.limits.is_good(grid_v):
            self._good_since = None
            return None

        if self._good_since is None:
            self._good_since = now
            return None
        held = (now - self._good_since).total_seconds()
        if held >= self.limits.release_s:
            return self._back_to_normal(
                now, grid_v, soc_pct, "release",
                f"напруга трималася в межах {held / 60:.0f} хв — повертаємо живлення з мережі",
            )
        return None
