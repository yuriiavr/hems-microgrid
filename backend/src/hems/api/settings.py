"""Налаштування, які власник міняє з вебінтерфейсу.

Лежать окремо від `config/site.yaml`: той описує обладнання й залишається під git
із коментарями, а це — змінний стан, який править користувач.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from hems.control.flexible import FlexibleLoad
from hems.control.shedding import Appliance
from hems.control.voltage import VoltageLimits

from hems.config import load_config

DEFAULT_PATH = Path(__file__).resolve().parents[3] / "data" / "settings.json"


class UserSettings(BaseModel):
    # reserve_only — інвертор лише резерв на відключення, АКБ тримається зарядженою;
    # optimize — планувальник може розряджати АКБ заради тарифу, але не нижче резерву.
    mode: Literal["reserve_only", "optimize"] = "reserve_only"
    # off — контур мовчить; shadow — рахує й пише в журнал, нічого не змінюючи;
    # active — дозволено писати в регістри інвертора; запис обмежений
    # захисною оболонкою і межею записів на годину (див. hems.control.apply).
    control_mode: Literal["off", "shadow", "active"] = "shadow"
    tariff_kind: Literal["flat", "two_zone", "three_zone", "dynamic"] = "two_zone"
    base_price_uah: float = Field(4.32, gt=0)
    reserve_soc_pct: float = Field(30, ge=0, le=100)
    poll_interval_s: float = Field(10, ge=2, le=300)
    # Графік відключень: id постачальника з довідника config/providers.yaml і черга.
    outage_provider: str = ""
    outage_group: str = ""
    outage_refresh_minutes: int = Field(30, ge=5, le=360)

    # Сонячні панелі. Лежать тут, а не в site.yaml, бо це вибір власника: він
    # може їх поставити, добудувати другий масив або змінити кут — і не повинен
    # для цього правити файл у репозиторії. Поки pv_installed = False,
    # планувальник чесно рахує нульову генерацію.
    pv_installed: bool = False
    pv_peak_kw: float = Field(4.0, gt=0, le=100)
    # Кут нахилу від горизонту: 0 — пласко на землі, 90 — вертикально на стіні.
    pv_tilt_deg: float = Field(30, ge=0, le=90)
    # Азимут: 180 — на південь, 90 — на схід, 270 — на захід.
    pv_azimuth_deg: float = Field(180, ge=0, le=360)
    # Втрати масиву — забруднення, кабелі, розбіжність модулів.
    pv_system_losses: float = Field(0.14, ge=0, le=0.5)
    # Скільком кіловатам інвертор узагалі дає пройти з боку панелей.
    pv_mppt_max_kw: float = Field(6.0, gt=0, le=100)

    # Гнучкі навантаження: куди подіти надлишок сонця. Growatt SPF не віддає в
    # мережу, тож при повній батареї надлишок просто зникає — і єдине, що з ним
    # можна зробити, це ввімкнути прилад, якому байдуже, в яку годину працювати.
    flexible: list[FlexibleLoad] = []
    # off — нічого не чіпати; shadow — рахувати план у журнал;
    # active — справді вмикати прилади через Home Assistant.
    flex_mode: Literal["off", "shadow", "active"] = "shadow"

    # Годинник інвертора. Інвертор не знає про часові зони, тож після осіннього
    # переведення часу лишається на годину попереду, та й власний хід RTC з
    # часом розходиться. За цим годинником працюють вікна живлення й заряду
    # від мережі (програми 3–6).
    # Вимкнено за замовчуванням: запис у чуже обладнання дозволяє власник.
    clock_autosync: bool = False

    # Home Assistant: порожня адреса — інтеграція вимкнена.
    ha_url: str = ""
    ha_token: str = ""
    # off — нічого не чіпати; shadow — рахувати план скидання в журнал;
    # active — справді вимикати прилади під час відключень.
    shedding_mode: Literal["off", "shadow", "active"] = "shadow"

    # Захист по напрузі. Свідомо окремий від control_mode: це не оптимізація, а
    # захист обладнання, і власник має право дозволити його, не віддаючи
    # системі керування тарифом. shadow — лише журнал, видно, скільки разів
    # захист спрацював би; active — справді перемикає дім на АКБ.
    voltage_guard: Literal["off", "shadow", "active"] = "shadow"
    # Нижній поріг навмисне нижчий за 207 В (межа ДСТУ EN 50160): на пілоті
    # напруга буває нижче 207 В 4,6 % часу, і поріг на самій межі перемикав би
    # дім кілька разів на годину без потреби.
    voltage_trip_low_v: float = Field(200, ge=120, le=230)
    voltage_release_low_v: float = Field(215, ge=120, le=240)
    voltage_trip_high_v: float = Field(253, ge=240, le=300)
    voltage_release_high_v: float = Field(245, ge=230, le=290)
    voltage_trip_samples: int = Field(2, ge=1, le=20)
    voltage_release_s: int = Field(300, ge=0, le=3600)
    # Нижче цього заряду захист не вмикається: погана напруга краща за темряву.
    voltage_min_soc_pct: float = Field(20, ge=0, le=100)

    @property
    def voltage_limits(self) -> VoltageLimits:
        return VoltageLimits(
            trip_low_v=self.voltage_trip_low_v,
            release_low_v=self.voltage_release_low_v,
            trip_high_v=self.voltage_trip_high_v,
            release_high_v=self.voltage_release_high_v,
            trip_samples=self.voltage_trip_samples,
            release_s=self.voltage_release_s,
            min_soc_pct=self.voltage_min_soc_pct,
        )
    appliances: list[Appliance] = []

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
            pv_installed=cfg.pv.installed,
            pv_peak_kw=cfg.pv.peak_power_kw,
            pv_tilt_deg=cfg.pv.tilt_deg,
            pv_azimuth_deg=cfg.pv.azimuth_deg,
            pv_system_losses=cfg.pv.system_losses,
            pv_mppt_max_kw=cfg.pv.mppt_max_kw,
        )

    def save(self, path: Path | None = None) -> None:
        path = path or DEFAULT_PATH
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self.model_dump(), ensure_ascii=False, indent=1), encoding="utf-8")
