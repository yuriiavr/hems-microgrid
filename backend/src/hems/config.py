"""Конфігурація системи: параметри об'єкта, обладнання, тарифу та керування."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel

DEFAULT_CONFIG_PATH = Path(__file__).resolve().parents[2] / "config" / "site.yaml"


class SiteConfig(BaseModel):
    name: str = "Домогосподарство"
    latitude: float = 50.45
    longitude: float = 30.52
    altitude_m: float = 179.0
    timezone: str = "Europe/Kyiv"


class PVConfig(BaseModel):
    # На пілоті панелей немає, тож PV — суто модельний компонент: решта полів описує
    # сценарій для симуляцій, а не фактичне обладнання. Код, що працює з реальною
    # телеметрією, має за цим прапорцем знати, що нуль на входах PV — норма, а не аварія.
    installed: bool = False
    peak_power_kw: float = 4.0
    tilt_deg: float = 30.0
    azimuth_deg: float = 180.0
    temp_coeff_per_c: float = -0.004
    system_losses: float = 0.14
    mppt_max_kw: float = 6.0


class BatteryConfig(BaseModel):
    model: str = "Dyness DL5.0C"
    capacity_kwh: float = 5.12
    nominal_voltage_v: float = 51.2
    max_charge_current_a: float = 50.0
    max_discharge_current_a: float = 100.0
    charge_efficiency: float = 0.97
    discharge_efficiency: float = 0.97
    soc_cutoff_pct: float = 10.0
    soc_max_pct: float = 100.0
    price_uah: float = 45_000.0
    cycle_life: int = 6000

    @property
    def max_charge_kw(self) -> float:
        return self.max_charge_current_a * self.nominal_voltage_v / 1000

    @property
    def max_discharge_kw(self) -> float:
        return self.max_discharge_current_a * self.nominal_voltage_v / 1000

    @property
    def cycle_cost_uah(self) -> float:
        """Вартість одного еквівалентного повного циклу."""
        return self.price_uah / self.cycle_life


class InverterConfig(BaseModel):
    model: str = "Growatt SPF 6000 ES Plus"
    rated_power_kw: float = 6.0
    inverter_efficiency: float = 0.959  # виміряно на пілоті, не з даташита
    charger_efficiency: float = 0.92
    mppt_efficiency: float = 0.98
    idle_power_kw: float = 0.05
    # Приховане споживання з АКБ: інвертор бере його повз власний датчик струму,
    # тож регістр потужності батареї занижує витрату. Виміряно на пілоті 20.10.2026
    # за дрейфом SOC — у спокої та під інвертуванням воно різне.
    battery_idle_w: float = 23.0
    inverting_fixed_w: float = 32.0
    max_ac_charge_current_a: float = 80.0
    grid_max_kw: float = 7.0


class HouseholdConfig(BaseModel):
    daily_energy_kwh: float = 10.0
    critical_load_kw: float = 0.3


class OutageConfig(BaseModel):
    winter_day_probability: float = 0.6
    summer_day_probability: float = 0.2
    emergency_per_week: float = 0.5
    announce_hour: int = 18


class TariffConfig(BaseModel):
    kind: Literal["flat", "two_zone", "three_zone", "dynamic"] = "two_zone"
    base_price_uah: float = 4.32


class ControlConfig(BaseModel):
    step_minutes: int = 15
    horizon_hours: int = 36
    replan_minutes: int = 60
    # Наскільки SOC може розійтися з планом, перш ніж агент перепланує
    replan_soc_tolerance_pct: float = 5.0
    reserve_soc_pct: float = 30.0
    initial_soc_pct: float = 60.0
    # Штрафи цільової функції оптимізатора
    switch_cost_uah: float = 1.0
    unserved_penalty_uah_per_kwh: float = 500.0
    # Ціна виходу під резерв. Резерв лишається м'якою межею: під час довгого
    # відключення батарея мусить мати право піти нижче, щоб живити дім — для
    # цього він і є. Але поки мережа є, вийти під резерв можна тільки заради
    # різниці цін, а на це резерв не для того. Тому ціна навмисно вища за
    # будь-який тарифний спред (пік тризонного проти ночі — близько 4.3
    # грн/кВт·год) і на порядок нижча за штраф за недопостачання: спершу
    # світло в домі, потім резерв, потім гроші. При 1 грн/кВт·год·год
    # тризонний тариф викуповував резерв і покриття падало до 94.7 %.
    reserve_penalty_uah_per_kwh_h: float = 50.0
    # Ціна недоданої гнучкому приладу енергії. Вище денного тарифу, щоб авто
    # таки зарядилось, і на два порядки нижче штрафу за недопостачання дому.
    flex_miss_penalty_uah_per_kwh: float = 10.0
    # Ціна одного ввімкнення гнучкого приладу. Без неї розв'язувач розкидає
    # роботу по випадкових кроках із надлишком — для електроніки авто й для
    # реле це десятки зайвих клацань замість кількох суцільних вікон.
    flex_switch_cost_uah: float = 0.5
    degradation_weight: float = 1.0
    # Добовий ліміт циклів АКБ — те саме число, що перевіряє KPI-3. Живе тут, а
    # не в перевірці, щоб у системі лишалось одне визначення межі: перевірка
    # після прогону нічого не рятує, якщо планувальник про межу не знає.
    max_cycles_per_day: float = 1.0
    # Скільки вважати триватиме аварійне відключення, про яке не попереджали
    unannounced_outage_assumed_h: float = 3.0
    # KPI-5 дає на команду 5 с, і планування — лише частина цього шляху: далі
    # захисна оболонка, порівняння з образом регістрів і сам запис по Modbus
    # (кожен регістр не частіше ніж раз на секунду). Лімітер, рівний бюджету,
    # означав би, що кожне впирання в нього — автоматичне порушення KPI-5:
    # у матриці 90-добових прогонів p95 виходив 5.06–5.35 с саме так.
    solver_time_limit_s: float = 3.0
    # Допуск оптимальності: на цій задачі останні відсотки точності коштують
    # секунд розв'язку, а різниці в рішенні не дають.
    solver_gap_rel: float = 0.01

    @property
    def dt_h(self) -> float:
        return self.step_minutes / 60


class BaselineConfig(BaseModel):
    """B0 — поточні налаштування власника; B1 — нічний заряд за правилом."""

    bat_to_uti_pct: float = 20.0
    uti_to_bat_pct: float = 50.0
    ac_charge_current_a: float = 30.0
    night_charge_current_a: float = 50.0
    night_start_h: int = 23
    night_end_h: int = 7


class Config(BaseModel):
    site: SiteConfig = SiteConfig()
    pv: PVConfig = PVConfig()
    battery: BatteryConfig = BatteryConfig()
    inverter: InverterConfig = InverterConfig()
    household: HouseholdConfig = HouseholdConfig()
    outages: OutageConfig = OutageConfig()
    tariff: TariffConfig = TariffConfig()
    control: ControlConfig = ControlConfig()
    baseline: BaselineConfig = BaselineConfig()


def load_config(path: str | Path | None = None) -> Config:
    path = Path(path) if path else DEFAULT_CONFIG_PATH
    if not path.exists():
        return Config()
    with path.open(encoding="utf-8") as f:
        return Config.model_validate(yaml.safe_load(f) or {})
