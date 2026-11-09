"""Запобіжники активного керування.

Це єдине місце в системі, де програма змінює стан обладнання власника, тож
кожен запобіжник перевіряється окремо: режим, виправлення небезпечної команди,
різниця зі справжнім станом регістрів і межа записів на годину.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from hems.config import load_config
from hems.control.apply import COMMAND_REGISTERS, CommandApplier
from hems.control.commands import InverterCommand
from hems.control.safety import SafetyEnvelope
from hems.devices.growatt_spf import ChargerPriority, Holding, OutputPriority

NOW = datetime(2026, 11, 3, 1, 0)


def _applier(max_writes_per_hour: int = 12) -> CommandApplier:
    cfg = load_config()
    return CommandApplier(SafetyEnvelope.from_config(cfg), max_writes_per_hour)


def _cmd(mode: OutputPriority = OutputPriority.SBU, amps: int = 0) -> InverterCommand:
    charger = ChargerPriority.SNU if amps else ChargerPriority.OSO
    return InverterCommand(mode, charger, amps, 30, 40)


def test_shadow_mode_never_writes():
    for mode in ("off", "shadow"):
        d = _applier().decide(NOW, _cmd(), mode)
        assert not d.write
        assert "не пишемо" in d.reason


def test_active_mode_writes_difference_only():
    a = _applier()
    first = a.decide(NOW, _cmd(), "active")
    assert first.write and first.registers
    a.confirm(NOW, first.registers)

    again = a.decide(NOW, _cmd(), "active")
    assert not again.write, "повторний запис тих самих значень — марний цикл перезапису пам'яті"


def test_manual_change_on_inverter_panel_wins():
    """Власник змінив режим кнопками — зчитування головніше за наші припущення."""
    a = _applier()
    d = a.decide(NOW, _cmd(OutputPriority.SBU), "active")
    a.confirm(NOW, d.registers)

    a.observe({Holding.OUTPUT_PRIORITY: int(OutputPriority.UTI)})
    d = a.decide(NOW, _cmd(OutputPriority.SBU), "active")
    assert d.write and Holding.OUTPUT_PRIORITY in d.registers


def test_unsafe_command_is_corrected_before_write():
    a = _applier()
    d = a.decide(NOW, InverterCommand(OutputPriority.SBU, ChargerPriority.SNU, 999, 1, 0), "active")
    assert d.issues, "команда поза межами обладнання має бути виправлена, а виправлення — в журналі"
    cfg = load_config()
    assert d.registers[Holding.AC_CHARGE_CURRENT_A] <= cfg.inverter.max_ac_charge_current_a
    assert d.registers[Holding.BAT_LOW_TO_UTI] >= int(cfg.battery.soc_cutoff_pct)


def test_write_rate_is_capped_and_releases_after_an_hour():
    a = _applier(max_writes_per_hour=3)
    modes = [OutputPriority.SBU, OutputPriority.UTI, OutputPriority.SOL]
    for i, m in enumerate(modes):
        t = NOW + timedelta(minutes=5 * i)
        d = a.decide(t, _cmd(m), "active")
        assert d.write
        a.confirm(t, d.registers)

    blocked = a.decide(NOW + timedelta(minutes=20), _cmd(OutputPriority.UTI), "active")
    assert not blocked.write and "межа" in blocked.reason

    # Через годину вікно звільняється.
    later = NOW + timedelta(hours=1, minutes=30)
    assert a.decide(later, _cmd(OutputPriority.UTI), "active").write


def test_only_command_registers_are_touched():
    """Решта налаштувань інвертора належить власнику — система їх не чіпає."""
    a = _applier()
    a.observe({int(Holding.BATTERY_TYPE): 3, Holding.OUTPUT_PRIORITY: int(OutputPriority.UTI)})
    assert Holding.BATTERY_TYPE not in a.state
    d = a.decide(NOW, _cmd(), "active")
    assert set(d.registers) <= {int(r) for r in COMMAND_REGISTERS}


def test_guard_override_beats_the_plan():
    """Захист по напрузі перебиває економічний план, але в тих самих межах."""
    from hems.control.voltage import VoltageGuard, VoltageLimits

    guard = VoltageGuard(VoltageLimits(trip_samples=1))
    guard.decide(NOW, 180.0, 98.0, None, {})
    assert guard.active

    a = _applier()
    plan = InverterCommand(OutputPriority.UTI, ChargerPriority.SNU, 20, 30, 40)
    d = a.decide(NOW, plan, "active", override=guard.override)
    assert d.write
    assert d.registers[Holding.OUTPUT_PRIORITY] == int(OutputPriority.SBU)
    assert d.registers[Holding.CHARGER_PRIORITY] == int(ChargerPriority.OSO)
    assert "захисту" in d.reason


def test_guard_registers_are_not_written_in_shadow():
    """Режим захисту власний: shadow у ньому означає «лише журнал»."""
    a = _applier()
    regs = {Holding.OUTPUT_PRIORITY: int(OutputPriority.SBU),
            Holding.CHARGER_PRIORITY: int(ChargerPriority.OSO)}
    for mode in ("off", "shadow"):
        d = a.decide_registers(NOW, regs, mode, ok="захист")
        assert not d.write and "не пишемо" in d.reason
    assert a.decide_registers(NOW, regs, "active", ok="захист").write


def test_guard_write_is_rate_capped_like_any_other():
    a = _applier(max_writes_per_hour=1)
    first = a.decide_registers(
        NOW, {Holding.OUTPUT_PRIORITY: int(OutputPriority.SBU)}, "active", ok="захист")
    assert first.write
    a.confirm(NOW, first.registers)
    blocked = a.decide_registers(
        NOW + timedelta(minutes=1), {Holding.OUTPUT_PRIORITY: int(OutputPriority.UTI)},
        "active", ok="захист")
    assert not blocked.write and "межа" in blocked.reason
