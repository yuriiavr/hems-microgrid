from datetime import date, datetime

from hems.outages.registry import load_registry
from hems.outages.schedule import DaySchedule, Window, next_window, required_soc_pct


def test_window_over_midnight_counts_to_next_day():
    w = Window(start="22:00", end="02:00")
    s, e = w.bounds(date(2026, 11, 2))
    assert (e - s).total_seconds() / 3600 == 4
    assert e.day == 3


def test_next_window_skips_finished_ones():
    sched = DaySchedule(date="2026-11-02", windows=[
        Window(start="08:00", end="12:00"),
        Window(start="18:00", end="22:00"),
    ])
    w, start, _ = next_window([sched], datetime(2026, 11, 2, 13, 0))
    assert w.start == "18:00" and start.hour == 18


def test_current_window_counts_as_nearest():
    sched = DaySchedule(date="2026-11-02", windows=[Window(start="18:00", end="22:00")])
    w, _, _ = next_window([sched], datetime(2026, 11, 2, 19, 30))
    assert w.start == "18:00"


def test_no_windows_left():
    sched = DaySchedule(date="2026-11-02", windows=[Window(start="08:00", end="12:00")])
    assert next_window([sched], datetime(2026, 11, 2, 23, 0)) is None


def test_required_soc_adds_cutoff():
    # 300 Вт × 4 год = 1.2 кВт·год із 4.6 корисних = 26.1 % понад відсічку 20 %
    assert required_soc_pct(4, 300, usable_kwh=4.6, cutoff_pct=20) == 46.1


def test_registry_marks_api_backed_providers():
    reg = load_registry()
    assert len(reg.regions()) > 20
    kyiv = reg.get("yasno-kyiv")
    assert kyiv.source == "yasno" and kyiv.region_id == 25 and kyiv.dso_id == 902
    # Для операторів без API лишається тільки підказка зі стандартними чергами.
    assert reg.groups_for("lvivoblenergo") == reg.fallback_groups


def test_yasno_slots_merge_into_windows():
    from hems.outages.sources.yasno import slots_to_windows
    slots = [
        {"start": 0, "end": 810, "type": "NotPlanned"},
        {"start": 810, "end": 1020, "type": "Definite"},
        {"start": 1020, "end": 1230, "type": "NotPlanned"},
        {"start": 1230, "end": 1440, "type": "Definite"},
    ]
    assert [(w.start, w.end) for w in slots_to_windows(slots)] == [("13:30", "17:00"), ("20:30", "00:00")]


def test_yasno_merges_adjacent_outage_slots():
    from hems.outages.sources.yasno import slots_to_windows
    slots = [{"start": 600, "end": 720, "type": "Definite"},
             {"start": 720, "end": 840, "type": "Definite"}]
    assert [(w.start, w.end) for w in slots_to_windows(slots)] == [("10:00", "14:00")]


def test_resolve_group_maps_address_lookup_to_schedule_key():
    """Пошук за адресою віддає основний номер, розклад ключований з підчергою."""
    from hems.outages.sources.yasno import resolve_group
    raw = {"19.1": {}, "20.1": {}, "1.1": {}}
    assert resolve_group(raw, "19") == ["19.1"]
    assert resolve_group(raw, 19) == ["19.1"]          # API віддає число, не рядок
    assert resolve_group(raw, "19.1") == ["19.1"]      # вже готовий ключ
    assert resolve_group(raw, "99") == []
    assert resolve_group(raw, None) == []


def test_resolve_group_returns_all_subgroups():
    """Якщо підчерг кілька — вибір за користувачем, а не за нашим здогадом."""
    from hems.outages.sources.yasno import resolve_group
    assert resolve_group({"7.1": {}, "7.2": {}, "8.1": {}}, "7") == ["7.1", "7.2"]
