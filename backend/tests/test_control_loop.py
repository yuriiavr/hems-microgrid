from datetime import datetime, timedelta

from hems.analysis.profile import build
from hems.control.loop import decide, required_soc_for_window

# Виміряна на пілоті модель витрати: постійні 32 Вт плюс ККД перетворення 0.959.
USABLE, CUTOFF, FIXED, ETA = 4.62, 5.0, 32.0, 0.959
CHEAP = {23, 0, 1, 2, 3, 4, 5, 6}
DAY = datetime(2026, 11, 2, 14, 0)  # понеділок, дорога година
NIGHT = datetime(2026, 11, 3, 1, 0)


def profile_at(load_w: float):
    rows = []
    for d in range(3):
        for hour in range(24):
            for minute in (0, 15, 30, 45):
                ts = datetime(2026, 10, 19 + d, hour, minute)
                rows.append({"ts": ts.isoformat(), "load_w": load_w})
    return build(rows)


def call(now, soc, window=None, outage=False, profile=None):
    return decide(now, soc, outage, window, CHEAP, profile, 300.0, FIXED, ETA, USABLE, CUTOFF)


def test_required_soc_grows_with_window_length():
    p = profile_at(400)
    short = required_soc_for_window(DAY, DAY + timedelta(hours=2), p, 300, FIXED, ETA, USABLE, CUTOFF)
    long = required_soc_for_window(DAY, DAY + timedelta(hours=8), p, 300, FIXED, ETA, USABLE, CUTOFF)
    assert CUTOFF < short < long <= 100


def test_does_not_charge_during_outage():
    d = call(DAY, 40.0, outage=True)
    assert not d.charge and "відключення" in d.reason


def test_charges_in_expensive_hour_when_window_needs_it():
    """Саме цей випадок ламає статичне нічне вікно: 21.10 після довгого відключення
    батарея лишилась на 28 %, а наступне прийшло за три хвилини."""
    window = (DAY + timedelta(hours=1), DAY + timedelta(hours=5))
    d = call(DAY, 28.0, window=window, profile=profile_at(400))
    assert d.charge and "бракує заряду" in d.reason
    assert d.required_soc_pct and d.required_soc_pct > 28


def test_waits_for_cheap_hour_when_charge_is_enough():
    window = (DAY + timedelta(hours=1), DAY + timedelta(hours=3))
    d = call(DAY, 90.0, window=window, profile=profile_at(400))
    assert not d.charge and "дорога" in d.reason


def test_charges_at_night_to_top_up():
    d = call(NIGHT, 80.0, profile=profile_at(400))
    assert d.charge and "дешева" in d.reason
    assert d.cheap_hour


def test_full_battery_is_left_alone_even_at_night():
    assert not call(NIGHT, 99.5).charge


def test_unknown_soc_errs_on_the_safe_side():
    d = call(DAY, None)
    assert d.charge and "невідомий" in d.reason


def test_no_schedule_means_price_decides():
    assert not call(DAY, 80.0).charge
    assert call(NIGHT, 80.0).charge
