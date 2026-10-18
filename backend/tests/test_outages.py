from datetime import datetime, timedelta

from hems.analysis.outages import detect, recommend_reserve_pct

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
