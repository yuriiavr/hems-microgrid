"""Захисна оболонка: жодна команда не виходить за допустимі межі обладнання."""

from __future__ import annotations

from dataclasses import dataclass, replace

from hems.config import Config
from hems.control.commands import InverterCommand


@dataclass(frozen=True)
class SafetyEnvelope:
    soc_floor_pct: int
    max_ac_charge_current_a: int

    @classmethod
    def from_config(cls, cfg: Config) -> SafetyEnvelope:
        limit = min(cfg.inverter.max_ac_charge_current_a, cfg.battery.max_charge_current_a)
        return cls(soc_floor_pct=int(cfg.battery.soc_cutoff_pct), max_ac_charge_current_a=int(limit))

    def enforce(self, cmd: InverterCommand) -> tuple[InverterCommand, list[str]]:
        """Повертає безпечну команду і перелік виправлених порушень."""
        issues: list[str] = []

        amps = cmd.ac_charge_current_a
        if not 0 <= amps <= self.max_ac_charge_current_a:
            issues.append(f"ac_charge_current {amps} A поза [0, {self.max_ac_charge_current_a}]")
            amps = min(max(amps, 0), self.max_ac_charge_current_a)

        to_uti = cmd.bat_to_uti_pct
        if not self.soc_floor_pct <= to_uti <= 100:
            issues.append(f"bat_to_uti {to_uti}% поза [{self.soc_floor_pct}, 100]")
            to_uti = min(max(to_uti, self.soc_floor_pct), 100)

        # Інвертор не приймає поріг «АКБ → мережа» вищий за «мережа → АКБ».
        to_bat = cmd.uti_to_bat_pct
        if not to_uti <= to_bat <= 100:
            issues.append(f"uti_to_bat {to_bat}% поза [{to_uti}, 100]")
            to_bat = min(max(to_bat, to_uti), 100)

        if not issues:
            return cmd, issues
        return replace(cmd, ac_charge_current_a=amps, bat_to_uti_pct=to_uti, uti_to_bat_pct=to_bat), issues
