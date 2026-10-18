from datetime import datetime

from hems.devices.growatt_spf import decode_cells
from hems.devices.spf_modbus import (
    blocks,
    clock_drift_s,
    decode_settings,
    decode_telemetry,
    inverter_clock,
)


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
    h = {1: 0, 2: 2, 37: 200, 95: 500, 82: 100, 38: 30, 39: 3}
    s = decode_settings(h)
    assert s["Пріоритет живлення навантаження (1)"] == "SBU (0)"
    assert s["Пріоритет заряду АКБ (2)"] == "OSO (2)"
    assert s["Перехід АКБ → мережа (37)"] == "20.0 %"
    assert s["Тип АКБ (39)"] == "Lithium"


def test_clock_drift():
    h = {45: 26, 46: 10, 47: 18, 48: 12, 49: 0, 50: 30}
    assert clock_drift_s(h, now=datetime(2026, 10, 18, 12, 0, 0)) == 30


def test_clock_accepts_full_year_from_firmware_100_08():
    """Прошивка пілотного SPF 6000 ES Plus пише в регістр 45 повний рік."""
    h = {45: 2011, 46: 2, 47: 11, 48: 23, 49: 37, 50: 16}
    assert inverter_clock(h) == datetime(2011, 2, 11, 23, 37, 16)
    assert decode_settings(h)["Годинник інвертора (45–50)"] == "2011-02-11 23:37:16"


def test_clock_missing_or_invalid_registers():
    assert inverter_clock({45: 26, 46: 10}) is None
    assert clock_drift_s({45: 26, 46: 13, 47: 40, 48: 0, 49: 0, 50: 0}) is None


def test_lithium_thresholds_use_tenths_of_percent():
    """З живим BMS інвертор тримає пороги у десятих відсотка: 200 = 20.0 %."""
    h = {39: 3, 37: 500, 82: 200, 95: 950}
    s = decode_settings(h)
    assert s["Перехід АКБ → мережа (37)"] == "50.0 %"
    assert s["Відсічка розряду (82)"] == "20.0 %"
    assert s["Повернення мережа → АКБ (95)"] == "95.0 %"


def test_decode_cells_skips_empty_slots():
    assert decode_cells({213: 3362, 214: 3373, 215: 3346}) == [3.362, 3.373, 3.346]
    assert decode_cells({}) == []  # немає зв'язку з BMS — блок нульовий
