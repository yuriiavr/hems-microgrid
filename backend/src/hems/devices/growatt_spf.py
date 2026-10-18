"""Карта регістрів off-grid інверторів Growatt SPF.

Джерело: "OffGrid SPF5000 Modbus RS485&RS232 RTU Protocol" v0.14 (2020-10-16).
Holding-регістри 1, 2, 34, 37, 38, 82, 95 підтверджені для SPF 6000 ES Plus
інтеграцією Growatt_ModbusTCP; решту перевіряємо скануванням реального пристрою.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import IntEnum

BAUDRATE = 9600  # Modbus RTU, 8N1
MIN_COMMAND_INTERVAL_S = 1.0  # протокол вимагає ≥ 850 мс між командами
MAX_BLOCK_WORDS = 45  # читання/запис блоками, вирівняними на 45 регістрів
USB_UART_IDS = {(0x04E2, 0x1411)}  # Exar XR21B1411 — мікросхема порту USB-B інвертора


class OutputPriority(IntEnum):
    """Holding 1 (OutputConfig): звідки живиться навантаження."""

    SBU = 0  # BAT First: PV → АКБ → мережа
    SOL = 1  # PV First: PV → мережа; АКБ лише без мережі
    UTI = 2  # UTI First: мережа (bypass), PV заряджає АКБ
    SUB = 3  # PV&UTI First


class ChargerPriority(IntEnum):
    """Holding 2 (ChargeConfig): чим заряджати АКБ."""

    CSO = 0  # PV first: мережа заряджає лише за відсутності PV
    SNU = 1  # PV і мережа одночасно
    OSO = 2  # лише PV


class Holding(IntEnum):
    ON_OFF = 0
    OUTPUT_PRIORITY = 1
    CHARGER_PRIORITY = 2
    UTI_OUTPUT_START_H = 3
    UTI_OUTPUT_END_H = 4
    UTI_CHARGE_START_H = 5
    UTI_CHARGE_END_H = 6
    AC_INPUT_MODE = 8
    MAX_CHARGE_CURRENT_A = 34
    BAT_LOW_TO_UTI = 37  # Li: SOC %, перехід АКБ → мережа
    AC_CHARGE_CURRENT_A = 38
    BATTERY_TYPE = 39
    SYS_YEAR = 45  # 45..50 — годинник інвертора
    LI_PROTOCOL = 106  # програма 36: код протоколу BMS (L01..L50 — RS485, L51..L99 — CAN)
    BAT_LOW_CUTOFF = 82  # Li: SOC %, заборона подальшого розряду
    AC_TO_BAT = 95  # Li: SOC %, повернення мережа → АКБ


class SystemStatus(IntEnum):
    """Input 0."""

    STANDBY = 0
    PV_GRID_DISCHARGE = 1
    DISCHARGE = 2
    FAULT = 3
    FLASH = 4
    PV_CHARGE = 5
    AC_CHARGE = 6
    COMBINE_CHARGE = 7
    COMBINE_CHARGE_BYPASS = 8
    PV_CHARGE_BYPASS = 9
    AC_CHARGE_BYPASS = 10
    BYPASS = 11
    PV_CHARGE_DISCHARGE = 12


@dataclass(frozen=True)
class InputField:
    name: str
    address: int
    words: int = 1  # 2 — 32-бітне значення (старше слово за меншою адресою)
    scale: float = 1.0
    signed: bool = False
    unit: str = ""


INPUT_FIELDS: tuple[InputField, ...] = (
    InputField("status", 0),
    InputField("pv1_voltage", 1, scale=0.1, unit="V"),
    InputField("pv2_voltage", 2, scale=0.1, unit="V"),
    InputField("pv1_power", 3, 2, 0.1, unit="W"),
    InputField("pv2_power", 5, 2, 0.1, unit="W"),
    InputField("output_power", 9, 2, 0.1, unit="W"),
    InputField("output_apparent_power", 11, 2, 0.1, unit="VA"),
    InputField("ac_charge_power", 13, 2, 0.1, unit="W"),
    InputField("battery_voltage", 17, scale=0.01, unit="V"),
    InputField("battery_soc", 18, unit="%"),
    InputField("bus_voltage", 19, scale=0.1, unit="V"),
    InputField("grid_voltage", 20, scale=0.1, unit="V"),
    InputField("grid_frequency", 21, scale=0.01, unit="Hz"),
    InputField("output_voltage", 22, scale=0.1, unit="V"),
    InputField("output_frequency", 23, scale=0.01, unit="Hz"),
    InputField("inverter_temp", 25, scale=0.1, unit="°C"),
    InputField("dcdc_temp", 26, scale=0.1, unit="°C"),
    InputField("load_percent", 27, scale=0.1, unit="%"),
    InputField("buck1_temp", 32, scale=0.1, unit="°C"),
    InputField("buck2_temp", 33, scale=0.1, unit="°C"),
    InputField("output_current", 34, scale=0.1, unit="A"),
    InputField("ac_input_power", 36, 2, 0.1, unit="W"),
    InputField("fault_code", 40),
    InputField("warning_bits", 41),
    InputField("warning_bits_high", 42),
    InputField("pv1_energy_today", 48, 2, 0.1, unit="kWh"),
    InputField("pv2_energy_today", 52, 2, 0.1, unit="kWh"),
    InputField("ac_charge_energy_today", 56, 2, 0.1, unit="kWh"),
    InputField("battery_discharge_energy_today", 60, 2, 0.1, unit="kWh"),
    InputField("ac_discharge_energy_today", 64, 2, 0.1, unit="kWh"),
    InputField("ac_charge_current", 68, scale=0.1, unit="A"),
    InputField("battery_power", 77, 2, 0.1, signed=True, unit="W"),  # + розряд, − заряд
    InputField("mppt_fan_speed", 81, unit="%"),
    InputField("inverter_fan_speed", 82, unit="%"),
    # Блок BMS: нулі, поки тип АКБ не Lithium або немає зв'язку з батареєю.
    InputField("bms_soc", 203, unit="%"),
    InputField("bms_voltage", 204, scale=0.01, unit="V"),
    InputField("bms_temp", 206, unit="°C"),
    InputField("bms_charge_voltage_limit", 208, scale=0.01, unit="V"),
    InputField("bms_nominal_voltage", 211, scale=0.001, unit="V"),
)

FAULT_CODES: dict[int, str] = {
    2: "Over temperature",
    3: "Battery voltage high",
    5: "Output short",
    6: "Output voltage high",
    7: "Over load",
    8: "Bus voltage high",
    9: "Bus start fail",
    51: "Over current",
    52: "Bus voltage low",
    53: "Inverter soft start fail",
    56: "Battery open",
    58: "Output voltage low",
    60: "Negative power",
    61: "PV voltage high",
    62: "SCI communication error",
    80: "CAN fault",
    81: "Host loss",
}

# Напруги окремих комірок, мВ. Пілотна DL5.0C — 16S, але інвертор віддає 15 слотів
# (212 лишається нульовим), тож сума комірок на одну комірку менша за напругу пакета.
CELL_VOLTAGE_START = 213
CELL_COUNT = 15


def decode_cells(regs: dict[int, int]) -> list[float]:
    """Напруги комірок, В. Порожній список, якщо блок BMS не заповнений."""
    raw = [regs.get(CELL_VOLTAGE_START + i, 0) for i in range(CELL_COUNT)]
    return [v / 1000 for v in raw if v]


WARNING_BITS: dict[int, str] = {  # input 41
    0x0001: "Fan lock",
    0x0002: "Over charge",
    0x0004: "Battery voltage low",
    0x0008: "Over load",
    0x0010: "Output power derating",
    0x0020: "Solar stop: battery low",
    0x0040: "Solar stop: PV voltage high",
    0x0080: "Solar stop: over load",
    0x0800: "Over temperature",
    0x1000: "Buck current over",
    0x2000: "Battery disconnected",
    0x4000: "BMS communication error",
    0x8000: "PV power insufficient",
}

WARNING_BITS_HIGH: dict[int, str] = {  # input 42 — сигнали BMS для діагностики
    0x0020: "BMS cell over-voltage",
    0x0040: "BMS total over-voltage",
    0x0080: "BMS discharge over-current",
    0x0100: "BMS charge over-current",
    0x0200: "BMS over-temperature",
    0x0400: "Battery voltage inconsistent",
}


def decode_bits(value: int, table: dict[int, str]) -> list[str]:
    return [name for bit, name in table.items() if value & bit]
