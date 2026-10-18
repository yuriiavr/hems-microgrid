"""Поведінкова модель off-grid інвертора Growatt SPF з літій-залізофосфатною АКБ.

Спрощення (перевіряються в тіньовому режимі на реальному інверторі):
- у режимі SBU, якщо АКБ/інвертор не покривають навантаження, решту бере мережа;
- у режимах SOL/SUB PV живить навантаження, а мережа доповнює дефіцит;
- втрати описано сталими ККД.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from hems.config import BatteryConfig, InverterConfig
from hems.control.commands import InverterCommand
from hems.devices.growatt_spf import ChargerPriority, OutputPriority

_EPS = 1e-9
PV_PRESENT_KW = 0.05  # нижче вважаємо, що PV немає (для режиму заряду CSO)


class Source(StrEnum):
    INVERTER = "inverter"  # навантаження живиться від PV/АКБ через інвертор
    BYPASS = "bypass"  # навантаження живиться від мережі напряму
    PV_BLEND = "pv_blend"  # PV + доповнення з мережі


@dataclass
class StepResult:
    source: Source
    pv_to_load_kw: float = 0.0  # DC
    pv_to_battery_kw: float = 0.0  # DC
    pv_curtailed_kw: float = 0.0  # DC
    battery_discharge_kw: float = 0.0  # DC на клемах АКБ
    grid_charge_kw: float = 0.0  # DC, що надійшло в АКБ від зарядного пристрою
    grid_to_load_kw: float = 0.0  # AC
    grid_to_battery_kw: float = 0.0  # AC, спожите зарядним пристроєм
    unserved_kw: float = 0.0  # AC
    soc_kwh: float = 0.0  # заряд на кінець кроку

    @property
    def grid_import_kw(self) -> float:
        return self.grid_to_load_kw + self.grid_to_battery_kw


class SPFInverterModel:
    def __init__(self, inverter: InverterConfig, battery: BatteryConfig, soc_pct: float):
        self.inv = inverter
        self.bat = battery
        self.soc_kwh = battery.capacity_kwh * soc_pct / 100
        self._low_soc_latch = False  # SBU перейшов на мережу через низький SOC

    @property
    def soc_pct(self) -> float:
        return 100 * self.soc_kwh / self.bat.capacity_kwh

    def _source(self, cmd: InverterCommand, grid_ok: bool) -> Source:
        if not grid_ok:
            return Source.INVERTER
        if cmd.output_priority == OutputPriority.SBU:
            if self._low_soc_latch:
                if self.soc_pct >= cmd.uti_to_bat_pct - _EPS:
                    self._low_soc_latch = False
            elif self.soc_pct <= cmd.bat_to_uti_pct + _EPS:
                self._low_soc_latch = True
            return Source.BYPASS if self._low_soc_latch else Source.INVERTER
        self._low_soc_latch = False
        if cmd.output_priority == OutputPriority.UTI:
            return Source.BYPASS
        return Source.PV_BLEND

    @staticmethod
    def _grid_charging_allowed(cmd: InverterCommand, pv_dc_kw: float) -> bool:
        if cmd.charger_priority == ChargerPriority.SNU:
            return True
        return cmd.charger_priority == ChargerPriority.CSO and pv_dc_kw < PV_PRESENT_KW

    def step(
        self, cmd: InverterCommand, pv_dc_kw: float, load_ac_kw: float, grid_ok: bool, dt_h: float
    ) -> StepResult:
        inv, bat = self.inv, self.bat
        cap = bat.capacity_kwh
        soc = self.soc_kwh
        demand = load_ac_kw + inv.idle_power_kw
        src = self._source(cmd, grid_ok)
        r = StepResult(source=src)
        pv_left = max(pv_dc_kw, 0.0)

        if src == Source.BYPASS:
            r.grid_to_load_kw = demand
        else:
            inv_ac = min(demand, inv.rated_power_kw)
            need_dc = inv_ac / inv.inverter_efficiency
            r.pv_to_load_kw = min(pv_left, need_dc)
            pv_left -= r.pv_to_load_kw
            need_dc -= r.pv_to_load_kw
            if src == Source.INVERTER:
                floor_pct = max(bat.soc_cutoff_pct, cmd.bat_to_uti_pct) if grid_ok else bat.soc_cutoff_pct
                available = max(soc - cap * floor_pct / 100, 0.0) * bat.discharge_efficiency / dt_h
                r.battery_discharge_kw = min(need_dc, bat.max_discharge_kw, available)
                need_dc -= r.battery_discharge_kw
            unmet_ac = need_dc * inv.inverter_efficiency + (demand - inv_ac)
            if unmet_ac > _EPS:
                if grid_ok:
                    r.grid_to_load_kw = unmet_ac
                else:
                    r.unserved_kw = unmet_ac
        soc -= r.battery_discharge_kw * dt_h / bat.discharge_efficiency

        room_kw = max(cap * bat.soc_max_pct / 100 - soc, 0.0) / bat.charge_efficiency / dt_h
        r.pv_to_battery_kw = min(pv_left, bat.max_charge_kw, room_kw)
        pv_left -= r.pv_to_battery_kw
        if grid_ok and src != Source.INVERTER and self._grid_charging_allowed(cmd, pv_dc_kw):
            limit = min(
                cmd.ac_charge_current_a * bat.nominal_voltage_v / 1000,
                bat.max_charge_kw - r.pv_to_battery_kw,
                room_kw - r.pv_to_battery_kw,
            )
            grid_room_dc = max(inv.grid_max_kw - r.grid_to_load_kw, 0.0) * inv.charger_efficiency
            r.grid_charge_kw = max(min(limit, grid_room_dc), 0.0)
            r.grid_to_battery_kw = r.grid_charge_kw / inv.charger_efficiency
        r.pv_curtailed_kw = pv_left

        soc += (r.pv_to_battery_kw + r.grid_charge_kw) * dt_h * bat.charge_efficiency
        self.soc_kwh = min(max(soc, 0.0), cap)
        r.soc_kwh = self.soc_kwh
        return r
