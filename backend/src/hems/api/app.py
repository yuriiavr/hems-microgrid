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
from hems.control.loop import ControlDecision, decide
from hems.control.shedding import Appliance, plan as plan_shedding, saved_w
from hems.integrations.gree import GreeDevice, GreeError, bind as gree_bind, scan as gree_scan
from hems.integrations.homeassistant import HomeAssistant, HomeAssistantError
from hems.tariffs import cheap_hours, make_tariff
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
from hems.config import load_config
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
    tasks = [asyncio.create_task(app.state.poller.run()), asyncio.create_task(_control_loop())]
    yield
    for task in tasks:
        task.cancel()
    for task in tasks:
        with contextlib.suppress(asyncio.CancelledError):
            await task
    app.state.storage.close()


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
            lambda m: profile.expected_w(m, m), inv.battery_overhead_w,
        )
        draw_w = battery_draw_w(profile.expected_w(now, now + timedelta(hours=hours or 1)), inv.battery_overhead_w)
        basis = f"профіль споживання за {profile.days:.1f} доби"
    else:
        draw_w = battery_draw_w(_recent_load_w(sample, rows), inv.battery_overhead_w)
        hours = runtime_hours(sample["soc"], cutoff, draw_w, usable)
        basis = "середнє за останні зчитування"
    discharging = (sample.get("battery_w") or 0) > 50

    return {
        "hours": None if hours is None else round(hours, 2),
        "until": None if hours is None else (datetime.now() + timedelta(hours=hours)).isoformat(timespec="minutes"),
        "draw_w": round(draw_w),
        "source": ("розряд триває" if discharging else "прогноз на випадок відключення")
                  + f"; {basis} + {round(inv.battery_overhead_w)} Вт інвертора",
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


CONTROL_EVERY_S = 600  # рішення раз на 10 хв: частіше немає сенсу, тариф годинний


def _cheap_hours() -> set[int]:
    """Години дешевої зони за обраним тарифом."""
    cfg = load_config()
    cfg.tariff.kind = app.state.settings.tariff_kind
    cfg.tariff.base_price_uah = app.state.settings.base_price_uah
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
        overhead_w=inv.battery_overhead_w,
        usable_kwh=usable,
        cutoff_pct=cutoff,
    )


async def _control_loop() -> None:
    """Тіньовий режим: рахує рішення й пише в журнал, інвертора не чіпає.

    Запис у регістри зʼявиться лише після того, як власник подивиться журнал
    і погодиться з рішеннями — саме для цього тіньовий режим і потрібен.
    """
    previous: str | None = None
    # Перше рішення без жодного зчитування — беззмістовне: контур не знає заряду.
    while app.state.poller.last is None:
        await asyncio.sleep(5)
    while True:
        try:
            if app.state.settings.control_mode != "off":
                d = await _decide_now()
                # Пишемо зміну рішення й у будь-якому разі раз на годину.
                if d.reason != previous or d.at.endswith(":00"):
                    app.state.storage.add_decision(d.as_dict(), applied=False)
                    previous = d.reason
                app.state.last_decision = d
        except Exception as e:  # контур не має права впасти разом зі збором телеметрії
            log.warning("контур керування: %s: %s", type(e).__name__, e)
        await asyncio.sleep(CONTROL_EVERY_S)


@app.get("/api/control")
async def control():
    """Поточне рішення контуру і журнал останніх."""
    current = getattr(app.state, "last_decision", None)
    return {
        "mode": app.state.settings.control_mode,
        "writes_registers": False,  # поки що тільки тінь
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


GREE_PREFIX = "gree:"


def _broadcast() -> str:
    """Широкомовна адреса поточної мережі — за адресою вже доданих пристроїв."""
    devices = app.state.settings.gree_devices
    base = devices[0].ip if devices else "192.168.31.1"
    return base.rsplit(".", 1)[0] + ".255"


async def _gree_entities() -> list[dict]:
    """Додані кондиціонери з живим станом — у тому ж вигляді, що й прилади HA."""
    out = []
    for d in app.state.settings.gree_devices:
        entry = {"entity_id": d.entity_id, "name": d.name, "domain": "gree",
                 "state": "unavailable", "detail": None}
        try:
            st = await asyncio.to_thread(d.client().status)
            entry["state"] = "on" if st["on"] else "off"
            entry["detail"] = st
        except GreeError as e:
            entry["error"] = str(e)
        out.append(entry)
    return out


@app.get("/api/gree/discover")
async def gree_discover():
    """Кондиціонери в мережі. Нічого не додає — лише показує, що знайшлось.

    У щільній забудові відповідають і сусідські: на пілоті їх було троє.
    Тому додавання тільки вручну, за MAC.
    """
    try:
        found = await asyncio.to_thread(gree_scan, _broadcast())
    except OSError as e:
        raise HTTPException(502, f"сканування не вдалось: {e}") from e
    added = {d.mac for d in app.state.settings.gree_devices}
    return [{"ip": f.ip, "mac": f.mac, "added": f.mac in added} for f in found]


@app.post("/api/gree/add")
async def gree_add(ip: str, mac: str, name: str = "Кондиціонер"):
    """Додає кондиціонер: отримує персональний ключ і запамʼятовує його."""
    st = app.state.settings
    if any(d.mac == mac for d in st.gree_devices):
        raise HTTPException(409, "цей кондиціонер уже доданий")
    try:
        key, enc_mode = await asyncio.to_thread(gree_bind, ip, mac)
    except GreeError as e:
        raise HTTPException(502, str(e)) from e
    device = GreeDevice(mac=mac, name=name, ip=ip, key=key, enc_mode=enc_mode)
    st.gree_devices = [*st.gree_devices, device]
    st.save()
    return {"entity_id": device.entity_id, "name": device.name, "enc_mode": enc_mode}


@app.delete("/api/gree/{mac}")
async def gree_remove(mac: str):
    st = app.state.settings
    st.gree_devices = [d for d in st.gree_devices if d.mac != mac]
    st.appliances = [a for a in st.appliances if a.entity_id != f"{GREE_PREFIX}{mac}"]
    st.save()
    return {"removed": mac}


@app.get("/api/devices")
async def devices():
    """Усі керовані прилади разом: з Home Assistant і додані кондиціонери."""
    ha = await ha_status()
    return {
        "ha_connected": ha["connected"],
        "entities": [*ha["entities"], *await _gree_entities()],
    }


@app.post("/api/devices/switch")
async def device_switch(entity_id: str, on: bool):
    """Вмикає чи вимикає прилад — байдуже, з HA він чи кондиціонер Gree."""
    if entity_id.startswith(GREE_PREFIX):
        mac = entity_id[len(GREE_PREFIX):]
        device = next((d for d in app.state.settings.gree_devices if d.mac == mac), None)
        if device is None:
            raise HTTPException(404, "кондиціонер не доданий")
        client = device.client()
        try:
            await asyncio.to_thread(client.set_power, on)
        except GreeError:
            # DHCP міг видати іншу адресу — шукаємо той самий MAC і пробуємо ще раз
            if not await asyncio.to_thread(client.rediscover, _broadcast()):
                raise HTTPException(502, "кондиціонер не відповідає") from None
            await asyncio.to_thread(client.set_power, on)
            device.ip = client.ip
            app.state.settings.save()
        return {"entity_id": entity_id, "on": on}
    return await ha_switch(entity_id, on)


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
        soc_at_end = round(soc - soc_drop_pct(battery_draw_w(load, inv.battery_overhead_w), hours_left, usable), 1)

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
    draw_w = battery_draw_w(avg_load, inv.battery_overhead_w)
    draw_source = f"{basis}: {round(avg_load)} Вт + {round(inv.battery_overhead_w)} Вт інвертора"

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
