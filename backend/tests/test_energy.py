from hems.analysis.energy import battery_draw_w, runtime_hours, soc_after_idle, soc_drop_pct

USABLE = 4.62  # 5.12 кВт·год з урахуванням ККД розряду й інвертора


def test_draw_includes_inverter_overhead():
    """Виміряно: з АКБ = 32 Вт + навантаження / 0.959 (32 056 проб, R² = 0.975)."""
    assert round(battery_draw_w(440, 32.0, 0.959)) == 491


def test_draw_never_negative_when_load_is_zero():
    assert battery_draw_w(0, 32.0, 0.959) == 32.0


def test_overhead_is_not_a_constant():
    """Головна помилка попередньої моделі: сталі 116 Вт на будь-якому навантаженні.

    Насправді накладні ростуть разом із навантаженням, і на типових для дому
    150–350 Вт вони в кілька разів менші за ті 116 Вт.
    """
    light = battery_draw_w(150, 32.0, 0.959) - 150
    heavy = battery_draw_w(2000, 32.0, 0.959) - 2000
    assert round(light) == 38 and round(heavy) == 118
    assert light < 116 < heavy


def test_soc_drop_matches_measured_outage():
    # Відключення 18.10: 556 Вт протягом 3.23 год забрали 35 % заряду
    assert round(soc_drop_pct(556, 3.23, USABLE)) == 39


def test_runtime_counts_only_energy_above_cutoff():
    # Від 95 % до відсічки 5 % при 500 Вт
    assert round(runtime_hours(95, 5, 500, USABLE), 1) == 8.3
    assert runtime_hours(95, 5, 0, USABLE) is None


def test_idle_drain_eats_charge_overnight():
    """23 Вт за 11 годин нічного спокою — близько 5 %, як і виміряно на пілоті."""
    assert round(soc_after_idle(100, 11, 23, USABLE)) == 95


def test_idle_drain_cannot_push_soc_below_zero():
    assert soc_after_idle(2, 100, 23, USABLE) == 0.0


def test_runtime_follows_the_daily_profile():
    """Увечері заряд тане швидше, ніж уночі — пласка оцінка цього не бачить."""
    from datetime import datetime

    from hems.analysis.energy import runtime_with_profile

    # 100 Вт уночі (00–06) і 900 Вт решту доби
    def load_at(m):
        return 100.0 if m.hour < 6 else 900.0

    night = runtime_with_profile(50, 5, USABLE, datetime(2026, 11, 2, 0, 0), load_at, 0)
    evening = runtime_with_profile(50, 5, USABLE, datetime(2026, 11, 2, 18, 0), load_at, 0)
    assert night > evening
    # Увечері 900 Вт з'їдять 2.08 кВт·год приблизно за 2.3 години
    assert 2.2 < evening < 2.4


def test_runtime_is_zero_when_already_at_cutoff():
    from datetime import datetime

    from hems.analysis.energy import runtime_with_profile
    assert runtime_with_profile(5, 5, USABLE, datetime(2026, 11, 2, 12, 0), lambda m: 300, 0) == 0.0
