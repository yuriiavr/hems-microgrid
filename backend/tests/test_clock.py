"""Годинник інвертора: конвенція року, поправка на серію записів, запобіжник.

Годинник пілоту за три тижні набіг приблизно на годину вперед. Поки він
бреше, брешуть вікна живлення й заряду від мережі (програми 3–6) і позначки
часу в журналі аварій самого інвертора.
"""

import asyncio
from datetime import datetime, timedelta

import pytest

from hems.api import app as api
from hems.api.settings import UserSettings
from hems.devices.growatt_spf import Holding
from hems.devices.spf_modbus import (
    CLOCK_WORDS,
    CLOCK_WRITE_LEAD_S,
    clock_drift_s,
    clock_registers,
    clock_sync_registers,
    inverter_clock,
)

NOW = datetime(2026, 11, 6, 21, 14, 3)
YEAR = int(Holding.SYS_YEAR)


def test_year_follows_the_convention_the_device_itself_uses():
    """Прошивка 100.08 тримає повний рік, протокол v0.14 описує зсув від 2000.

    Писати «за документацією» не можна: на пілоті це поставило б 2000-й рік.
    """
    assert clock_registers(NOW, year_now=2026)[YEAR] == 2026
    assert clock_registers(NOW, year_now=26)[YEAR] == 26
    assert clock_registers(NOW)[YEAR] == 2026  # без підказки — за прошивкою


@pytest.mark.parametrize("year_now", [2026, 26, None])
def test_registers_read_back_as_the_same_moment(year_now):
    assert inverter_clock(clock_registers(NOW, year_now)) == NOW


def test_sync_aims_ahead_by_the_length_of_the_write_sequence():
    """Шість регістрів пишуться по одному з витримкою протоколу між командами.

    Якщо цілитися в «зараз», до кінця серії годинник уже відстане на її
    тривалість — і то щоразу в один бік.
    """
    target = inverter_clock(clock_sync_registers(NOW, 2026))
    assert target == NOW + timedelta(seconds=CLOCK_WRITE_LEAD_S)
    assert CLOCK_WRITE_LEAD_S >= CLOCK_WORDS  # протокол вимагає ≥ 850 мс на команду


def test_drift_is_positive_when_the_inverter_runs_fast():
    fast = clock_registers(NOW + timedelta(hours=1), 2026)
    assert clock_drift_s(fast, NOW) == pytest.approx(3600)


def test_drift_is_measured_against_the_read_time_not_the_current_time():
    """Образ регістрів оновлюється раз на хвилину.

    Якби розбіжність рахувалася від «зараз», застарілий образ сам по собі
    показував би хвилину зсуву — і кнопка «виставити» блимала б на справному
    годиннику.
    """
    regs = clock_registers(NOW, 2026)
    assert api._clock_view(regs, NOW)["drift_s"] == 0.0
    assert api._clock_view(regs, NOW + timedelta(minutes=5))["drift_s"] == -300.0


def test_view_survives_registers_that_did_not_answer():
    assert api._clock_view({}, NOW)["drift_s"] is None


class FakePoller:
    """Інвертор, годинник якого зсунутий на задану кількість секунд."""

    def __init__(self, drift_s: float, year_now: int = 2026):
        self.drift_s, self.year_now = drift_s, year_now
        self.written: list[dict[int, int]] = []
        self.holding: dict[int, int] = {}
        self.holding_at: datetime | None = None

    async def read_now(self, start: int, count: int, function: int = 3) -> dict[int, int]:
        assert (start, count) == (YEAR, CLOCK_WORDS)
        return clock_registers(datetime.now() + timedelta(seconds=self.drift_s), self.year_now)

    async def write(self, values: dict[int, int]) -> list[str]:
        self.written.append(dict(values))
        self.drift_s = 0.0
        return []


@pytest.fixture
def no_verify_delay(monkeypatch):
    monkeypatch.setattr(api, "CLOCK_VERIFY_DELAY_S", 0.0)


def test_small_drift_is_left_alone(monkeypatch, no_verify_delay):
    """Кожен запис — цикл перезапису памʼяті пристрою. Хвилина того не варта."""
    poller = FakePoller(drift_s=30)
    monkeypatch.setattr(api.app.state, "poller", poller, raising=False)
    result = asyncio.run(api._sync_clock())
    assert result["write"] is False and not poller.written
    assert "не чіпаємо" in result["reason"]


def test_hour_of_drift_is_corrected_and_verified(monkeypatch, no_verify_delay):
    poller = FakePoller(drift_s=3700)
    monkeypatch.setattr(api.app.state, "poller", poller, raising=False)
    result = asyncio.run(api._sync_clock())
    assert result["write"] is True
    assert len(poller.written) == 1
    written = inverter_clock(poller.written[0])
    assert abs((written - datetime.now()).total_seconds() - CLOCK_WRITE_LEAD_S) < 2
    assert abs(result["before"]["drift_s"] - 3700) < 2
    assert abs(result["after"]["drift_s"]) < 2  # перечитали з пристрою, а не повірили собі
    assert poller.holding and poller.holding_at is not None


def test_owner_can_insist_on_a_write_inside_the_tolerance(monkeypatch, no_verify_delay):
    poller = FakePoller(drift_s=10)
    monkeypatch.setattr(api.app.state, "poller", poller, raising=False)
    assert asyncio.run(api._sync_clock(force=True))["write"] is True


def test_a_write_that_failed_is_reported_as_a_failure(monkeypatch, no_verify_delay):
    poller = FakePoller(drift_s=3700)

    async def refuse(values):
        return ["запис 45=2026: ModbusException: no response"]

    poller.write = refuse  # type: ignore[method-assign]
    monkeypatch.setattr(api.app.state, "poller", poller, raising=False)
    result = asyncio.run(api._sync_clock())
    assert result["write"] is False and "запис не вдався" in result["reason"]


def test_autosync_is_off_until_the_owner_turns_it_on():
    """Запис у чуже обладнання дозволяє власник, а не значення за замовчуванням."""
    assert UserSettings().clock_autosync is False


def test_sync_keeps_the_offset_convention_of_an_older_firmware(monkeypatch, no_verify_delay):
    poller = FakePoller(drift_s=3700, year_now=26)
    monkeypatch.setattr(api.app.state, "poller", poller, raising=False)
    asyncio.run(api._sync_clock())
    assert poller.written[0][YEAR] == 26
