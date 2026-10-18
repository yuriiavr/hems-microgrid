"""Команда керування інвертором — те, що агент передає на edge або в симулятор."""

from __future__ import annotations

from dataclasses import dataclass

from hems.devices.growatt_spf import ChargerPriority, Holding, OutputPriority


@dataclass(frozen=True)
class InverterCommand:
    output_priority: OutputPriority
    charger_priority: ChargerPriority
    ac_charge_current_a: int = 0
    bat_to_uti_pct: int = 20
    uti_to_bat_pct: int = 50

    def register_values(self) -> dict[Holding, int]:
        values = {
            Holding.OUTPUT_PRIORITY: int(self.output_priority),
            Holding.CHARGER_PRIORITY: int(self.charger_priority),
            Holding.BAT_LOW_TO_UTI: int(self.bat_to_uti_pct),
            Holding.AC_TO_BAT: int(self.uti_to_bat_pct),
        }
        # Струм заряду від мережі не діє в режимі «лише PV» — не перезаписуємо його.
        if self.charger_priority != ChargerPriority.OSO:
            values[Holding.AC_CHARGE_CURRENT_A] = int(self.ac_charge_current_a)
        return values

    def changed_registers(self, state: dict[Holding, int]) -> dict[Holding, int]:
        """Регістри, які треба записати, щоб інвертор перейшов у цю команду."""
        return {reg: v for reg, v in self.register_values().items() if state.get(reg) != v}
