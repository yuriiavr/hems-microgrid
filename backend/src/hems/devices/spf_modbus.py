"""Зв'язок з інвертором Growatt SPF через Modbus RTU (USB-B або RS485).

Поки що лише читання. Запис налаштувань з'явиться після перевірки карти
регістрів на реальному пристрої.
"""

from __future__ import annotations

import time
from datetime import datetime, timedelta
from enum import IntEnum

import minimalmodbus
import serial

from hems.devices.growatt_spf import (
    BAUDRATE,
    FAULT_CODES,
    INPUT_FIELDS,
    MAX_BLOCK_WORDS,
    MIN_COMMAND_INTERVAL_S,
    WARNING_BITS,
    WARNING_BITS_HIGH,
    ChargerPriority,
    Holding,
    InputField,
    OutputPriority,
    SystemStatus,
    decode_bits,
)

READ_HOLDING = 3
READ_INPUT = 4
WRITE_HOLDING = 6
BATTERY_TYPES = {0: "AGM", 1: "Flooded", 2: "User", 3: "Lithium", 4: "User 2"}
AC_INPUT_MODES = {0: "APL (90–280 В)", 1: "UPS (170–280 В)", 2: "Генератор"}


def blocks(start: int, count: int, size: int = MAX_BLOCK_WORDS) -> list[tuple[int, int]]:
    """Розбиває діапазон на запити, що не перетинають меж, кратних `size` (вимога протоколу)."""
    out = []
    addr, end = start, start + count
    while addr < end:
        block_end = min(end, (addr // size + 1) * size)
        out.append((addr, block_end - addr))
        addr = block_end
    return out


def decode_field(regs: dict[int, int], f: InputField) -> float | int | None:
    if any(a not in regs for a in range(f.address, f.address + f.words)):
        return None
    raw = regs[f.address]
    if f.words == 2:
        raw = (raw << 16) | regs[f.address + 1]
        if f.signed and raw >= 1 << 31:
            raw -= 1 << 32
    elif f.signed and raw >= 1 << 15:
        raw -= 1 << 16
    return round(raw * f.scale, 3) if f.scale != 1 else raw


def decode_telemetry(regs: dict[int, int]) -> dict[str, float | int]:
    values = {f.name: decode_field(regs, f) for f in INPUT_FIELDS}
    return {k: v for k, v in values.items() if v is not None}


def decode_ascii(regs: dict[int, int], start: int, count: int) -> str:
    chars = []
    for addr in range(start, start + count):
        v = regs.get(addr, 0)
        chars += [chr(v >> 8), chr(v & 0xFF)]
    return "".join(c for c in chars if c.isprintable()).strip()


def _label(enum: type[IntEnum], value: int | None) -> str | None:
    if value is None:
        return None
    try:
        return f"{enum(value).name} ({value})"
    except ValueError:
        return f"невідомо ({value})"


def inverter_clock(h: dict[int, int]) -> datetime | None:
    """Годинник інвертора з регістрів 45..50.

    Прошивка 100.08 (SPF 6000 ES Plus) тримає в регістрі 45 повний рік (2026),
    хоча протокол v0.14 описує зсув від 2000 (26). Приймаємо обидві конвенції.
    """
    try:
        y, mo, d, hh, mi, ss = (h[Holding.SYS_YEAR + i] for i in range(6))
        return datetime(y if y >= 100 else 2000 + y, mo, d, hh, mi, ss)
    except (KeyError, ValueError):
        return None


# Серія записів годинника: шість регістрів по одній команді, між командами
# витримка протоколу. Поки серія йде, час тікає, тому цілимося не в «зараз», а
# в «зараз плюс тривалість серії» — інакше виставлений годинник одразу відстає
# на ці ж кілька секунд.
CLOCK_WORDS = 6
CLOCK_WRITE_LEAD_S = CLOCK_WORDS * MIN_COMMAND_INTERVAL_S


def clock_registers(target: datetime, year_now: int | None = None) -> dict[int, int]:
    """Значення регістрів 45..50 для заданого часу.

    Рік пишемо тією ж конвенцією, яку віддає сам пристрій: прошивка 100.08
    тримає в регістрі 45 повний рік, а протокол v0.14 описує зсув від 2000
    року. Вибирати за документацією не можна — вона розходиться з прошивкою, і
    на пілоті це дало б 2000-й рік замість 2026-го. `year_now` — те, що зараз
    стоїть у регістрі; без нього йдемо за прошивкою.
    """
    year = target.year if year_now is None or year_now >= 100 else target.year - 2000
    fields = (year, target.month, target.day, target.hour, target.minute, target.second)
    return {int(Holding.SYS_YEAR) + i: v for i, v in enumerate(fields)}


def clock_sync_registers(now: datetime, year_now: int | None = None) -> dict[int, int]:
    """Що записати, щоб після серії записів годинник показував правильний час."""
    return clock_registers(now + timedelta(seconds=CLOCK_WRITE_LEAD_S), year_now)


def decode_settings(h: dict[int, int]) -> dict[str, str | int | None]:
    """Людиночитні налаштування з holding-регістрів."""
    lithium = h.get(Holding.BATTERY_TYPE) == 3

    def threshold(reg: Holding) -> str | None:
        v = h.get(reg)
        if v is None:
            return None
        # У режимі Lithium інвертор зберігає відсотки з кроком 0.1 (200 = 20.0 %),
        # що збігається зі значенням за замовчуванням 20 % із мануалу (програма 21).
        return f"{v / 10:.1f} %" if lithium else f"{v / 10:.1f} В"

    def amps(reg: Holding) -> str | None:
        return None if h.get(reg) is None else f"{h[reg]} А"

    clock = inverter_clock(h)

    return {
        "Прошивка": decode_ascii(h, 9, 3) or None,
        "Прошивка керування": decode_ascii(h, 12, 3) or None,
        "Пріоритет живлення навантаження (1)": _label(OutputPriority, h.get(Holding.OUTPUT_PRIORITY)),
        "Пріоритет заряду АКБ (2)": _label(ChargerPriority, h.get(Holding.CHARGER_PRIORITY)),
        "Вікно живлення від мережі, год (3–4)": _window(h, Holding.UTI_OUTPUT_START_H, Holding.UTI_OUTPUT_END_H),
        "Вікно заряду від мережі, год (5–6)": _window(h, Holding.UTI_CHARGE_START_H, Holding.UTI_CHARGE_END_H),
        "Режим входу AC (8)": AC_INPUT_MODES.get(h.get(Holding.AC_INPUT_MODE), h.get(Holding.AC_INPUT_MODE)),
        "Тип АКБ (39)": BATTERY_TYPES.get(h.get(Holding.BATTERY_TYPE), h.get(Holding.BATTERY_TYPE)),
        "Макс. струм заряду (34)": amps(Holding.MAX_CHARGE_CURRENT_A),
        "Струм заряду від мережі (38)": amps(Holding.AC_CHARGE_CURRENT_A),
        "Перехід АКБ → мережа (37)": threshold(Holding.BAT_LOW_TO_UTI),
        "Повернення мережа → АКБ (95)": threshold(Holding.AC_TO_BAT),
        "Відсічка розряду (82)": threshold(Holding.BAT_LOW_CUTOFF),
        "Modbus-адреса (30)": h.get(30),
        "Годинник інвертора (45–50)": None if clock is None else f"{clock:%Y-%m-%d %H:%M:%S}",
    }


def _window(h: dict[int, int], start: Holding, end: Holding) -> str | None:
    if h.get(start) is None or h.get(end) is None:
        return None
    return f"{h[start]:02d}:00–{h[end]:02d}:00"


def describe_status(t: dict[str, float | int]) -> dict[str, str]:
    """Розшифровка стану, аварій і попереджень."""
    out: dict[str, str] = {}
    if "status" in t:
        out["Стан"] = _label(SystemStatus, int(t["status"])) or ""
    if t.get("fault_code"):
        out["Аварія"] = FAULT_CODES.get(int(t["fault_code"]), f"код {t['fault_code']}")
    warnings = decode_bits(int(t.get("warning_bits", 0)), WARNING_BITS) + decode_bits(
        int(t.get("warning_bits_high", 0)), WARNING_BITS_HIGH
    )
    out["Попередження"] = ", ".join(warnings) if warnings else "немає"
    return out


class SPFModbusClient:
    def __init__(self, port: str, slave: int = 1, timeout_s: float = 1.0):
        self._inst = minimalmodbus.Instrument(port, slave, mode=minimalmodbus.MODE_RTU)
        s = self._inst.serial
        s.baudrate = BAUDRATE
        s.bytesize = 8
        s.parity = serial.PARITY_NONE
        s.stopbits = 1
        s.timeout = timeout_s
        self._inst.clear_buffers_before_each_transaction = True
        self._last_command = 0.0

    def __enter__(self) -> SPFModbusClient:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def close(self) -> None:
        self._inst.serial.close()

    def _throttle(self) -> None:
        wait = MIN_COMMAND_INTERVAL_S - (time.monotonic() - self._last_command)
        if wait > 0:
            time.sleep(wait)

    def read(self, start: int, count: int, function: int) -> tuple[dict[int, int], list[str]]:
        """Читає діапазон блоками; блок, що не відповів, пропускає і повертає як помилку."""
        regs: dict[int, int] = {}
        errors: list[str] = []
        for addr, n in blocks(start, count):
            self._throttle()
            try:
                values = self._inst.read_registers(addr, n, functioncode=function)
                regs.update(zip(range(addr, addr + n), values))
            except (minimalmodbus.ModbusException, serial.SerialException, OSError) as e:
                errors.append(f"fn{function} {addr}..{addr + n - 1}: {type(e).__name__}: {e}")
            finally:
                self._last_command = time.monotonic()
        return regs, errors

    def write(self, values: dict[int, int]) -> list[str]:
        """Записує регістри утримання по одному (функція 6) з витримкою між командами.

        Інвертор оновлює свій образ не одразу: перечитувати записане варто не
        раніше ніж через кілька секунд, інакше читання віддасть старе значення.
        """
        errors: list[str] = []
        for addr, value in values.items():
            self._throttle()
            try:
                self._inst.write_register(int(addr), int(value), functioncode=WRITE_HOLDING)
            except (minimalmodbus.ModbusException, serial.SerialException, OSError) as e:
                errors.append(f"запис {addr}={value}: {type(e).__name__}: {e}")
            finally:
                self._last_command = time.monotonic()
        return errors

    def read_input(self, start: int = 0, count: int = 90) -> tuple[dict[int, int], list[str]]:
        return self.read(start, count, READ_INPUT)

    def read_holding(self, start: int = 0, count: int = 135) -> tuple[dict[int, int], list[str]]:
        return self.read(start, count, READ_HOLDING)


def clock_drift_s(holding: dict[int, int], now: datetime | None = None) -> float | None:
    """Різниця годинника інвертора і ноутбука, с (додатна — інвертор поспішає)."""
    inv = inverter_clock(holding)
    if inv is None:
        return None
    return (inv - (now or datetime.now())).total_seconds()
