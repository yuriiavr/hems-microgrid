"""Захист по напрузі: переходи автомата й межі, за які він не має права вийти.

Числа в тестах — не вигадані: це справжні зчитування з пілоту за 03.11.2026,
коли напруга просіла до 122 В, а інвертор вісім хвилин тримав нижче 180 В.
"""

from __future__ import annotations

from datetime import datetime, timedelta

from hems.control.voltage import (
    DERATING_WARNING,
    PROTECT_REGISTERS,
    VoltageGuard,
    VoltageLimits,
)
from hems.devices.growatt_spf import ChargerPriority, Holding, OutputPriority

NOW = datetime(2026, 11, 3, 10, 50)
# Те, що справді стояло в інверторі на пілоті: живлення від мережі, заряд
# «PV і мережа одночасно».
HOLDING = {
    int(Holding.OUTPUT_PRIORITY): int(OutputPriority.UTI),
    int(Holding.CHARGER_PRIORITY): int(ChargerPriority.SNU),
}


def _guard(**kw) -> VoltageGuard:
    return VoltageGuard(VoltageLimits(**kw))


def _feed(guard: VoltageGuard, volts, *, start=NOW, step_s=13, soc=98.0, warnings=None):
    """Прогнати послідовність зчитувань, повернути всі події."""
    events = []
    for i, v in enumerate(volts):
        e = guard.decide(start + timedelta(seconds=i * step_s), v, soc, warnings, HOLDING)
        if e is not None:
            events.append(e)
    return events


def test_single_dip_does_not_switch_the_house():
    """Одна проба 13 с — не причина перемикати дім: так реагує лише дрижання."""
    g = _guard(trip_samples=2)
    assert _feed(g, [217.0, 180.0, 217.0, 216.0]) == []
    assert not g.active


def test_sustained_sag_switches_to_battery():
    g = _guard(trip_samples=2)
    events = _feed(g, [215.0, 187.2, 185.2, 183.5])
    assert len(events) == 1
    ev = events[0]
    assert ev.kind == "trip"
    assert g.active
    assert ev.registers == {int(k): v for k, v in PROTECT_REGISTERS.items()}
    # Обидва регістри: і джерело, і заборона заряду з просілої мережі.
    assert ev.registers[int(Holding.OUTPUT_PRIORITY)] == int(OutputPriority.SBU)
    assert ev.registers[int(Holding.CHARGER_PRIORITY)] == int(ChargerPriority.OSO)


def test_inverter_warning_trips_without_waiting():
    """Інвертор уже пищить і напруга поза нормою — витримку не вичікуємо."""
    g = _guard(trip_samples=5)
    events = _feed(g, [174.3], warnings=[DERATING_WARNING])
    assert len(events) == 1 and events[0].kind == "trip"
    assert DERATING_WARNING in events[0].reason


def test_warning_alone_is_not_a_reason():
    """Те саме попередження буває від перевантаження й перегріву — при добрій
    напрузі перехід на батарею нічого не лікує, тож його не робимо."""
    g = _guard(trip_samples=5)
    assert _feed(g, [228.0, 230.0], warnings=[DERATING_WARNING]) == []
    assert not g.active


def test_overvoltage_trips_too():
    """Перенапруга нищить техніку швидше за просідання, і саме її дає
    обрив нуля — захист мусить ловити обидві сторони."""
    g = _guard(trip_samples=2)
    events = _feed(g, [258.0, 261.0])
    assert len(events) == 1 and events[0].kind == "trip"
    assert "піднялася" in events[0].reason


def test_flapping_grid_does_not_flap_the_house():
    """Справжня послідовність з пілоту о 10:52: 172 → 186 → 176 В за 40 с.
    Гістерезис і витримка мусять дати рівно одне перемикання."""
    g = _guard(trip_samples=2, release_s=300)
    real = [187.2, 185.2, 183.5, 181.5, 180.8, 180.8, 178.8, 176.3, 177.5,
            174.3, 174.8, 172.1, 186.5, 179.3, 176.5, 177.8, 175.3, 176.3]
    events = _feed(g, real)
    assert [e.kind for e in events] == ["trip"]
    assert g.active, "мережа ще погана — захист тримається"


def test_release_needs_the_voltage_to_hold():
    g = _guard(trip_samples=2, release_s=300, release_low_v=215.0)
    _feed(g, [187.0, 185.0])
    assert g.active

    # Напруга повернулася, але витримка ще не вийшла.
    t = NOW + timedelta(minutes=10)
    assert _feed(g, [220.0] * 10, start=t, step_s=13) == []
    assert g.active

    # Через пʼять хвилин стабільної напруги — повертаємо мережу.
    late = g.decide(t + timedelta(minutes=6), 220.0, 98.0, None, HOLDING)
    assert late is not None and late.kind == "release"
    assert not g.active


def test_release_restores_what_the_owner_had():
    """Повертаємо саме ті значення, що стояли до спрацювання, а не «типові»."""
    g = _guard(trip_samples=1, release_s=0)
    _feed(g, [180.0])
    assert g.active
    ev = g.decide(NOW + timedelta(minutes=10), 220.0, 98.0, None, HOLDING)
    ev = ev or g.decide(NOW + timedelta(minutes=11), 220.0, 98.0, None, HOLDING)
    assert ev is not None and ev.kind == "release"
    assert ev.registers == HOLDING


def test_half_recovered_voltage_does_not_release():
    """210 В — уже в нормі за ДСТУ, але ще в зоні гістерезису: не повертаємось."""
    g = _guard(trip_samples=1, release_low_v=215.0, release_s=60)
    _feed(g, [180.0])
    assert g.active
    assert _feed(g, [210.0] * 20, start=NOW + timedelta(minutes=5)) == []
    assert g.active


def test_guard_does_not_trip_on_empty_battery():
    """Погана напруга краща за темряву: без заряду захист не вмикається."""
    g = _guard(trip_samples=1, min_soc_pct=20.0)
    events = _feed(g, [150.0, 148.0, 150.0], soc=12.0)
    assert [e.kind for e in events] == ["blocked"], "подію пишемо один раз, а не щопроби"
    assert not g.active


def test_discharged_battery_returns_the_house_to_bad_grid():
    g = _guard(trip_samples=1, min_soc_pct=20.0)
    _feed(g, [180.0], soc=98.0)
    assert g.active
    ev = g.decide(NOW + timedelta(hours=6), 180.0, 18.0, None, HOLDING)
    assert ev is not None and ev.kind == "forced_release"
    assert ev.registers == HOLDING, "повертаємо мережу, бо світло важливіше за якість"
    assert not g.active


def test_lost_telemetry_holds_the_current_state():
    """Зчитування зникло — рішення немає; захист, якщо він увімкнений, тримається."""
    g = _guard(trip_samples=1)
    _feed(g, [180.0])
    assert g.active
    assert g.decide(NOW + timedelta(minutes=1), None, None, None, HOLDING) is None
    assert g.active


def test_override_wins_over_the_planner():
    """Поки захист працює, економічний план не має права вернути дім на мережу."""
    g = _guard(trip_samples=1)
    plan = {
        Holding.OUTPUT_PRIORITY: int(OutputPriority.UTI),
        Holding.CHARGER_PRIORITY: int(ChargerPriority.SNU),
        Holding.AC_CHARGE_CURRENT_A: 20,
        Holding.BAT_LOW_TO_UTI: 50,
    }
    assert g.override(plan) == plan, "у нормі захист не чіпає план"

    _feed(g, [180.0])
    out = g.override(plan)
    assert out[Holding.OUTPUT_PRIORITY] == int(OutputPriority.SBU)
    assert out[Holding.CHARGER_PRIORITY] == int(ChargerPriority.OSO)
    # Пороги SOC — справа планувальника, захист їх не перевизначає.
    assert out[Holding.BAT_LOW_TO_UTI] == 50


def test_resume_after_restart_remembers_what_to_give_back():
    """Служба перезапустилася посеред просідання.

    Інвертор зберіг захисний режим, тож дім і далі на АКБ. Якщо автомат не
    відновити, він вважатиме це нормою й наступним спрацюванням запише як
    «те, що стояло до нього», уже власний захисний режим — і мережу дім не
    отримає взагалі.
    """
    first = _guard(trip_samples=1, release_s=0)
    trip = _feed(first, [180.0])[0]
    assert trip.restore == HOLDING, "у подію мусить потрапити режим власника"

    # Інвертор уже в захисному режимі: саме це прочитає новий процес.
    protective = {int(k): v for k, v in PROTECT_REGISTERS.items()}

    after = _guard(trip_samples=1, release_s=0)
    after.resume(NOW, trip.restore)
    assert after.active

    ev = after.decide(NOW + timedelta(minutes=10), 220.0, 98.0, None, protective)
    ev = ev or after.decide(NOW + timedelta(minutes=11), 220.0, 98.0, None, protective)
    assert ev is not None and ev.kind == "release"
    assert ev.registers == HOLDING, "повертаємо режим власника, а не свій захисний"


def test_protective_mode_is_never_mistaken_for_the_owners_choice():
    """Інвертор уже в захисному режимі, а автомат — ні (перезапуск без відновлення).

    Спокуса взяти прочитане за «режим власника» тут отруйна: захист запам'ятав
    би власний режим і на поверненні лишив дім на батареї назавжди. Краще
    порожньо: тоді видно, що даних немає, і їх бере resume з журналу.
    """
    protective = {int(k): v for k, v in PROTECT_REGISTERS.items()}
    fresh = _guard(trip_samples=1, release_s=0)
    ev = fresh.decide(NOW, 180.0, 98.0, None, protective)
    assert ev is not None and ev.kind == "trip"
    assert ev.restore == {}, "захисний режим не є вибором власника"


def test_owners_mode_is_remembered_while_the_grid_is_fine():
    """Режим власника беремо з усього часу справної мережі, а не з миті збою.

    Інакше достатньо, щоб саме в цю мить зчитування було застарілим — і
    повертати буде нічого.
    """
    g = _guard(trip_samples=1, release_s=0)
    g.observe_normal(HOLDING)          # мережа справна, бачимо вибір власника
    ev = g.decide(NOW, 180.0, 98.0, None, {})   # збій, зчитування регістрів немає
    assert ev is not None and ev.kind == "trip"
    assert ev.restore == HOLDING

    g.observe_normal({int(Holding.OUTPUT_PRIORITY): int(OutputPriority.SBU)})
    assert g.active, "у стані захисту спостереження не має права змінити базу"
    back = g.decide(NOW + timedelta(minutes=10), 220.0, 98.0, None, {})
    back = back or g.decide(NOW + timedelta(minutes=11), 220.0, 98.0, None, {})
    assert back is not None and back.registers == HOLDING
