"""Налаштування, які власник міняє з вебінтерфейсу.

Лежать окремо від `config/site.yaml`: той описує обладнання й залишається під git
із коментарями, а це — змінний стан, який править користувач.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from hems.control.shedding import Appliance
from hems.integrations.gree import GreeDevice

from hems.config import load_config

DEFAULT_PATH = Path(__file__).resolve().parents[3] / "data" / "settings.json"


class UserSettings(BaseModel):
    # reserve_only — інвертор лише резерв на відключення, АКБ тримається зарядженою;
    # optimize — планувальник може розряджати АКБ заради тарифу, але не нижче резерву.
    mode: Literal["reserve_only", "optimize"] = "reserve_only"
    # off — контур мовчить; shadow — рахує й пише в журнал, нічого не змінюючи;
    # active — дозволено писати в регістри інвертора (поки не реалізовано).
    control_mode: Literal["off", "shadow", "active"] = "shadow"
    tariff_kind: Literal["flat", "two_zone", "three_zone", "dynamic"] = "two_zone"
    base_price_uah: float = Field(4.32, gt=0)
    reserve_soc_pct: float = Field(30, ge=0, le=100)
    poll_interval_s: float = Field(10, ge=2, le=300)
    # Графік відключень: id постачальника з довідника config/providers.yaml і черга.
    outage_provider: str = ""
    outage_group: str = ""
    outage_refresh_minutes: int = Field(30, ge=5, le=360)

    # Home Assistant: порожня адреса — інтеграція вимкнена.
    ha_url: str = ""
    ha_token: str = ""
    # off — нічого не чіпати; shadow — рахувати план скидання в журнал;
    # active — справді вимикати прилади під час відключень.
    shedding_mode: Literal["off", "shadow", "active"] = "shadow"
    appliances: list[Appliance] = []
    # Кондиціонери Gree додаються явно: у щільній забудові сканування
    # знаходить і сусідські, і керувати ними неприпустимо.
    gree_devices: list[GreeDevice] = []

    @classmethod
    def load(cls, path: Path | None = None) -> UserSettings:
        path = path or DEFAULT_PATH
        if path.exists():
            return cls.model_validate_json(path.read_text(encoding="utf-8"))
        cfg = load_config()  # перший запуск — беремо значення з site.yaml
        return cls(
            tariff_kind=cfg.tariff.kind,
            base_price_uah=cfg.tariff.base_price_uah,
            reserve_soc_pct=cfg.control.reserve_soc_pct,
        )

    def save(self, path: Path | None = None) -> None:
        path = path or DEFAULT_PATH
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self.model_dump(), ensure_ascii=False, indent=1), encoding="utf-8")
