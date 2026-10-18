from datetime import datetime

from hems.devices.spf_modbus import blocks, clock_drift_s, decode_settings, decode_telemetry


def test_blocks_do_not_cross_45_boundaries():
    assert blocks(0, 90) == [(0, 45), (45, 45)]
    assert blocks(40, 20) == [(40, 5), (45, 15)]
    assert blocks(90, 45) == [(90, 45)]


def test_decode_scaled_32bit_and_signed():
    regs = {
        17: 5312,  # 53.12 В
        18: 87,  # SOC 87 %
        3: 0, 4: 12345,  # PV1 1234.5 Вт
        77: 0xFFFF, 78: 0xFC18,  # −1000 → −100.0 Вт (заряд)
    }
    t = decode_telemetry(regs)
    assert t["battery_voltage"] == 53.12
    assert t["battery_soc"] == 87
    assert t["pv1_power"] == 1234.5
    assert t["battery_power"] == -100.0
    assert "pv2_power" not in t  # регістрів немає — поле пропущено


def test_decode_settings_lithium_thresholds_in_percent():
    h = {1: 0, 2: 2, 37: 20, 95: 50, 82: 10, 38: 30, 39: 3}
    s = decode_settings(h)
    assert s["Пріоритет живлення навантаження (1)"] == "SBU (0)"
    assert s["Пріоритет заряду АКБ (2)"] == "OSO (2)"
    assert s["Перехід АКБ → мережа (37)"] == "20 %"
    assert s["Тип АКБ (39)"] == "Lithium"


def test_clock_drift():
    h = {45: 26, 46: 10, 47: 18, 48: 12, 49: 0, 50: 30}
    assert clock_drift_s(h, now=datetime(2026, 10, 18, 12, 0, 0)) == 30
