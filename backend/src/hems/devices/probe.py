"""Діагностика підключення до Growatt SPF: лише читання, нічого не записує.

    uv run python -m hems.devices.probe --list          # які порти бачить ноутбук
    uv run python -m hems.devices.probe                 # автовибір USB-порту
    uv run python -m hems.devices.probe --port COM5

Зберігає сирий дамп регістрів у data/probe/ для аналізу карти регістрів.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime
from pathlib import Path

from serial.tools import list_ports

from hems.devices.growatt_spf import INPUT_FIELDS, USB_UART_IDS, decode_cells
from hems.devices.spf_modbus import (
    SPFModbusClient,
    clock_drift_s,
    decode_settings,
    decode_telemetry,
    describe_status,
)

OUT_DIR = Path(__file__).resolve().parents[3] / "data" / "probe"
UNITS = {f.name: f.unit for f in INPUT_FIELDS}


def usb_ports() -> list:
    return [p for p in list_ports.comports() if p.vid is not None]


def print_ports() -> None:
    ports = list_ports.comports()
    if not ports:
        print("Послідовних портів не знайдено.")
    for p in ports:
        kind = f"USB {p.vid:04X}:{p.pid:04X}" if p.vid is not None else "вбудований"
        print(f"{p.device:8} {kind:16} {p.description}")


def choose_port(arg: str) -> str:
    """Автовибір порту: спершу шукаємо USB-UART інвертора, решту USB-портів беремо
    лише як запасний варіант — інакше вибір псують модеми та інші USB-serial пристрої."""
    if arg != "auto":
        return arg
    ports = usb_ports()
    ports = [p for p in ports if (p.vid, p.pid) in USB_UART_IDS] or ports
    if len(ports) == 1:
        return ports[0].device
    if not ports:
        sys.exit(
            "USB-послідовний порт не знайдено. Перевірте кабель USB-B до інвертора; "
            "якщо в Диспетчері пристроїв є невідомий пристрій — потрібен драйвер USB-UART."
        )
    names = ", ".join(f"{p.device} ({p.description})" for p in ports)
    sys.exit(f"Знайдено кілька USB-портів: {names}. Вкажіть потрібний: --port COM5 або --port /dev/ttyUSB0")


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Читання телеметрії та налаштувань Growatt SPF (без запису).")
    parser.add_argument("--port", default="auto", help="COM-порт або auto")
    parser.add_argument("--slave", type=int, default=1, help="Modbus-адреса інвертора (типово 1)")
    parser.add_argument("--list", action="store_true", help="показати порти й вийти")
    args = parser.parse_args(argv)

    if args.list:
        print_ports()
        return

    port = choose_port(args.port)
    print(f"Порт {port}, адреса {args.slave}, 9600 8N1. Читаю регістри (≈ 6 с)…")
    with SPFModbusClient(port, args.slave) as client:
        inputs, input_errors = client.read_input(0, 228)
        holding, holding_errors = client.read_holding(0, 135)
        # Час фіксуємо одразу: друк іде на кілька секунд пізніше, і без цього
        # розходження годинника виходило б систематично заниженим.
        read_time = datetime.now()
    errors = input_errors + holding_errors

    if not inputs and not holding:
        print("\nІнвертор не відповів жодного разу:")
        for e in errors:
            print("  " + e)
        sys.exit("Перевірте порт, кабель і Modbus-адресу (у меню інвертора — COM Addr).")

    OUT_DIR.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    dump = OUT_DIR / f"spf-{stamp}.json"
    dump.write_text(
        json.dumps({"port": port, "slave": args.slave, "time": stamp, "input": inputs, "holding": holding,
                    "errors": errors}, ensure_ascii=False, indent=1),
        encoding="utf-8",
    )

    telemetry = decode_telemetry(inputs)
    print("\n== Стан ==")
    for k, v in describe_status(telemetry).items():
        print(f"  {k}: {v}")
    print("\n== Телеметрія ==")
    for name, value in telemetry.items():
        if name not in ("status", "fault_code", "warning_bits", "warning_bits_high"):
            print(f"  {name:32} {value} {UNITS.get(name, '')}")
    print("\n== Налаштування ==")
    for k, v in decode_settings(holding).items():
        if v is not None:
            print(f"  {k:40} {v}")
    drift = clock_drift_s(holding, read_time)
    if drift is not None:
        print(f"  {'Різниця годинника з ноутбуком':40} {drift:+.0f} с")
    cells = decode_cells(inputs)
    if cells:
        print("\n== Комірки АКБ (від BMS) ==")
        print(f"  {'комірок':32} {len(cells)}")
        print(f"  {'мін / макс':32} {min(cells):.3f} / {max(cells):.3f} В")
        print(f"  {'розбаланс':32} {(max(cells) - min(cells)) * 1000:.0f} мВ")

    if errors:
        print("\nБлоки, що не відповіли:")
        for e in errors:
            print("  " + e)
    print(f"\nСирий дамп: {dump}")


if __name__ == "__main__":
    main()
