"""Базові стратегії для порівняння: саме з ними міряється виграш оптимізатора.

B0 — як система працює зараз у власника: дім живиться від мережі, АКБ стоїть
резервом на відключення. Для пілоту без сонячних панелей це і є «штатний режим»:
SBU, описаний у плані, без PV не має сенсу, бо розряджати АКБ вдень нічим.

B1 — просте правило «заряджайся вночі»: нічний тариф дешевший, тож АКБ набирає
заряд уночі й живить дім удень.
"""

from __future__ import annotations

from hems.config import Config
from hems.control.commands import InverterCommand
from hems.devices.growatt_spf import ChargerPriority, OutputPriority
from hems.strategies.base import DecisionContext, Strategy


class ReserveOnlyStrategy(Strategy):
    """B0 — мережа живить дім, АКБ тримається зарядженою під відключення."""

    name = "B0 · тільки резерв"

    def __init__(self, cfg: Config):
        b = cfg.baseline
        self._cmd = InverterCommand(
            output_priority=OutputPriority.UTI,
            charger_priority=ChargerPriority.SNU,
            ac_charge_current_a=int(b.ac_charge_current_a),
            bat_to_uti_pct=int(b.bat_to_uti_pct),
            uti_to_bat_pct=int(b.uti_to_bat_pct),
        )

    def decide(self, ctx: DecisionContext) -> InverterCommand:
        return self._cmd


class NightChargeStrategy(Strategy):
    """B1 — заряд уночі за дешевим тарифом, удень дім живиться від АКБ."""

    name = "B1 · нічний заряд"

    def __init__(self, cfg: Config):
        b, ctl = cfg.baseline, cfg.control
        self._start, self._end = int(b.night_start_h), int(b.night_end_h)
        self._reserve = int(ctl.reserve_soc_pct)
        self._night = InverterCommand(
            output_priority=OutputPriority.UTI,
            charger_priority=ChargerPriority.SNU,
            ac_charge_current_a=int(b.night_charge_current_a),
            bat_to_uti_pct=self._reserve,
            uti_to_bat_pct=min(100, self._reserve + 10),
        )
        # Удень заряд від мережі вимкнений (OSO), інакше правило саме ж себе з'їсть:
        # вночі набрали дешеве, вдень тут же долили дороге.
        self._day = InverterCommand(
            output_priority=OutputPriority.SBU,
            charger_priority=ChargerPriority.OSO,
            ac_charge_current_a=0,
            bat_to_uti_pct=self._reserve,
            uti_to_bat_pct=min(100, self._reserve + 10),
        )

    def is_night(self, hour: int) -> bool:
        """Нічне вікно може переходити через північ (23:00–07:00)."""
        if self._start <= self._end:
            return self._start <= hour < self._end
        return hour >= self._start or hour < self._end

    def decide(self, ctx: DecisionContext) -> InverterCommand:
        return self._night if self.is_night(ctx.now.hour) else self._day
