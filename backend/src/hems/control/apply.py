"""Коли команду планувальника дозволено справді записати в інвертор.

Активне керування — єдине місце в системі, де програма змінює стан обладнання
власника. Тому рішення «писати» проходить чотири перевірки, і кожна з них може
його скасувати:

1. Режим. Поки власник не перевів контур у «active», не пишеться нічого.
2. Захисна оболонка. Команда приводиться до меж обладнання, і якщо її довелося
   виправляти — це записується в журнал разом із самим виправленням.
3. Різниця. Записуються лише ті регістри, значення яких справді інше: кожен
   запис — це цикл перезапису пам'яті інвертора, і дарма їх витрачати не варто.
4. Частота. Жорстка межа на кількість записів за годину — страхувальна сітка на
   випадок, якщо планувальник почне «дрижати» між режимами. Штраф за
   перемикання в цільовій функції має це гасити, але покладатися лише на нього,
   маючи справу з чужим обладнанням, не можна.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

from hems.control.commands import InverterCommand
from hems.control.safety import SafetyEnvelope
from hems.devices.growatt_spf import Holding


# Регістри, якими розпоряджається команда керування. Решти налаштувань
# інвертора система не торкається — вони належать власнику.
COMMAND_REGISTERS = (
    Holding.OUTPUT_PRIORITY,
    Holding.CHARGER_PRIORITY,
    Holding.BAT_LOW_TO_UTI,
    Holding.AC_TO_BAT,
    Holding.AC_CHARGE_CURRENT_A,
)


@dataclass(frozen=True)
class ApplyDecision:
    """Що вирішено зробити з командою і чому."""

    at: str
    write: bool
    reason: str
    registers: dict[int, int] = field(default_factory=dict)
    issues: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "at": self.at,
            "write": self.write,
            "reason": self.reason,
            "registers": {str(k): v for k, v in self.registers.items()},
            "issues": self.issues,
        }


class CommandApplier:
    """Тримає останній відомий стан регістрів і вирішує, що треба записати."""

    def __init__(self, safety: SafetyEnvelope, max_writes_per_hour: int = 12):
        self.safety = safety
        self.max_writes_per_hour = max_writes_per_hour
        self.state: dict[Holding, int] = {}
        self._recent: deque[datetime] = deque()

    def observe(self, holding: dict[int, int]) -> None:
        """Прийняти справжній стан регістрів, прочитаний з інвертора.

        Власник міняє налаштування з панелі інвертора, тож зовнішнє зчитування
        головніше за наші припущення про те, що там стоїть.
        """
        for reg in COMMAND_REGISTERS:
            if reg in holding:
                self.state[reg] = holding[reg]

    def _writes_last_hour(self, now: datetime) -> int:
        while self._recent and now - self._recent[0] > timedelta(hours=1):
            self._recent.popleft()
        return len(self._recent)

    def decide(
        self, now: datetime, cmd: InverterCommand, mode: str,
        *, override: Callable[[dict[Holding, int]], dict[Holding, int]] | None = None,
    ) -> ApplyDecision:
        """Рішення щодо команди планувальника.

        `override` — поправка, яку накладає захист: економічний план не має
        права вернути дім на мережу, поки напруга в ній небезпечна.
        """
        safe, issues = self.safety.enforce(cmd)
        wanted = safe.register_values()
        ok = "команда відрізняється від стану інвертора — пишемо"
        if override is not None:
            corrected = override(wanted)
            if corrected != wanted:
                ok = "план із поправкою захисту по напрузі — пишемо"
                wanted = corrected
        return self._gate(now, wanted, mode, ok=ok, issues=issues)

    def decide_registers(
        self, now: datetime, registers: dict[Holding, int], mode: str, *, ok: str,
    ) -> ApplyDecision:
        """Те саме для готових значень регістрів, без команди планувальника.

        Цим ходить захист по напрузі: він не формує режим роботи, а ставить два
        конкретні регістри — джерело живлення й заборону заряду. Захисну
        оболонку тут не застосовуємо: вона перевіряє пороги SOC і струм заряду,
        яких у цих значеннях немає. Решта запобіжників — ті самі.
        """
        return self._gate(now, registers, mode, ok=ok, issues=[])

    def _gate(
        self, now: datetime, wanted: dict[Holding, int], mode: str, *,
        ok: str, issues: list[str],
    ) -> ApplyDecision:
        changed = {reg: v for reg, v in wanted.items() if self.state.get(reg) != v}

        def result(write: bool, reason: str) -> ApplyDecision:
            return ApplyDecision(
                at=now.isoformat(timespec="seconds"), write=write, reason=reason,
                registers={int(k): v for k, v in changed.items()}, issues=issues,
            )

        if mode != "active":
            return result(False, "тіньовий режим — у регістри не пишемо")
        if not changed:
            return result(False, "в інверторі вже стоять потрібні значення")
        if self._writes_last_hour(now) >= self.max_writes_per_hour:
            return result(False, f"межа {self.max_writes_per_hour} записів на годину вичерпана")
        return result(True, ok)

    def confirm(self, now: datetime, written: dict[int, int]) -> None:
        """Зафіксувати успішний запис: він стає новим відомим станом."""
        self._recent.append(now)
        for reg, value in written.items():
            self.state[Holding(reg)] = value
