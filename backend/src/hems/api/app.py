"""HTTP API дашборду: стан інвертора, історія, налаштування, живий канал.

    uv run uvicorn hems.api.app:app --host 0.0.0.0 --port 8000
"""

from __future__ import annotations

import asyncio
import contextlib
import time
import os
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from datetime import date as Date, datetime, timedelta

from hems.analysis.outages import detect, recommend_reserve_pct, summarise
from hems.api.poller import Poller
from hems.api.settings import UserSettings
from hems.api.storage import Storage
from hems.config import load_config
from hems.outages.registry import Provider, load_registry
from hems.outages.sources import yasno
from hems.outages.schedule import DaySchedule, ScheduleStore, next_window, required_soc_pct

PORT_PATH = os.environ.get("HEMS_PORT", "/dev/growatt")
DIST = Path(__file__).resolve().parents[4] / "frontend" / "dist"


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.storage = Storage()
    app.state.settings = UserSettings.load()
    app.state.poller = Poller(
        PORT_PATH, app.state.storage, interval_s=app.state.settings.poll_interval_s
    )
    task = asyncio.create_task(app.state.poller.run())
    yield
    task.cancel()
    with contextlib.suppress(asyncio.CancelledError):
        await task
    app.state.storage.close()


app = FastAPI(title="HEMS", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"]
)


def _autonomy(sample: dict | None, rows: list[dict]) -> dict | None:
    """Скільки протримає АКБ при нинішньому споживанні й до котрої години.

    Поки мережа є, розряду немає й міряти нічого — тоді це прогноз «якщо зникне
    зараз», і він позначений hypothetical, щоб цифру не плутали з виміряною.
    """
    if not sample or sample.get("soc") is None:
        return None
    usable, cutoff = _battery_limits()
    soc = sample["soc"]
    recent = rows[-30:] or rows

    discharging = (sample.get("battery_w") or 0) > 50
    if discharging:
        vals = [r["battery_w"] for r in recent if (r.get("battery_w") or 0) > 50]
        draw_w = sum(vals) / len(vals) if vals else sample["battery_w"]
        source = "виміряно: розряд"
    else:
        loads = [r["load_w"] for r in recent if r.get("load_w")]
        avg_load = sum(loads) / len(loads) if loads else (sample.get("load_w") or 0)
        draw_w = avg_load + load_config().inverter.idle_power_kw * 1000
        source = "оцінка: поточне навантаження + власне споживання"

    available_kwh = max(0.0, (soc - cutoff) / 100 * usable)
    if draw_w <= 0:
        return {"hours": None, "until": None, "draw_w": round(draw_w),
                "source": source, "hypothetical": not discharging,
                "available_kwh": round(available_kwh, 2), "cutoff_pct": cutoff}
    hours = available_kwh / (draw_w / 1000)
    return {
        "hours": round(hours, 2),
        "until": (datetime.now() + timedelta(hours=hours)).isoformat(timespec="minutes"),
        "draw_w": round(draw_w),
        "source": source,
        "hypothetical": not discharging,
        "available_kwh": round(available_kwh, 2),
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
    return app.state.settings.model_dump()


@app.put("/api/settings")
async def put_settings(new: UserSettings):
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


def _battery_draw_w(rows: list[dict], avg_load_w: float) -> tuple[float, str]:
    """Скільки насправді тягнеться з АКБ під час відключення.

    Під час розряду беремо виміряну потужність АКБ — вона вже містить і власне
    споживання інвертора. Поза відключенням його доводиться додавати оцінкою.
    """
    discharge = [r["battery_w"] for r in rows if (r.get("battery_w") or 0) > 50]
    if discharge:
        return sum(discharge) / len(discharge), "виміряно під час розряду"
    idle_w = load_config().inverter.idle_power_kw * 1000
    return avg_load_w + idle_w, "оцінка: навантаження + власне споживання"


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
    loads = [r["load_w"] for r in rows if r.get("load_w")]
    avg_load = sum(loads) / len(loads) if loads else 0.0
    draw_w, draw_source = _battery_draw_w(rows, avg_load)

    soc_now = (app.state.poller.last or {}).get("soc")
    active = start <= now < end
    hours_left = max(0.0, (end - max(now, start)).total_seconds() / 3600)

    soc_after = depletes_at = None
    if soc_now is not None and usable > 0:
        drop = draw_w / 1000 * hours_left / usable * 100
        soc_after = round(soc_now - drop, 1)
        if soc_after < cutoff and drop > 0:
            # Коли заряд дійде до відсічки — інвертор зупинить розряд саме тут.
            hours_to_cutoff = (soc_now - cutoff) / 100 * usable / (draw_w / 1000)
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
