from datetime import datetime, timedelta

from hems.analysis.outages import detect, recommend_reserve_pct, summarise

BASE = datetime(2026, 11, 2, 18, 0, 0)


def rows(*spec):
    """spec: (хвилина від 18:00, напруга мережі, потужність АКБ, SOC, навантаження)"""
    return [
        {"ts": (BASE + timedelta(minutes=m)).isoformat(timespec="seconds"),
         "grid_v": gv, "battery_w": bw, "soc": soc, "load_w": load}
        for m, gv, bw, soc, load in spec
    ]


def test_detect_outage_between_grid_samples():
    data = rows(
        (0, 230.0, -5.0, 100, 300),
        (10, 0.0, 300.0, 100, 300),   # мережа зникла
        (70, 0.0, 300.0, 94, 300),
        (80, 231.0, -40.0, 94, 300),  # мережа повернулась
    )
    [outage] = detect(data)
    assert outage.minutes == 60.0
    assert outage.soc_used_pct == 6.0
    assert outage.energy_kwh == 0.3  # 300 Вт протягом години
    assert not outage.ongoing


def test_single_dip_is_not_an_outage():
    assert detect(rows((0, 230.0, 0.0, 100, 300), (1, 0.0, 10.0, 100, 300),
                       (2, 229.0, 0.0, 100, 300))) == []


def test_ongoing_outage_is_marked():
    [outage] = detect(rows((0, 0.0, 250.0, 90, 250), (30, 0.0, 250.0, 85, 250)))
    assert outage.ongoing and outage.end is None


def test_reserve_covers_measured_outages():
    data = rows((0, 230.0, 0.0, 100, 300), (10, 0.0, 500.0, 100, 300),
                (70, 0.0, 500.0, 90, 300), (80, 230.0, 0.0, 90, 300))
    rec = recommend_reserve_pct(detect(data), usable_kwh=4.6, cutoff_pct=20)
    assert rec["outages"] == 1
    assert rec["reserve_pct"] == 30.9  # 20 % відсічки + 0.5 кВт·год із 4.6


def test_reserve_without_data_is_unknown():
    assert recommend_reserve_pct([], usable_kwh=4.6, cutoff_pct=20)["reserve_pct"] is None


def test_summarise_counts_hours_the_outage_covered():
    data = rows((0, 230.0, 0.0, 100, 300), (10, 0.0, 600.0, 100, 300),
                (130, 0.0, 600.0, 85, 300), (140, 230.0, 0.0, 85, 300))
    st = summarise(detect(data), usable_kwh=4.6, cutoff_pct=20)
    assert st["count"] == 1 and st["longest_minutes"] == 120
    # Відключення 18:10–20:10 торкнулось годин 18, 19 і 20
    assert [h for h, n in enumerate(st["by_hour"]) if n] == [18, 19, 20]


def test_summarise_without_outages_is_zeroed():
    st = summarise([], usable_kwh=4.6, cutoff_pct=20)
    assert st["count"] == 0 and st["median_kwh"] == 0.0 and sum(st["by_hour"]) == 0


def test_failed_read_does_not_split_an_outage():
    """Один рядок без напруги мережі — збій опитування, а не повернення світла."""
    data = rows((0, 230.0, 0.0, 100, 300), (10, 0.0, 300.0, 100, 300),
                (40, 0.0, 300.0, 95, 300), (70, 0.0, 300.0, 90, 300),
                (80, 230.0, 0.0, 90, 300))
    data[2]["grid_v"] = None  # блок регістрів не відповів
    [outage] = detect(data)
    assert outage.minutes == 60.0 and not outage.ongoing


def test_planned_outage_is_recognised_by_schedule():
    from datetime import datetime
    from hems.analysis.outages import classify_ongoing
    windows = [(datetime(2026, 11, 2, 18, 0), datetime(2026, 11, 2, 22, 0))]
    kind, end = classify_ongoing(datetime(2026, 11, 2, 18, 4), datetime(2026, 11, 2, 19, 0), windows)
    assert kind == "planned" and end.hour == 22


def test_outage_outside_schedule_is_emergency():
    from datetime import datetime
    from hems.analysis.outages import classify_ongoing
    windows = [(datetime(2026, 11, 2, 18, 0), datetime(2026, 11, 2, 22, 0))]
    kind, end = classify_ongoing(datetime(2026, 11, 2, 9, 0), datetime(2026, 11, 2, 9, 30), windows)
    assert kind == "emergency" and end is None


def test_emergency_end_is_guessed_from_history():
    from datetime import datetime
    from hems.analysis.outages import assumed_end
    data = rows((0, 230.0, 0.0, 100, 300), (10, 0.0, 300.0, 100, 300),
                (70, 0.0, 300.0, 94, 300), (80, 230.0, 0.0, 94, 300))
    history = detect(data)
    guess = assumed_end(datetime(2026, 11, 3, 9, 0), history)
    assert guess == datetime(2026, 11, 3, 10, 0)  # минуле відключення тривало годину


def test_no_guess_without_history():
    from datetime import datetime
    from hems.analysis.outages import assumed_end
    assert assumed_end(datetime(2026, 11, 3, 9, 0), []) is None
