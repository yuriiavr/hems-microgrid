from datetime import datetime, timedelta

from hems.analysis.profile import build

MONDAY = datetime(2026, 10, 19)  # понеділок
SATURDAY = datetime(2026, 10, 24)


def rows(day: datetime, per_hour: dict[int, float], days: int = 3):
    out = []
    for d in range(days):
        for hour, load in per_hour.items():
            for minute in (0, 10, 20, 30, 40, 50):
                ts = day + timedelta(days=d * 7, hours=hour, minutes=minute)
                out.append({"ts": ts.isoformat(), "load_w": load})
    return out


def test_profile_separates_hours():
    p = build(rows(MONDAY, {3: 100.0, 19: 600.0}))
    assert p is not None
    assert p.workday_mean[3] == 100.0 and p.workday_mean[19] == 600.0


def test_expected_load_follows_time_of_day():
    """Та сама помилка, що дала промах 18.10: нічний рівень не можна тягти у вечір."""
    p = build(rows(MONDAY, {3: 100.0, 19: 600.0}))
    night = datetime(2026, 10, 26, 3, 0)
    evening = datetime(2026, 10, 26, 19, 0)
    assert p.expected_w(night, night + timedelta(hours=1)) == 100.0
    assert p.expected_w(evening, evening + timedelta(hours=1)) == 600.0


def test_window_averages_across_hours():
    p = build(rows(MONDAY, {18: 200.0, 19: 600.0}))
    start = datetime(2026, 10, 26, 18, 0)
    assert p.expected_w(start, start + timedelta(hours=2)) == 400.0


def test_weekend_kept_apart_from_workdays():
    data = rows(MONDAY, {12: 150.0}) + rows(SATURDAY, {12: 900.0})
    p = build(data)
    assert p.workday_mean[12] == 150.0 and p.weekend_mean[12] == 900.0


def test_unknown_hour_falls_back_to_overall_mean():
    p = build(rows(MONDAY, {3: 100.0, 19: 600.0}))
    noon = datetime(2026, 10, 26, 12, 0)
    assert p.expected_w(noon, noon + timedelta(hours=1)) == p.overall_mean


def test_conservative_estimate_is_not_below_mean():
    data = rows(MONDAY, {19: 400.0})
    data += [{"ts": (MONDAY + timedelta(hours=19, minutes=5)).isoformat(), "load_w": 1200.0}]
    p = build(data)
    start = datetime(2026, 10, 26, 19, 0)
    assert p.expected_w(start, start + timedelta(hours=1), conservative=True) >= p.expected_w(start, start + timedelta(hours=1))


def test_energy_includes_inverter_overhead():
    p = build(rows(MONDAY, {19: 500.0}))
    start = datetime(2026, 10, 26, 19, 0)
    assert p.energy_kwh(start, start + timedelta(hours=2), overhead_w=116) == 1.232


def test_no_data_gives_no_profile():
    assert build([]) is None
