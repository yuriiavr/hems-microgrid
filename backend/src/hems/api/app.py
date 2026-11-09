"""HTTP API дашборду: стан інвертора, історія, налаштування, живий канал.

    uv run uvicorn hems.api.app:app --host 0.0.0.0 --port 8000
"""

from __future__ import annotations

import asyncio
import contextlib
import time
import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
import numpy as np
import pandas as pd
from fastapi.staticfiles import StaticFiles

from datetime import date as Date, datetime, timedelta

from hems.analysis.energy import (
    battery_draw_w,
    runtime_hours,
    runtime_with_profile,
    soc_after_idle,
    soc_drop_pct,
)
from hems.analysis.profile import LoadProfile, build as build_profile
from hems.analysis.pv_fit import AZ_STEP, EL_STEP, PvCorrection, fit as fit_pv
from hems.diagnostics.detectors import (
    RULES as DIAG_RULES,
    detect as detect_faults,
    readiness as detector_readiness,
)
from hems.diagnostics.evaluate import evaluate as evaluate_kpi4
from hems.diagnostics.signals import build as build_signals
from hems.control.apply import ApplyDecision, CommandApplier
from hems.control.flexible import SOURCE_TEXT, FlexibleLoad, actions_now
from hems.control.loop import ControlDecision, decide
from hems.control.planner import LivePlan, plan_live
from hems.control.safety import SafetyEnvelope
from hems.control.shedding import Appliance, plan as plan_shedding, saved_w
from hems.control.voltage import PROTECT_REGISTERS, VoltageGuard
from hems.devices.growatt_spf import Holding
from hems.devices.spf_modbus import CLOCK_WORDS, clock_sync_registers, inverter_clock
from hems.integrations.homeassistant import HomeAssistant, HomeAssistantError
from hems.tariffs import cheap_hours, make_tariff
from hems.twin.solar import pv_dc_from_ghi
from hems.weather import forecast as weather_forecast
from hems.analysis.outages import (
    assumed_end,
    classify_ongoing,
    detect,
    recommend_reserve_pct,
    summarise,
)
from hems.api.poller import Poller
from pydantic import BaseModel

from hems.api.settings import UserSettings
from hems.api.storage import Storage
from hems.config import Config, load_config
from hems.outages.registry import Provider, load_registry
from hems.outages.sources import yasno
from hems.outages.schedule import DaySchedule, ScheduleStore, next_window, required_soc_pct

PORT_PATH = os.environ.get("HEMS_PORT", "/dev/growatt")
DIST = Path(__file__).resolve().parents[4] / "frontend" / "dist"
log = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.storage = Storage()
    app.state.settings = UserSettings.load()
    app.state.poller = Poller(
        PORT_PATH, app.state.storage, interval_s=app.state.settings.poll_interval_s
    )
    app.state.last_decision = None
    app.state.applier = CommandApplier(SafetyEnvelope.from_config(load_config()))
    app.state.guard = VoltageGuard(app.state.settings.voltage_limits)
    _resume_guard()
    # Захист по напрузі має власний лімітер записів: він перемикає лише джерело
    # живлення, і йому не можна впертися в межу, витрачену оптимізацією тарифу.
    app.state.guard_applier = CommandApplier(
        SafetyEnvelope.from_config(load_config()), max_writes_per_hour=GUARD_WRITES_PER_HOUR
    )
    app.state.replan = asyncio.Event()
    tasks = [
        asyncio.create_task(app.state.poller.run()),
        asyncio.create_task(_control_loop()),
        asyncio.create_task(_voltage_loop()),
        asyncio.create_task(_clock_loop()),
    ]
    yield
    for task in tasks:
        task.cancel()
    for task in tasks:
        with contextlib.suppress(asyncio.CancelledError):
            await task
    app.state.storage.close()


def _resume_guard() -> None:
    """Підняти стан захисту з журналу: інвертор пережив перезапуск, захист теж мусить."""
    for event in app.state.storage.recent_voltage_events(20):
        if event["kind"] in ("release", "forced_release"):
            return  # останнім був вихід із захисту — отже стан нормальний
        if event["kind"] == "trip":
            restore = {int(k): v for k, v in (event.get("restore") or {}).items()}
            since = None
            with contextlib.suppress(ValueError):
                since = datetime.fromisoformat(event["at"])
            app.state.guard.resume(since, restore)
            log.warning("захист по напрузі відновлено з журналу: %s, повернути %s",
                        event["at"], restore or "— немає даних")
            return


app = FastAPI(title="HEMS", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"]
)


# Профіль споживання змінюється повільно — перебудовуємо раз на пів години.
_PROFILE: tuple[float, LoadProfile | None] = (0.0, None)
_PROFILE_TTL_S = 1800


def _profile() -> LoadProfile | None:
    global _PROFILE
    age, cached = _PROFILE
    if cached is not None and time.monotonic() - age < _PROFILE_TTL_S:
        return cached
    profile = build_profile(app.state.storage.load_rows(days=30))
    _PROFILE = (time.monotonic(), profile)
    return profile


def _recent_load_w(sample: dict, rows: list[dict]) -> float:
    """Середнє навантаження за останні зчитування — миттєве стрибає від холодильника."""
    recent = rows[-30:] or rows
    loads = [r["load_w"] for r in recent if r.get("load_w")]
    return sum(loads) / len(loads) if loads else (sample.get("load_w") or 0)


def _autonomy(sample: dict | None, rows: list[dict]) -> dict | None:
    """Скільки протримає АКБ при нинішньому споживанні й до котрої години.

    Рахуємо не з датчика батареї, а з навантаження плюс виміряні накладні витрати
    інвертора: датчик не бачить частини живлення, яку інвертор бере з АКБ, і
    занижує витрату приблизно на сотню ватів.
    """
    if not sample or sample.get("soc") is None:
        return None
    usable, cutoff = _battery_limits()
    inv = load_config().inverter
    profile = _profile()
    now = datetime.now()

    if profile is not None:
        hours = runtime_with_profile(
            sample["soc"], cutoff, usable, now,
            lambda m: profile.expected_w(m, m), inv.inverting_fixed_w, inv.inverter_efficiency,
        )
        draw_w = battery_draw_w(profile.expected_w(now, now + timedelta(hours=hours or 1)),
                                inv.inverting_fixed_w, inv.inverter_efficiency)
        basis = f"профіль споживання за {profile.days:.1f} доби"
    else:
        draw_w = battery_draw_w(_recent_load_w(sample, rows), inv.inverting_fixed_w, inv.inverter_efficiency)
        hours = runtime_hours(sample["soc"], cutoff, draw_w, usable)
        basis = "середнє за останні зчитування"
    discharging = (sample.get("battery_w") or 0) > 50

    return {
        "hours": None if hours is None else round(hours, 2),
        "until": None if hours is None else (datetime.now() + timedelta(hours=hours)).isoformat(timespec="minutes"),
        "draw_w": round(draw_w),
        "source": ("розряд триває" if discharging else "прогноз на випадок відключення")
                  + f"; {basis} + {round(inv.inverting_fixed_w)} Вт інвертора"
                  + f" і {(1 / inv.inverter_efficiency - 1) * 100:.1f} % на перетворення",
        "hypothetical": not discharging,
        "available_kwh": round(max(0.0, (sample["soc"] - cutoff) / 100 * usable), 2),
        "cutoff_pct": cutoff,
    }


@app.get("/api/state")
async def state():
    p, s = app.state.poller, app.state.storage
    lo, hi, n = s.span()
    return {
        "sample": p.last,
        "error": p.error,
        "port": PORT_PATH,
        "history": {"from": lo, "to": hi, "samples": n},
        "autonomy": _autonomy(p.last, s.history(hours=1, limit=400)),
    }


@app.get("/api/history")
async def history(hours: float = 24):
    return app.state.storage.history(hours)


@app.get("/api/equipment")
async def equipment():
    """Паспортні дані обладнання з site.yaml — незмінна частина конфігурації."""
    c = load_config()
    return {
        "site": c.site.model_dump(),
        "battery": c.battery.model_dump(),
        "inverter": c.inverter.model_dump(),
        "pv": c.pv.model_dump(),
    }


@app.get("/api/settings")
async def get_settings():
    data = app.state.settings.model_dump()
    # Токен назовні не віддаємо: інтерфейсу досить знати, що він заданий.
    data["ha_token"] = "********" if data.get("ha_token") else ""
    return data


@app.put("/api/settings")
async def put_settings(new: UserSettings):
    if new.ha_token == "********":
        new.ha_token = app.state.settings.ha_token  # маска замість токена — лишаємо старий
    new.save()
    app.state.settings = new
    app.state.poller.interval_s = new.poll_interval_s
    # Пороги живуть в автоматі — без цього зміна в інтерфейсі нічого не робила б.
    app.state.guard.limits = new.voltage_limits
    return new.model_dump()


def _battery_limits() -> tuple[float, float]:
    """Корисна ємність до відсічки, кВт·год, і сама відсічка, %.

    Відсічку беремо з інвертора, якщо він її віддав: власник міняє її з панелі,
    і зашите в конфіг значення застаріває мовчки.
    """
    cfg = load_config()
    b, i = cfg.battery, cfg.inverter
    usable = b.capacity_kwh * b.discharge_efficiency * i.inverter_efficiency
    live = getattr(app.state, "poller", None)
    cutoff = getattr(live, "cutoff_pct", None)
    return usable, cutoff if cutoff is not None else b.soc_cutoff_pct


# Розклад у постачальника оновлюється раз на кілька годин — тримаємо коротко
# в памʼяті, щоб кожен перегляд дашборду не бив по їхньому API.
_SCHEDULE_CACHE: dict[tuple[int, int], tuple[float, dict]] = {}
_CACHE_TTL_S = 600


def _planned(provider: Provider) -> dict:
    key = (provider.region_id or 0, provider.dso_id or 0)
    hit = _SCHEDULE_CACHE.get(key)
    now = time.monotonic()
    if hit and now - hit[0] < _CACHE_TTL_S:
        return hit[1]
    raw = yasno.planned(provider.region_id, provider.dso_id)
    _SCHEDULE_CACHE[key] = (now, raw)
    return raw


# Поправка моделі СЕС рахується по місяцю телеметрії, тож частіше за раз на
# годину її перебудовувати немає сенсу: за годину нових проб — чотири.
PV_FIT_EVERY_S = 3600
PV_FIT_DAYS = 45

# Діагностика шукає тренди на добах, тож перебудовувати ознаки частіше за раз
# на півгодини немає сенсу: за цей час з'явиться тридцять нових проб із тисяч.
DIAG_EVERY_S = 1800
DIAG_DAYS = 45
DIAG_BASELINE_H = 120.0
# Проріджування телеметрії для діагностики: опитування йде раз на 10 с, а
# ознаки такої щільності не вимагають — зате вимагають пам'яті й часу.
DIAG_STEP_S = 120


def _record_weather(now: datetime) -> None:
    """Запам'ятовує погоду, за якою система зараз планує.

    Без цього запису порівнювати прогноз генерації з фактом буде нічим:
    заднім числом опромінення на конкретну чверть години вже не дістати, а
    саме воно відділяє похибку погоди від властивостей даху.
    """
    cfg = _planner_cfg()
    step = cfg.control.step_minutes
    moment = pd.Timestamp(now).floor(f"{step}min")
    w = weather_forecast(pd.DatetimeIndex([moment]), cfg.site)
    app.state.storage.add_weather(
        moment.isoformat(timespec="seconds"),
        float(w.ghi_w_m2.iloc[0]) if len(w.ghi_w_m2) else None,
        float(w.temp_air_c.iloc[0]) if len(w.temp_air_c) else None,
        w.source,
    )


async def _pv_correction(force: bool = False) -> PvCorrection:
    """Поправка «модель → цей дах». Кешується: перебудова читає місяць даних."""
    at = getattr(app.state, "pv_fit_at", 0.0)
    cached = getattr(app.state, "pv_fit", None)
    if cached is not None and not force and time.monotonic() - at < PV_FIT_EVERY_S:
        return cached
    cfg = _planner_cfg()
    store = app.state.storage
    correction = await asyncio.to_thread(
        fit_pv,
        store.pv_rows(PV_FIT_DAYS),
        store.weather_rows(PV_FIT_DAYS),
        cfg.site,
        cfg.pv,
        cfg.inverter.mppt_efficiency,
    )
    app.state.pv_fit, app.state.pv_fit_at = correction, time.monotonic()
    return correction


CONTROL_EVERY_S = 600  # рішення раз на 10 хв: частіше немає сенсу, тариф годинний
PLAN_EVERY_S = 1800   # повний план MILP — раз на 30 хв або на зміну стану мережі
# Захист по напрузі живе окремо від контуру керування і набагато швидше:
# просідання на пілоті тривали хвилини, а не десятки хвилин, і контур із
# періодом 10 хв їх просто проспав би.
GUARD_EVERY_S = 5
# Утримання стану — страхувальна сітка, а не керування. Якщо інвертор чомусь
# не приймає значення, повторювати частіше не допоможе, а кожен запис коштує
# циклу перезапису памʼяті пристрою.
GUARD_HOLD_EVERY_S = 60
# Гістерезис і витримка на повернення обмежують захист приблизно десятком
# перемикань на годину, але межа мусить бути вищою за цю оцінку, інакше
# страхувальна сітка почне рубати сам захист.
GUARD_WRITES_PER_HOUR = 30

# Годинник інвертора. 06.11.2026 він біг на 3652 с уперед: година від
# переведення часу (25.10 країна перейшла на зимовий, а інвертор про часові
# зони не знає й лишився на літньому) плюс 52 с власного ходу RTC. Обидві
# причини лікуються однаково.
#
# Це не косметика. За цим годинником працюють програми 3–6 — вікна живлення
# дому від мережі й заряду від мережі, — тож годинник, що біжить на годину,
# зсуває ці вікна на годину. За ним же проставлені позначки часу в журналі
# аварій самого інвертора: поки він бреше, аварію не звести з телеметрією.
#
# Допуск такий великий не від скромності: інвертор оновлює свій образ
# регістрів грубо, і послідовні читання годинника гуляють на ±3 с без жодного
# тренду. Усе, що менше десятка секунд, тут просто не вимірюється.
CLOCK_TOLERANCE_S = 120.0
# Перевіряти частіше немає сенсу: хід RTC — хвилини на тиждень, а кожен запис
# коштує пристрою циклу перезапису памʼяті.
CLOCK_CHECK_EVERY_S = 3600.0
# Інвертор оновлює свій образ регістрів не одразу — перечитувати відразу після
# запису марно, віддасть старе значення.
CLOCK_VERIFY_DELAY_S = 5.0


def _clock_view(regs: dict[int, int], at: datetime | None) -> dict:
    """Що показує годинник інвертора і наскільки він розійшовся з системним.

    `at` — момент, коли регістри прочитано, а не «зараз»: образ регістрів
    оновлюється раз на хвилину, і порівняння застарілого значення з поточним
    часом саме по собі дало б хвилину розбіжності, якої немає.
    """
    inv = inverter_clock(regs)
    drift = None if inv is None or at is None else (inv - at).total_seconds()
    return {
        "inverter": None if inv is None else inv.isoformat(timespec="seconds"),
        "read_at": None if at is None else at.isoformat(timespec="seconds"),
        "drift_s": None if drift is None else round(drift, 1),
        "tolerance_s": CLOCK_TOLERANCE_S,
    }


async def _sync_clock(force: bool = False) -> dict:
    """Виставити годинник інвертора за системним часом.

    Запис іде повз `CommandApplier`: той рахує записи керування й живе під
    режимом `control_mode`, а годинник — не керування, а обслуговування, і
    власник має право виставити його, не віддаючи системі керування тарифом.
    Запобіжник тут інший і простіший: не писати, поки розбіжність менша за
    `CLOCK_TOLERANCE_S`.
    """
    poller = app.state.poller
    regs = await poller.read_now(int(Holding.SYS_YEAR), CLOCK_WORDS)
    before = _clock_view(regs, datetime.now())
    drift = before["drift_s"]
    if drift is None:
        return {"write": False, "reason": "годинник інвертора не прочитався",
                "before": before, "after": before}
    if abs(drift) < CLOCK_TOLERANCE_S and not force:
        return {"write": False, "before": before, "after": before,
                "reason": f"розбіжність {drift:+.0f} с у межах {CLOCK_TOLERANCE_S:.0f} с — не чіпаємо"}

    values = clock_sync_registers(datetime.now(), regs.get(int(Holding.SYS_YEAR)))
    errors = await poller.write(values)
    if errors:
        log.warning("годинник інвертора не записався: %s", "; ".join(errors))
        return {"write": False, "reason": "запис не вдався: " + "; ".join(errors),
                "before": before, "after": before, "errors": errors}

    await asyncio.sleep(CLOCK_VERIFY_DELAY_S)
    check = await poller.read_now(int(Holding.SYS_YEAR), CLOCK_WORDS)
    after = _clock_view(check, datetime.now()) if check else before
    if check:
        poller.holding.update(check)
        poller.holding_at = datetime.now()
    log.warning("годинник інвертора виставлено: було %+.0f с, стало %s",
                drift, after["drift_s"])
    result = {
        "write": True, "reason": f"розбіжність {drift:+.0f} с — виставляємо",
        "registers": {str(k): v for k, v in values.items()},
        "before": before, "after": after,
    }
    app.state.last_clock_sync = result
    return result


async def _clock_loop() -> None:
    """Сам виставляє годинник, якщо власник це дозволив.

    За замовчуванням вимкнено: дозвіл на запис у чуже обладнання дає власник, а
    не налаштування за замовчуванням. Поки вимкнено, розбіжність усе одно видна
    в інтерфейсі — там же й кнопка.
    """
    while True:
        await asyncio.sleep(CLOCK_CHECK_EVERY_S)
        try:
            if app.state.settings.clock_autosync:
                await _sync_clock()
        except Exception as e:  # обслуговування не має права вбити застосунок
            log.warning("годинник інвертора: %s: %s", type(e).__name__, e)



def _planner_cfg() -> Config:
    """Конфіг планувальника з поправкою на те, що власник обрав у додатку.

    site.yaml описує обладнання й лишається під git, а тариф, резерв і режим —
    рішення власника: платить він і за рахунок, і за розряджену батарею в
    момент відключення, тож вибирати має він, а не файл у репозиторії.
    """
    s = app.state.settings
    cfg = load_config()
    cfg.tariff.kind = s.tariff_kind
    cfg.tariff.base_price_uah = s.base_price_uah
    # «Тільки резерв» означає «тримати АКБ зарядженою»: для оптимізатора це
    # резерв на всю ємність, тож розряджати заради тарифу йому стає невигідно,
    # а на час відключення обмеження резерву не діє — там розряд дозволений.
    cfg.control.reserve_soc_pct = 100.0 if s.mode == "reserve_only" else s.reserve_soc_pct
    # Панелі — теж вибір власника: їх може не бути сьогодні й бути завтра.
    cfg.pv.installed = s.pv_installed
    cfg.pv.peak_power_kw = s.pv_peak_kw
    cfg.pv.tilt_deg = s.pv_tilt_deg
    cfg.pv.azimuth_deg = s.pv_azimuth_deg
    cfg.pv.system_losses = s.pv_system_losses
    cfg.pv.mppt_max_kw = s.pv_mppt_max_kw
    return cfg


def _cheap_hours() -> set[int]:
    """Години дешевої зони за обраним тарифом."""
    cfg = _planner_cfg()
    index = pd.date_range(datetime.now().replace(hour=0, minute=0, second=0, microsecond=0),
                          periods=24, freq="h")
    return cheap_hours(make_tariff(cfg.tariff, index))


async def _decide_now() -> ControlDecision:
    """Збирає стан і питає контур, чи дозволяти зараз заряд від мережі."""
    now = datetime.now()
    sample = app.state.poller.last or {}
    usable, cutoff = _battery_limits()
    inv = load_config().inverter

    days, _ = await _days_for(app.state.settings, now)
    nxt = next_window(days, now)
    window = (nxt[1], nxt[2]) if nxt else None
    grid_v = sample.get("grid_v")

    return decide(
        now=now,
        soc_pct=sample.get("soc"),
        outage_now=grid_v is not None and grid_v < 150,
        next_window=window,
        cheap_hours=_cheap_hours(),
        profile=_profile(),
        fallback_load_w=_recent_load_w(sample, app.state.storage.history(hours=2, limit=400)),
        fixed_w=inv.inverting_fixed_w,
        efficiency=inv.inverter_efficiency,
        usable_kwh=usable,
        cutoff_pct=cutoff,
    )


async def _plan_now() -> LivePlan | None:
    """Повний план MILP на горизонт за реальним станом пілоту."""
    now = datetime.now()
    sample = app.state.poller.last or {}
    _, cutoff = _battery_limits()
    cfg = _planner_cfg()

    days, _ = await _days_for(app.state.settings, now)
    grid_v = sample.get("grid_v")
    previous = getattr(app.state, "last_plan", None)

    return await asyncio.to_thread(
        plan_live,
        now,
        sample.get("soc"),
        not (grid_v is not None and grid_v < 150),
        days,
        _profile(),
        cfg,
        fallback_load_w=_recent_load_w(sample, app.state.storage.history(hours=2, limit=400)),
        cutoff_pct=cutoff,
        prev_mode=previous.command.output_priority if previous else None,
        warm=previous.raw if previous else None,
        flex=app.state.settings.flexible,
        flex_delivered_kwh=_flex_delivered(now),
        pv_correction=await _pv_correction(),
    )


# Скільки кожен гнучкий прилад уже отримав за поточну добу. Лічильник живе в
# памʼяті процесу: він потрібен лише в межах доби, а переживати перезапуск йому
# нема сенсу — після перезапуску краще перезарядити, ніж недозарядити авто.
_FLEX_DELIVERED: dict[str, float] = {}
_FLEX_DAY: Date | None = None


def _flex_delivered(now: datetime) -> dict[str, float]:
    global _FLEX_DAY
    if _FLEX_DAY != now.date():
        _FLEX_DELIVERED.clear()
        _FLEX_DAY = now.date()
    return dict(_FLEX_DELIVERED)


# Коли прилад бачили ввімкненим останнього разу — щоб накопичувати енергію за
# фактично пройденим часом, а не за кроком плану: контур перепланує раз на
# півгодини, крок плану чверть години, і рахунок за кроками брехав би вдвічі.
_FLEX_SEEN_AT: dict[str, datetime] = {}


def _flex_accrue(now: datetime, entity_id: str, power_kw: float, is_on: bool) -> None:
    was = _FLEX_SEEN_AT.pop(entity_id, None)
    if was is not None:
        hours = max(0.0, (now - was).total_seconds() / 3600)
        # Довга пауза означає, що процес стояв або контур спав: домальовувати
        # їй енергію не можна, бо прилад за цей час могли вимкнути вручну.
        if hours <= 1.0:
            _FLEX_DELIVERED[entity_id] = _FLEX_DELIVERED.get(entity_id, 0.0) + power_kw * hours
    if is_on:
        _FLEX_SEEN_AT[entity_id] = now


async def _apply_flex(plan: LivePlan) -> dict:
    """Вмикає й вимикає гнучкі прилади за планом — якщо власник це дозволив.

    Прилади живуть у Home Assistant, тож і керуємо ними лише через нього:
    власних драйверів у системі немає й не буде.
    """
    st = app.state.settings
    want = plan.flex_now
    client = _ha() if st.flex_mode == "active" else None

    on_now: set[str] | None = None
    if client is not None:
        try:
            on_now = {e.entity_id for e in await asyncio.to_thread(client.entities) if e.is_on}
        except HomeAssistantError as e:
            log.warning("стан приладів недоступний: %s", e)
            client = None

    acts = actions_now([f for f in st.flexible if f.enabled], want, on_now)
    done, errors = [], []
    for a in acts:
        if client is None:
            continue
        try:
            await asyncio.to_thread(client.turn, a.entity_id, a.turn_on)
            done.append(a.entity_id)
        except HomeAssistantError as e:
            errors.append(f"{a.name}: {e}")

    # Облік ведемо за станом приладу, а не за планом: якщо Home Assistant
    # показує реальний стан — беремо його, бо власник міг увімкнути прилад і
    # сам. Потужність беремо паспортну: HA віддає ватметр далеко не для всього.
    now = datetime.now()
    _flex_delivered(now)  # зміна доби скидає лічильник
    for f in st.flexible:
        switched = next((a for a in acts if a.entity_id == f.entity_id), None)
        if on_now is not None:
            is_on = switched.turn_on if switched and f.entity_id in done else f.entity_id in on_now
        else:
            is_on = bool(want.get(f.entity_id)) and st.flex_mode == "active"
        _flex_accrue(now, f.entity_id, f.power_kw, is_on)

    return {
        "mode": st.flex_mode,
        "applied": bool(done),
        "switched": done,
        "errors": errors,
        "actions": [a.__dict__ for a in acts],
    }


async def _apply_plan(plan: LivePlan) -> ApplyDecision:
    """Записує команду плану в інвертор, якщо власник дозволив активний режим."""
    applier: CommandApplier = app.state.applier
    # Те, що справді стоїть в інверторі, головніше за наші припущення:
    # власник міняє налаштування з панелі пристрою.
    applier.observe(app.state.poller.holding)

    now = datetime.now()
    # Поки захист по напрузі тримає дім на батареї, план не має права його
    # звідти забрати: оптимізація рахує гроші, захист — цілість техніки.
    guard = app.state.guard
    armed = app.state.settings.voltage_guard == "active"
    decision = applier.decide(
        now, plan.command, app.state.settings.control_mode,
        override=guard.override if armed else None,
    )
    if not decision.write:
        return decision

    errors = await app.state.poller.write(decision.registers)
    if errors:
        return ApplyDecision(at=decision.at, write=False,
                             reason="запис не вдався: " + "; ".join(errors),
                             registers=decision.registers, issues=decision.issues)
    applier.confirm(now, decision.registers)
    log.info("записано в інвертор: %s (%s)", decision.registers, plan.reason)
    return decision


async def _control_loop() -> None:
    """Тіньовий режим: рахує рішення й пише в журнал, інвертора не чіпає.

    Запис у регістри зʼявиться лише після того, як власник подивиться журнал
    і погодиться з рішеннями — саме для цього тіньовий режим і потрібен.
    """
    previous: str | None = None
    planned_at = 0.0
    grid_was: bool | None = None
    # Перше рішення без жодного зчитування — беззмістовне: контур не знає заряду.
    while app.state.poller.last is None:
        await asyncio.sleep(5)
    while True:
        try:
            if app.state.settings.control_mode != "off":
                # Погоду пишемо завжди, коли контур живий: ряд потрібен
                # неперервний, інакше підгонці нічого буде зіставляти.
                with contextlib.suppress(Exception):
                    await asyncio.to_thread(_record_weather, datetime.now())
                d = await _decide_now()
                # Пишемо зміну рішення й у будь-якому разі раз на годину.
                if d.reason != previous or d.at.endswith(":00"):
                    app.state.storage.add_decision(d.as_dict(), applied=False)
                    previous = d.reason
                app.state.last_decision = d

                # Перепланування за розкладом або за подією — мережа зникла чи повернулась.
                grid_now = not d.outage_now
                due = time.monotonic() - planned_at >= PLAN_EVERY_S
                if due or grid_was is None or grid_now != grid_was:
                    plan = await _plan_now()
                    if plan is not None:
                        applied = await _apply_plan(plan)
                        flex = await _apply_flex(plan) if app.state.settings.flex_mode != "off" else None
                        app.state.storage.add_plan(
                            {**plan.as_dict(), "apply": applied.as_dict(), "flex_apply": flex},
                            applied=applied.write)
                        app.state.last_plan = plan
                        app.state.last_apply = applied
                        app.state.last_flex = flex
                        planned_at = time.monotonic()
                    grid_was = grid_now
        except Exception as e:  # контур не має права впасти разом зі збором телеметрії
            log.warning("контур керування: %s: %s", type(e).__name__, e)
        # Прокидаємося або за розкладом, або коли захист по напрузі змінив стан:
        # після повернення мережі план має перебудуватися одразу, а не чекати
        # до наступного кола, усі десять хвилин живлячи дім з АКБ без потреби.
        with contextlib.suppress(asyncio.TimeoutError):
            await asyncio.wait_for(app.state.replan.wait(), timeout=CONTROL_EVERY_S)
        if app.state.replan.is_set():
            app.state.replan.clear()
            planned_at = 0.0


async def _voltage_loop() -> None:
    """Захист дому від поганої напруги — окремо й швидко.

    Контур керування прокидається раз на десять хвилин, а просідання на пілоті
    тривали хвилини: 03.11.2026 напруга вісім хвилин трималася нижче 180 В і
    на одну пробу впала до 122 В. Тому захист дивиться на кожне зчитування.
    """
    while True:
        try:
            mode = app.state.settings.voltage_guard
            sample = app.state.poller.last
            if mode != "off" and sample is not None:
                guard: VoltageGuard = app.state.guard
                event = guard.decide(
                    datetime.now(),
                    sample.get("grid_v"),
                    sample.get("soc"),
                    sample.get("warnings"),
                    app.state.poller.holding,
                )
                guard.observe_normal(app.state.poller.holding)
                if event is not None:
                    await _apply_guard(event, mode)
                elif guard.active and mode == "active":
                    # Захист не лише ловить перехід, а й утримує стан. Інакше
                    # він безсилий у трьох випадках: власник увімкнув запис уже
                    # під час просідання (перехід стався раніше, і другого не
                    # буде), власник вернув UTI з панелі інвертора, або запис
                    # не вдався з першого разу.
                    await _hold_guard()
        except Exception as e:  # захист не має права впасти разом із рештою
            log.warning("захист по напрузі: %s: %s", type(e).__name__, e)
        await asyncio.sleep(GUARD_EVERY_S)


async def _apply_guard(event, mode: str) -> None:
    """Записати рішення захисту в інвертор і в журнал."""
    applier: CommandApplier = app.state.guard_applier
    applier.observe(app.state.poller.holding)
    now = datetime.now()
    written: dict[int, int] = {}
    note = ""

    if event.registers:
        decision = applier.decide_registers(
            now, {Holding(r): v for r, v in event.registers.items()}, mode,
            ok=f"захист по напрузі: {event.reason}",
        )
        if not decision.write:
            note = f"; запис не потрібен: {decision.reason}"
        else:
            errors = await app.state.poller.write(decision.registers)
            if errors:
                note = "; запис не вдався: " + "; ".join(errors)
                log.warning("захист по напрузі не записався: %s", "; ".join(errors))
            else:
                applier.confirm(now, decision.registers)
                written = decision.registers
                log.warning("ЗАХИСТ ПО НАПРУЗІ (%s): %s -> %s",
                            event.kind, event.reason, decision.registers)
    if not written:
        log.info("захист по напрузі (%s, %s): %s%s", event.kind, mode, event.reason, note)

    # У журнал пишемо те, що справді пішло в інвертор, а не те, чого хотів
    # захист: інакше доказова база KPI показувала б втручання, яких не було.
    record = {**event.as_dict(), "registers": {str(k): v for k, v in written.items()}}
    if event.kind == "trip" and not written and event.restore:
        # Записувати не довелося (в інверторі вже стоїть захисний режим), але
        # restore все одно мусить лягти в журнал — саме з нього захист
        # відновлюється після перезапуску.
        record["restore"] = {str(k): v for k, v in event.restore.items()}
    if note:
        record["reason"] += note
    app.state.storage.add_voltage_event(record, applied=bool(written))
    app.state.last_voltage_event = event
    # Стан джерела змінився — плану треба перерахуватися, не чекаючи таймера.
    app.state.replan.set()


async def _hold_guard() -> None:
    """Довести інвертор до стану, якого вимагає чинний захист.

    Записує лише різницю, тож у нормі не робить нічого: виклик кожні кілька
    секунд не коштує інвертору жодного циклу перезапису памʼяті.
    """
    last = getattr(app.state, "guard_held_at", 0.0)
    if time.monotonic() - last < GUARD_HOLD_EVERY_S:
        return

    applier: CommandApplier = app.state.guard_applier
    applier.observe(app.state.poller.holding)
    now = datetime.now()
    decision = applier.decide_registers(
        now, dict(PROTECT_REGISTERS), "active",
        ok="захист триває, а в інверторі стоїть інше — доводимо",
    )
    if not decision.write:
        return
    app.state.guard_held_at = time.monotonic()

    errors = await app.state.poller.write(decision.registers)
    if errors:
        log.warning("захист по напрузі не записався: %s", "; ".join(errors))
        return
    applier.confirm(now, decision.registers)
    log.warning("ЗАХИСТ ПО НАПРУЗІ (hold): %s", decision.registers)

    sample = app.state.poller.last or {}
    app.state.storage.add_voltage_event({
        "at": now.isoformat(timespec="seconds"), "kind": "hold",
        "reason": decision.reason, "grid_v": sample.get("grid_v") or 0.0,
        "soc_pct": sample.get("soc"),
        "registers": {str(k): v for k, v in decision.registers.items()},
    }, applied=True)
    app.state.replan.set()


@app.get("/api/voltage")
async def voltage():
    """Стан захисту по напрузі, журнал спрацювань і якість мережі."""
    guard: VoltageGuard = app.state.guard
    mode = app.state.settings.voltage_guard
    sample = app.state.poller.last or {}
    return {
        "mode": mode,
        "writes_registers": mode == "active",
        "grid_v": sample.get("grid_v"),
        "warnings": sample.get("warnings") or [],
        "guard": guard.status(datetime.now()),
        "quality": app.state.storage.voltage_quality(days=30),
        "quality_today": app.state.storage.voltage_quality(days=1),
        "recent": app.state.storage.recent_voltage_events(40),
    }


@app.get("/api/clock")
async def clock(fresh: bool = False):
    """Годинник інвертора й розбіжність із системним часом."""
    poller = app.state.poller
    if fresh:
        try:
            regs = await poller.read_now(int(Holding.SYS_YEAR), CLOCK_WORDS)
        except OSError as e:
            raise HTTPException(503, f"інвертор не відповів: {e}") from e
        view = _clock_view(regs, datetime.now())
    else:
        view = _clock_view(poller.holding, poller.holding_at)
    return {**view, "autosync": app.state.settings.clock_autosync,
            "last_sync": getattr(app.state, "last_clock_sync", None)}


@app.post("/api/clock/sync")
async def clock_sync(force: bool = False):
    """Виставити годинник інвертора за системним часом — дія власника."""
    try:
        return await _sync_clock(force=force)
    except OSError as e:
        raise HTTPException(503, f"інвертор не відповів: {e}") from e


def _plan_limits() -> dict:
    """Межі, яких план не має права переступити.

    Віддає бекенд, щоб інтерфейс не тримав другої копії тих самих чисел:
    розійшовшись, вони показували б власнику межу, якої насправді немає.

    Конфігурація саме та, з якою рахує планувальник (`_planner_cfg`), а не та,
    що лежить у файлі: резерв і тариф належать власнику й живуть у
    налаштуваннях, тож `load_config()` тут показував би чуже число.
    """
    c = _planner_cfg()
    return {
        # «Тільки резерв» перетворюється на резерв у всю ємність. Назва режиму
        # йде поряд із числом, бо без неї «резерв 100 %» на графіку виглядає
        # помилкою, а це рівно те, що обрав власник.
        "optimizer_mode": app.state.settings.mode,
        "reserve_soc_pct": c.control.reserve_soc_pct,
        "cutoff_soc_pct": c.battery.soc_cutoff_pct,
        "max_cycles_per_day": c.control.max_cycles_per_day,
        "capacity_kwh": c.battery.capacity_kwh,
        "max_writes_per_hour": app.state.applier.max_writes_per_hour,
    }


@app.get("/api/plan")
async def plan():
    """Поточний план MILP на горизонт і журнал тіньових планів."""
    current = getattr(app.state, "last_plan", None)
    applied = getattr(app.state, "last_apply", None)
    return {
        "mode": app.state.settings.control_mode,
        "writes_registers": app.state.settings.control_mode == "active",
        "current": current.as_dict() if current else None,
        "apply": applied.as_dict() if applied else None,
        "last_write": app.state.poller.last_write,
        "writes_total": app.state.poller.writes,
        "recent": app.state.storage.recent_plans(40),
        # Межі, яких план не має права переступити. Віддає бекенд, щоб
        # інтерфейс не тримав другої копії тих самих чисел: розійшовшись,
        # вони показували б власнику межу, якої насправді немає.
        "limits": _plan_limits(),
    }


@app.get("/api/solar")
async def solar(days: int = 2):
    """Прогноз генерації СЕС на найближчі доби.

    Працює й без панелей: тоді показує, скільки давала б станція заявленої
    потужності. Інакше власнику нічим вирішити, чи варто їх ставити.
    """
    cfg = _planner_cfg()
    st = app.state.settings
    step = cfg.control.step_minutes
    start = pd.Timestamp(datetime.now()).floor(f"{step}min")
    index = pd.date_range(start, periods=int(days * 24 * 60 / step), freq=f"{step}min")

    weather = await asyncio.to_thread(weather_forecast, index, cfg.site)
    # Якщо панелей немає, показуємо потенціал заявленої конфігурації: прапорець
    # `installed` вимикає генерацію в плані, але не в довідковій оцінці.
    shown = cfg.pv.model_copy(update={"installed": True})
    modelled = await asyncio.to_thread(
        pv_dc_from_ghi, index, weather.ghi_w_m2.to_numpy(), weather.temp_air_c.to_numpy(),
        cfg.site, shown, cfg.inverter.mppt_efficiency,
    )
    # Поправка під конкретний дах: тінь, бруд, поворотна система. Поки її нема
    # чим виміряти, крива лишається суто модельною — і це видно в полі `fit`.
    correction = await _pv_correction()
    pv = pd.Series(correction.apply(index, modelled.to_numpy(), cfg.site), index=index)
    dt = cfg.control.dt_h
    profile = _profile()
    load_kw = (np.array([profile.expected_w(t.to_pydatetime(),
                                            t.to_pydatetime() + timedelta(minutes=step)) / 1000
                         for t in index])
               if profile is not None else np.full(len(index), cfg.household.critical_load_kw))
    surplus = np.maximum(0.0, cfg.inverter.inverter_efficiency * pv.to_numpy() - load_kw)

    by_day: list[dict] = []
    for day, group in pd.Series(pv.to_numpy(), index=index).groupby(index.normalize()):
        mask = index.normalize() == day
        by_day.append({
            "day": day.date().isoformat(),
            "kwh": round(float(group.sum() * dt), 2),
            "peak_kw": round(float(group.max()), 2),
            "surplus_kwh": round(float(surplus[mask].sum() * dt), 2),
            "partial": bool(mask.sum() < 24 * 60 / step),
        })

    return {
        "installed": st.pv_installed,
        "peak_kw": st.pv_peak_kw,
        "tilt_deg": st.pv_tilt_deg,
        "azimuth_deg": st.pv_azimuth_deg,
        "source": weather.source,
        "measured": weather.measured,
        "fetched_at": weather.fetched_at.isoformat(timespec="minutes") if weather.fetched_at else None,
        "corrected": correction.ready,
        "fit": correction.as_dict(),
        "by_day": by_day,
        "series": [
            {"t": t.isoformat(timespec="minutes"), "pv_kw": round(float(v), 3),
             "modelled_kw": round(float(m), 3),
             "surplus_kw": round(float(sv), 3), "ghi": round(float(g))}
            for t, v, m, sv, g in zip(index, pv.to_numpy(), modelled.to_numpy(), surplus,
                                      weather.ghi_w_m2.to_numpy())
        ],
    }


@app.get("/api/solar/fit")
async def solar_fit(refresh: bool = False, days: int = PV_FIT_DAYS):
    """Що виміряно на цьому даху: розбіжність моделі з фактом і карта затінення.

    Прогноз погоди однаковий на весь район, а дах у кожного свій. Тут видно,
    наскільки модель розійшлася з фактичною генерацією і де саме на небі
    генерації стабільно бракує — тобто де тінь.
    """
    correction = await _pv_correction(force=refresh)
    store = app.state.storage
    pv_span = store.pv_rows(days)
    return {
        **correction.as_dict(),
        "window_days": days,
        "telemetry_rows": len(pv_span),
        "weather_rows": len(store.weather_rows(days)),
        "installed": app.state.settings.pv_installed,
        "cell_deg": {"azimuth": AZ_STEP, "elevation": EL_STEP},
    }


async def _diagnostics(force: bool = False) -> dict:
    """Тривоги діагностики й готовність детекторів. Кешується."""
    at = getattr(app.state, "diag_at", 0.0)
    cached = getattr(app.state, "diag", None)
    if cached is not None and not force and time.monotonic() - at < DIAG_EVERY_S:
        return cached

    rows = await asyncio.to_thread(app.state.storage.diagnostic_rows, DIAG_DAYS, DIAG_STEP_S)
    if not rows:
        return {"ready": False, "alarms": [], "detectors": {}, "days": 0.0,
                "rules": [{"name": r.name, "title": r.title, "watches": r.message} for r in DIAG_RULES],
                "latest": {}, "samples": 0, "baseline_h": DIAG_BASELINE_H,
                "step_s": DIAG_STEP_S,
                "from": None, "to": None}

    def work() -> dict:
        first = pd.to_datetime(rows[0]["ts"])
        fit_until = first + pd.Timedelta(hours=DIAG_BASELINE_H)
        signals = build_signals(rows, fit_until=fit_until)
        alarms = detect_faults(signals, DIAG_BASELINE_H)
        span = (signals.index[-1] - signals.index[0]).total_seconds() / 86400 if len(signals) else 0.0
        # Останнє значення самої ознаки показуємо навіть тоді, коли тривоги
        # немає: інакше сторінка діагностики складається з шести рядків
        # «усе гаразд» і нічого не каже про те, що саме вона міряє.
        latest: dict[str, float] = {}
        for rule in DIAG_RULES:
            if rule.column in signals:
                series = signals[rule.column].astype("float64").dropna()
                if len(series):
                    latest[rule.name] = round(float(series.iloc[-1]), 6)
        return {
            "ready": span > DIAG_BASELINE_H / 24,
            "days": round(span, 1),
            "baseline_h": DIAG_BASELINE_H,
            "detectors": detector_readiness(signals, DIAG_BASELINE_H),
            "rules": [{"name": r.name, "title": r.title, "watches": r.message} for r in DIAG_RULES],
            "latest": latest,
            "alarms": [a.as_dict() for a in alarms],
            "samples": len(rows),
            "step_s": DIAG_STEP_S,
            "from": signals.index[0].isoformat(timespec="minutes") if len(signals) else None,
            "to": signals.index[-1].isoformat(timespec="minutes") if len(signals) else None,
        }

    result = await asyncio.to_thread(work)
    app.state.diag, app.state.diag_at = result, time.monotonic()
    return result


@app.get("/api/diagnostics")
async def diagnostics(refresh: bool = False):
    """Що діагностика бачить на цьому обладнанні просто зараз.

    Тривога тут означає відхилення від норми самого об'єкта, а не перевищення
    порога: пороги спрацьовують тоді, коли вже пізно, а KPI 4 вимагає
    попередження за добу. Поле `detectors` показує, які детектори вже набрали
    історії: «ще мало даних» і «несправності немає» — різні твердження.
    """
    return await _diagnostics(force=refresh)


@app.get("/api/diagnostics/kpi")
async def diagnostics_kpi(days: int = DIAG_DAYS):
    """Оцінка KPI 4: повнота виявлення, хибні тривоги, запас часу.

    Повнота й запас міряються на телеметрії цього ж об'єкта з внесеною
    прогресивною несправністю, хибні тривоги — на ній же без внесень. Прогін
    важкий, тож ручний: це сторінка для роботи, а не для дашборду.
    """
    rows = await asyncio.to_thread(app.state.storage.diagnostic_rows, days, DIAG_STEP_S)
    if not rows:
        raise HTTPException(400, "телеметрії ще немає")
    cfg = _planner_cfg()
    report = await asyncio.to_thread(
        evaluate_kpi4, rows, DIAG_BASELINE_H, None, None,
        (cfg.site, cfg.pv.model_copy(update={"installed": True}), cfg.inverter.mppt_efficiency),
    )
    return report.as_dict()


@app.get("/api/flex")
async def get_flex():
    """Гнучкі прилади і що з ними робить останній план."""
    st = app.state.settings
    plan: LivePlan | None = getattr(app.state, "last_plan", None)
    planned = {f["entity_id"]: f for f in (plan.flex if plan else [])}
    return {
        "mode": st.flex_mode,
        "sources": SOURCE_TEXT,
        "last_apply": getattr(app.state, "last_flex", None),
        "loads": [
            {**f.model_dump(),
             "delivered_kwh": round(_flex_delivered(datetime.now()).get(f.entity_id, 0.0), 2),
             "plan": planned.get(f.entity_id)}
            for f in st.flexible
        ],
    }


@app.put("/api/flex")
async def put_flex(items: list[FlexibleLoad]):
    """Список гнучких приладів задає власник: лише він знає, що вдома терпить
    відкладене вмикання, а що ні."""
    st = app.state.settings
    st.flexible = items
    st.save()
    return [f.model_dump() for f in items]


@app.get("/api/control")
async def control():
    """Поточне рішення контуру і журнал останніх."""
    current = getattr(app.state, "last_decision", None)
    return {
        "mode": app.state.settings.control_mode,
        "writes_registers": app.state.settings.control_mode == "active",
        "current": current.as_dict() if current else None,
        "recent": app.state.storage.recent_decisions(40),
    }


class HaConfig(BaseModel):
    """Адреса й токен Home Assistant — приходять з інтерфейсу, не з файлу."""

    url: str = ""
    token: str = ""


@app.put("/api/ha/config")
async def put_ha_config(cfg: HaConfig):
    """Зберігає підключення, попередньо перевіривши його.

    Поганий токен не записуємо: інакше інтеграція тихо не працюватиме, а
    користувач думатиме, що все гаразд.
    """
    st = app.state.settings
    url, token = cfg.url.strip().rstrip("/"), cfg.token.strip()
    if not url or not token:
        st.ha_url, st.ha_token = "", ""
        st.save()
        return {"saved": True, "connected": False, "error": None, "entities": 0}

    client = HomeAssistant(url, token)
    try:
        await asyncio.to_thread(client.ping)
        entities = await asyncio.to_thread(client.entities)
    except HomeAssistantError as e:
        return {"saved": False, "connected": False, "error": str(e), "entities": 0}

    st.ha_url, st.ha_token = url, token
    st.save()
    return {"saved": True, "connected": True, "error": None, "entities": len(entities)}


@app.post("/api/ha/switch")
async def ha_switch(entity_id: str, on: bool):
    """Увімкнути чи вимкнути прилад просто з нашого інтерфейсу."""
    client = _ha()
    if client is None:
        raise HTTPException(400, "Home Assistant не підключено")
    try:
        await asyncio.to_thread(client.turn, entity_id, on)
    except HomeAssistantError as e:
        raise HTTPException(502, str(e)) from e
    return {"entity_id": entity_id, "on": on}


def _ha() -> HomeAssistant | None:
    """Клієнт Home Assistant, якщо інтеграція налаштована."""
    st = app.state.settings
    if not st.ha_url or not st.ha_token:
        return None
    return HomeAssistant(st.ha_url, st.ha_token)


@app.get("/api/ha/status")
async def ha_status():
    """Чи є звʼязок з Home Assistant і які прилади він бачить."""
    client = _ha()
    if client is None:
        return {"configured": False, "connected": False, "error": None, "entities": []}
    try:
        message = await asyncio.to_thread(client.ping)
        entities = await asyncio.to_thread(client.entities)
    except HomeAssistantError as e:
        return {"configured": True, "connected": False, "error": str(e), "entities": []}
    return {
        "configured": True, "connected": True, "error": None, "message": message,
        "entities": [{"entity_id": e.entity_id, "name": e.name, "state": e.state, "domain": e.domain}
                     for e in entities],
    }


@app.get("/api/devices")
async def devices():
    """Керовані прилади. Джерело одне — Home Assistant: він уже вміє тисячі
    пристроїв, і дублювати це власними драйверами немає сенсу."""
    ha = await ha_status()
    return {"ha_connected": ha["connected"], "entities": ha["entities"]}


@app.post("/api/devices/switch")
async def device_switch(entity_id: str, on: bool):
    """Вмикає чи вимикає прилад через Home Assistant."""
    return await ha_switch(entity_id, on)


@app.get("/api/ha/appliances")
async def get_appliances():
    return [a.model_dump() for a in app.state.settings.appliances]


@app.put("/api/ha/appliances")
async def put_appliances(items: list[Appliance]):
    """Правила для приладів: що вимикати під час відключення, а що ніколи."""
    st = app.state.settings
    st.appliances = items
    st.save()
    return [a.model_dump() for a in items]


@app.get("/api/ha/shedding")
async def shedding():
    """План скидання навантаження просто зараз."""
    st = app.state.settings
    sample = app.state.poller.last or {}
    grid_v = sample.get("grid_v")
    outage = grid_v is not None and grid_v < 150

    enough = None
    if outage:
        now_state = await outage_now()
        enough = now_state.get("enough")

    on_now: set[str] | None = None
    client = _ha()
    if client is not None:
        try:
            on_now = {e.entity_id for e in await asyncio.to_thread(client.entities) if e.is_on}
        except HomeAssistantError:
            on_now = None

    actions = plan_shedding(st.appliances, outage, enough, on_now)
    return {
        "mode": st.shedding_mode,
        "applied": False,  # поки що тільки план; вимикання вмикається окремо
        "outage": outage,
        "charge_is_enough": enough,
        "saved_w": round(saved_w(actions, st.appliances)),
        "actions": [a.__dict__ for a in actions],
    }


@app.get("/api/profile")
async def profile():
    """Звички споживання за годиною доби — на них спирається планування."""
    p = _profile()
    if p is None:
        return {"ready": False, "days": 0}
    return {"ready": True, "days": p.days, "overall_mean_w": p.overall_mean,
            "workday_mean": p.workday_mean, "workday_p80": p.workday_p80,
            "weekend_mean": p.weekend_mean, "weekend_p80": p.weekend_p80,
            "samples_by_hour": p.counts}


@app.get("/api/outages/now")
async def outage_now():
    """Поточне відключення: планове воно чи аварійне, і чи вистачить заряду.

    Різниця принципова: у планового кінець відомий із графіка, в аварійного — ні,
    тому орієнтир береться з минулих випадків і свідомо береться песимістичний.
    """
    sample = app.state.poller.last or {}
    grid_v = sample.get("grid_v")
    if grid_v is None or grid_v > 150:
        return {"active": False}

    now = datetime.now()
    rows = app.state.storage.history(hours=48, limit=20000)
    found = detect(rows)
    ongoing = next((o for o in found if o.ongoing), None)
    start = datetime.fromisoformat(ongoing.start) if ongoing else now

    days, _ = await _days_for(app.state.settings, now)
    windows = [w.bounds(d.day) for d in days for w in d.windows if w.kind == "off"]
    kind, end = classify_ongoing(start, now, windows)
    if kind == "emergency":
        end = assumed_end(start, found)

    usable, cutoff = _battery_limits()
    inv = load_config().inverter
    profile = _profile()
    soc = sample.get("soc")

    hours_left = max(0.0, (end - now).total_seconds() / 3600) if end else None
    soc_at_end = None
    if soc is not None and hours_left:
        load = profile.expected_w(now, end, conservative=True) if profile else _recent_load_w(sample, rows)
        draw = battery_draw_w(load, inv.inverting_fixed_w, inv.inverter_efficiency)
        soc_at_end = round(soc - soc_drop_pct(draw, hours_left, usable), 1)

    return {
        "active": True,
        "kind": kind,
        "start": start.isoformat(timespec="minutes"),
        "minutes": round((now - start).total_seconds() / 60),
        "end": end.isoformat(timespec="minutes") if end else None,
        "end_is_guess": kind == "emergency",
        "hours_left": None if hours_left is None else round(hours_left, 2),
        "soc_now": soc,
        "soc_at_end": soc_at_end,
        "enough": None if soc_at_end is None else soc_at_end > cutoff,
        "cutoff_pct": cutoff,
    }


@app.get("/api/outages/providers")
async def providers():
    reg = load_registry()
    return {"regions": reg.regions(), "fallback_groups": reg.fallback_groups}


@app.get("/api/outages/groups")
async def groups(provider_id: str):
    """Черги постачальника. Там, де є API, список живий — у Києві їх 60."""
    reg = load_registry()
    provider = reg.get(provider_id)
    if provider is None:
        return {"groups": [], "live": False, "error": "невідомий постачальник"}
    if provider.source == "yasno" and provider.region_id and provider.dso_id:
        try:
            raw = await asyncio.to_thread(_planned, provider)
            return {"groups": yasno.groups(raw), "live": True, "error": None}
        except Exception as e:
            return {"groups": reg.groups_for(provider_id), "live": False,
                    "error": f"{type(e).__name__}: {e}"}
    return {"groups": reg.groups_for(provider_id), "live": False, "error": None}


async def _days_for(settings, now: datetime) -> tuple[list, str]:
    """Розклад із API постачальника, а як його немає — введений вручну."""
    reg = load_registry()
    provider = reg.get(settings.outage_provider)
    if provider and provider.source == "yasno" and settings.outage_group:
        try:
            raw = await asyncio.to_thread(_planned, provider)
            days = yasno.day_schedules(raw, settings.outage_group, provider.id)
            if days:
                return days, "yasno"
        except Exception as e:
            return ScheduleStore().around(now), f"помилка API: {type(e).__name__}"
    return ScheduleStore().around(now), "manual"


def _api_provider(provider_id: str) -> Provider:
    provider = load_registry().get(provider_id)
    if provider is None or provider.source != "yasno" or not provider.region_id:
        raise HTTPException(404, "у цього постачальника немає пошуку за адресою")
    return provider


@app.get("/api/outages/streets")
async def streets(provider_id: str, query: str):
    """Підказки вулиць. Коротші за два символи запити API не любить."""
    if len(query.strip()) < 2:
        return []
    p = _api_provider(provider_id)
    return await asyncio.to_thread(yasno.streets, p.region_id, p.dso_id, query.strip())


@app.get("/api/outages/houses")
async def houses(provider_id: str, street_id: int, query: str = ""):
    p = _api_provider(provider_id)
    return await asyncio.to_thread(yasno.houses, p.region_id, p.dso_id, street_id, query)


@app.get("/api/outages/find-group")
async def find_group(provider_id: str, street_id: int, house_id: int):
    """Черга за адресою плюс зіставлення з ключем розкладу."""
    p = _api_provider(provider_id)
    group = await asyncio.to_thread(yasno.find_group, p.region_id, p.dso_id, street_id, house_id)
    if not group:
        return {"group": None, "matches": [], "error": "для цієї адреси черга не визначена"}
    raw = await asyncio.to_thread(_planned, p)
    return {"group": group, "matches": yasno.resolve_group(raw, group), "error": None}


@app.get("/api/outages/schedule")
async def schedule():
    now = datetime.now()
    days, origin = await _days_for(app.state.settings, now)
    usable, cutoff = _battery_limits()
    nxt = next_window(days, now)

    out: dict = {"days": [d.model_dump() for d in days], "next": None, "origin": origin}
    if not nxt:
        return out

    window, start, end = nxt
    rows = app.state.storage.history(hours=24, limit=2000)
    sample = app.state.poller.last or {}
    inv = load_config().inverter
    profile = _profile()
    if profile is not None:
        # Беремо очікуване споживання саме тих годин, на які випадає вікно,
        # і обережну оцінку — резерв не можна планувати за оптимістичним середнім.
        avg_load = profile.expected_w(max(now, start), end, conservative=True)
        basis = f"профіль {max(now, start):%H:%M}–{end:%H:%M}"
    else:
        avg_load = _recent_load_w(sample, rows)
        basis = "середнє за останні зчитування"
    draw_w = battery_draw_w(avg_load, inv.inverting_fixed_w, inv.inverter_efficiency)
    draw_source = (f"{basis}: {round(avg_load)} Вт + {round(inv.inverting_fixed_w)} Вт інвертора"
                   f" і {(1 / inv.inverter_efficiency - 1) * 100:.1f} % на перетворення")

    soc_now = sample.get("soc")
    active = start <= now < end
    hours_left = max(0.0, (end - max(now, start)).total_seconds() / 3600)

    # До початку вікна заряд теж не стоїть на місці: інвертор тихо тягне з АКБ,
    # навіть поки дім живиться від мережі.
    soc_at_start = soc_now
    if soc_now is not None and not active:
        soc_at_start = round(soc_after_idle(
            soc_now, max(0.0, (start - now).total_seconds() / 3600), inv.battery_idle_w, usable), 1)

    soc_after = depletes_at = None
    if soc_at_start is not None and usable > 0:
        drop = soc_drop_pct(draw_w, hours_left, usable)
        soc_after = round(soc_at_start - drop, 1)
        if soc_after < cutoff and drop > 0:
            # Коли заряд дійде до відсічки — інвертор зупинить розряд саме тут.
            hours_to_cutoff = (soc_at_start - cutoff) / 100 * usable / (draw_w / 1000)
            depletes_at = (max(now, start) + timedelta(hours=hours_to_cutoff)).isoformat(timespec="minutes")

    out["next"] = {
        "start": start.isoformat(timespec="minutes"),
        "end": end.isoformat(timespec="minutes"),
        "hours": round(window.hours, 2),
        "hours_left": round(hours_left, 2),
        "in_minutes": round((start - now).total_seconds() / 60),
        "active": active,
        "avg_load_w": round(avg_load),
        "draw_w": round(draw_w),
        "draw_source": draw_source,
        "required_soc_pct": required_soc_pct(window.hours, draw_w, usable, cutoff),
        "soc_now": soc_now,
        "soc_at_start_pct": soc_at_start,
        "soc_after_pct": soc_after,
        "cutoff_pct": cutoff,
        "depletes_at": depletes_at,
    }
    return out


@app.put("/api/outages/schedule")
async def put_schedule(day: DaySchedule):
    ScheduleStore().save(day)
    return day.model_dump()


@app.get("/api/outages/history")
async def outage_history(days: int = 30):
    rows = app.state.storage.history(hours=days * 24, limit=100_000)
    found = detect(rows)
    usable, cutoff = _battery_limits()
    return {
        "outages": [o.as_dict() for o in found],
        "recommendation": recommend_reserve_pct(found, usable, cutoff),
        "stats": summarise(found, usable, cutoff),
        "usable_kwh": round(usable, 2),
        "cutoff_pct": cutoff,
    }


@app.websocket("/ws")
async def ws(socket: WebSocket):
    await socket.accept()
    queue: asyncio.Queue = asyncio.Queue(maxsize=8)
    loop = asyncio.get_running_loop()

    def push(sample: dict) -> None:
        loop.call_soon_threadsafe(lambda: queue.put_nowait(sample) if not queue.full() else None)

    if app.state.poller.last:
        await socket.send_json(app.state.poller.last)
    app.state.poller.subscribe(push)
    try:
        while True:
            await socket.send_json(await queue.get())
    except (WebSocketDisconnect, RuntimeError):
        pass
    finally:
        app.state.poller.unsubscribe(push)


# Зібраний дашборд віддається з того самого порту, що й API, — щоб із телефона в тій
# самій мережі вистачало одного порту й не потрібен був dev-сервер Vite.
# Монтується останнім: усе, що вище, вже розібрало свої шляхи.
if DIST.is_dir():
    app.mount("/", StaticFiles(directory=DIST, html=True), name="ui")
