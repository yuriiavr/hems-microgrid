import pytest

from hems.integrations.homeassistant import CONTROLLABLE, Entity, HomeAssistant, HomeAssistantError


def test_non_ascii_token_gives_readable_error():
    """Кирилиця чи «розумні» лапки з буфера інакше валять запит помилкою кодування."""
    ha = HomeAssistant("http://localhost:8123", "невірний")
    with pytest.raises(HomeAssistantError, match="недопустимі символи"):
        ha.ping()


def test_unreachable_host_is_reported_as_connection_problem():
    ha = HomeAssistant("http://127.0.0.1:1", "abc", timeout_s=1)
    with pytest.raises(HomeAssistantError, match="немає звʼязку"):
        ha.ping()


def test_entity_state_is_read_as_on_off():
    assert Entity("switch.a", "A", "on", "switch").is_on
    assert not Entity("switch.a", "A", "off", "switch").is_on


def test_only_switchable_domains_are_controllable():
    """Сенсори й камери вимикати не можна — їх немає в переліку."""
    assert "switch" in CONTROLLABLE and "light" in CONTROLLABLE
    assert "sensor" not in CONTROLLABLE and "camera" not in CONTROLLABLE


def test_device_with_climate_hides_its_feature_switches():
    """Кондиціонер приходить як climate плюс пʼять перемикачів його функцій —
    у списку приладів має лишитись один рядок."""
    from hems.integrations.homeassistant import primary_only
    ac = "4c43fed"
    items = [
        Entity("climate.ac", "Кондиціонер", "off", "climate", ac),
        Entity("switch.ac_panel_light", "Panel light", "off", "switch", ac),
        Entity("switch.ac_quiet_mode", "Quiet mode", "off", "switch", ac),
        Entity("switch.plug", "Розетка", "on", "switch", "other"),
    ]
    kept = [e.entity_id for e in primary_only(items)]
    assert kept == ["climate.ac", "switch.plug"]


def test_plain_switch_device_is_kept():
    from hems.integrations.homeassistant import primary_only
    items = [Entity("switch.boiler", "Бойлер", "on", "switch", "dev1")]
    assert primary_only(items) == items


def test_entities_without_device_are_not_dropped():
    from hems.integrations.homeassistant import primary_only
    items = [Entity("switch.x", "X", "on", "switch", None),
             Entity("climate.y", "Y", "off", "climate", None)]
    assert len(primary_only(items)) == 2
