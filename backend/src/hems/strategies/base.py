"""Контракт стратегії: на кожному кроці вона бачить стан і повертає команду інвертору.

Стратегія не змінює стан системи напряму — вона лише формує `InverterCommand`,
який далі проходить захисну оболонку й модель інвертора. Завдяки цьому ту саму
стратегію можна ганяти і в двійнику, і на реальному пілоті.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass

import pandas as pd

from hems.control.commands import InverterCommand


@dataclass(frozen=True)
class DecisionContext:
    now: pd.Timestamp
    pos: int  # позиція кроку в індексі сценарію
    soc_kwh: float
    soc_pct: float
    grid_ok: bool
    previous: InverterCommand | None  # що було задано на попередньому кроці
    # Скільки вже віддано з комірок за поточну календарну добу. Добова межа
    # циклів міряється по добі, а рішення ухвалюється її серединою.
    discharged_today_kwh: float = 0.0


class Strategy(ABC):
    """Базовий клас. `name` потрапляє в результати експериментів як підпис серії."""

    name: str = "strategy"

    def reset(self) -> None:
        """Скидає внутрішній стан перед новим прогоном. Правилам зазвичай не потрібно."""

    @abstractmethod
    def decide(self, ctx: DecisionContext) -> InverterCommand:
        """Команда інвертору на поточний крок."""
