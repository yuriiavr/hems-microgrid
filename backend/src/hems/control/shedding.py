"""Скидання навантаження: що вимикати під час відключення і в якому порядку.

Правило для кожного приладу задає власник, бо тільки він знає, без чого вдома
можна обійтись. Система вирішує лише одне: чи настав момент, коли вимикати
справді треба.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel

Rule = Literal["keep", "outage", "if_short"]

RULE_TEXT: dict[Rule, str] = {
    "keep": "не вимикати ніколи",
    "outage": "вимикати на час відключення",
    "if_short": "вимикати, якщо заряду не вистачає",
}


class Appliance(BaseModel):
    """Прилад під керуванням: правило задає власник, бо лише він знає,
    без чого вдома можна обійтись."""

    entity_id: str
    name: str
    rule: Rule = "keep"
    power_w: float = 0.0  # орієнтовна потужність — для оцінки виграшу


@dataclass(frozen=True)
class SheddingAction:
    entity_id: str
    name: str
    turn_off: bool
    reason: str


def plan(
    appliances: list[Appliance],
    outage_active: bool,
    charge_is_enough: bool | None,
    currently_on: set[str] | None = None,
) -> list[SheddingAction]:
    """Що зробити з кожним приладом просто зараз.

    Поза відключенням усе повертається у звичайний стан: система не має права
    тримати прилади вимкненими, коли потреби в цьому вже немає.
    """
    actions: list[SheddingAction] = []
    for a in appliances:
        if a.rule == "keep":
            continue
        if not outage_active:
            if currently_on is not None and a.entity_id not in currently_on:
                actions.append(SheddingAction(a.entity_id, a.name, False, "світло є — вмикаємо назад"))
            continue
        if a.rule == "outage":
            actions.append(SheddingAction(a.entity_id, a.name, True, "відключення: прилад у списку на скидання"))
        elif a.rule == "if_short" and charge_is_enough is False:
            actions.append(SheddingAction(a.entity_id, a.name, True, "заряду не вистачає до кінця відключення"))
    return actions


def saved_w(actions: list[SheddingAction], appliances: list[Appliance]) -> float:
    """Скільки ватів звільнить скидання — за орієнтовними потужностями приладів."""
    power = {a.entity_id: a.power_w for a in appliances}
    return sum(power.get(a.entity_id, 0.0) for a in actions if a.turn_off)
