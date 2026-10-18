"""Фоновий опитувач інвертора: читає телеметрію, пише в сховище, будить підписників.

Послідовний порт ексклюзивний, тому клієнт тут рівно один. Якщо паралельно запустити
`hems.devices.probe`, опитувач втратить порт і перейде в режим перепідключення.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable
from datetime import datetime
from typing import Any

import serial

from hems.devices.growatt_spf import (
    WARNING_BITS,
    WARNING_BITS_HIGH,
    Holding,
    decode_bits,
    decode_cells,
)
from hems.devices.spf_modbus import (
    READ_INPUT,
    SPFModbusClient,
    decode_settings,
    decode_telemetry,
    describe_status,
)

log = logging.getLogger(__name__)

BMS_ERROR_BIT = 0x4000
SETTINGS_EVERY = 6  # налаштування змінюються рідко — читаємо раз на N циклів


class Poller:
    def __init__(self, port: str, storage, slave: int = 1, interval_s: float = 10.0):
        self.port, self.slave, self.interval_s = port, slave, interval_s
        self.storage = storage
        self.last: dict[str, Any] | None = None
        self.error: str | None = None
        # Відсічка розряду, зчитана з інвертора. Вона належить пристрою, а не конфігу:
        # власник міняє її з панелі, і тоді файл мовчки розходиться з реальністю.
        self.cutoff_pct: float | None = None
        self._client: SPFModbusClient | None = None
        self._cycle = 0
        self._settings: dict[str, Any] = {}
        self._subscribers: set[Callable[[dict], None]] = set()

    def subscribe(self, fn: Callable[[dict], None]) -> None:
        self._subscribers.add(fn)

    def unsubscribe(self, fn: Callable[[dict], None]) -> None:
        self._subscribers.discard(fn)

    def _connect(self) -> SPFModbusClient:
        if self._client is None:
            self._client = SPFModbusClient(self.port, self.slave)
        return self._client

    def _drop(self) -> None:
        try:
            if self._client:
                self._client.close()
        except Exception:
            pass
        self._client = None

    def _read_once(self) -> dict[str, Any]:
        c = self._connect()
        inputs, errors = c.read(0, 90, READ_INPUT)
        bms, bms_errors = c.read(195, 45, READ_INPUT)
        inputs.update(bms)
        if not inputs:
            raise OSError("; ".join(errors + bms_errors) or "інвертор не відповів")

        if self._cycle % SETTINGS_EVERY == 0:
            holding, _ = c.read(0, 135, 3)
            if holding:
                self._settings = {k: v for k, v in decode_settings(holding).items() if v is not None}
                # У режимі Lithium поріг — десяті відсотка; в інших режимах це вольти,
                # і як відсоток він сенсу не має.
                lithium = holding.get(Holding.BATTERY_TYPE) == 3
                raw = holding.get(Holding.BAT_LOW_CUTOFF)
                self.cutoff_pct = raw / 10 if lithium and raw is not None else None
        self._cycle += 1

        t = decode_telemetry(inputs)
        cells = decode_cells(inputs)
        warn = decode_bits(inputs.get(41, 0), WARNING_BITS) + decode_bits(
            inputs.get(42, 0), WARNING_BITS_HIGH
        )
        return {
            "ts": datetime.now().isoformat(timespec="seconds"),
            "status": t.get("status"),
            "status_text": describe_status(t).get("Стан"),
            "soc": t.get("bms_soc") if t.get("bms_soc") else t.get("battery_soc"),
            "battery_v": t.get("battery_voltage"),
            "battery_w": t.get("battery_power"),
            "load_w": t.get("output_power"),
            "grid_w": t.get("ac_input_power"),
            "grid_v": t.get("grid_voltage"),
            "pv_w": (t.get("pv1_power") or 0) + (t.get("pv2_power") or 0),
            "cell_min_v": min(cells) if cells else None,
            "cell_max_v": max(cells) if cells else None,
            "bms_ok": int(not inputs.get(41, 0) & BMS_ERROR_BIT),
            "cells": cells,
            "warnings": warn,
            "telemetry": t,
            "settings": self._settings,
        }

    async def run(self) -> None:
        while True:
            try:
                sample = await asyncio.to_thread(self._read_once)
                self.last, self.error = sample, None
                self.storage.add(sample)
                for fn in list(self._subscribers):
                    fn(sample)
            except (OSError, serial.SerialException, ValueError) as e:
                self.error = f"{type(e).__name__}: {e}"
                log.warning("опитування не вдалось: %s", self.error)
                self._drop()
            await asyncio.sleep(self.interval_s)
