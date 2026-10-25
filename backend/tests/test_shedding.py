from hems.control.shedding import Appliance, SheddingAction, plan, saved_w

BOILER = Appliance("switch.boiler", "Бойлер", "outage", 2000)
PUMP = Appliance("switch.pump", "Насос котла", "keep", 60)
HEATER = Appliance("climate.heater", "Обігрівач", "if_short", 1500)
ALL = [BOILER, PUMP, HEATER]


def test_nothing_is_shed_while_grid_is_on():
    assert plan(ALL, outage_active=False, charge_is_enough=True) == []


def test_outage_sheds_marked_appliances_only():
    actions = plan(ALL, outage_active=True, charge_is_enough=True)
    assert [a.entity_id for a in actions] == ["switch.boiler"]
    assert actions[0].turn_off


def test_critical_appliance_is_never_touched():
    """Насос котла лишається під живленням навіть коли заряду бракує."""
    actions = plan(ALL, outage_active=True, charge_is_enough=False)
    assert "switch.pump" not in [a.entity_id for a in actions]


def test_conditional_appliance_waits_until_charge_runs_short():
    enough = plan(ALL, outage_active=True, charge_is_enough=True)
    short = plan(ALL, outage_active=True, charge_is_enough=False)
    assert "climate.heater" not in [a.entity_id for a in enough]
    assert "climate.heater" in [a.entity_id for a in short]


def test_unknown_charge_does_not_trigger_conditional_shedding():
    actions = plan(ALL, outage_active=True, charge_is_enough=None)
    assert "climate.heater" not in [a.entity_id for a in actions]


def test_appliances_come_back_when_grid_returns():
    """Система не має права лишати прилад вимкненим, коли потреби вже немає."""
    actions = plan(ALL, outage_active=False, charge_is_enough=True, currently_on=set())
    assert {a.entity_id for a in actions} == {"switch.boiler", "climate.heater"}
    assert all(not a.turn_off for a in actions)


def test_already_on_appliances_are_left_alone():
    on = {"switch.boiler", "climate.heater"}
    assert plan(ALL, outage_active=False, charge_is_enough=True, currently_on=on) == []


def test_saved_power_counts_only_what_is_switched_off():
    actions = plan(ALL, outage_active=True, charge_is_enough=False)
    assert saved_w(actions, ALL) == 3500
    assert saved_w([SheddingAction("switch.x", "x", False, "")], ALL) == 0
