"""Офіційне API Yasno (ДТЕК) — планові відключення для Києва та Дніпра.

Черги приходять від постачальника, а не з нашого довідника: у Києві їх 60, і будь-який
зашитий список застаріє. Слоти API задає хвилинами від півночі, тип "Definite" —
плановане відключення.
"""

from __future__ import annotations

from datetime import date as Date
from typing import Any

import requests
from pydantic import BaseModel

from hems.outages.schedule import DaySchedule, Window

BASE = "https://app.yasno.ua/api/blackout-service/public/shutdowns"
REGIONS_URL = f"{BASE}/addresses/v2/regions"
PLANNED_URL = BASE + "/regions/{region_id}/dsos/{dso_id}/planned-outages"
GROUP_BY_ADDRESS_URL = f"{BASE}/addresses/v2/group"
STREETS_URL = f"{BASE}/addresses/v2/streets"
HOUSES_URL = f"{BASE}/addresses/v2/houses"

OUTAGE_TYPE = "Definite"
TIMEOUT_S = 15


class Dso(BaseModel):
    id: int
    name: str


class Region(BaseModel):
    id: int
    value: str
    hasCities: bool = False
    dsos: list[Dso] = []


def _get(url: str, params: dict | None = None) -> Any:
    r = requests.get(url, params=params, timeout=TIMEOUT_S,
                     headers={"Accept": "application/json"})
    r.raise_for_status()
    return r.json()


def regions() -> list[Region]:
    return [Region.model_validate(r) for r in _get(REGIONS_URL)]


def planned(region_id: int, dso_id: int) -> dict[str, Any]:
    """Сирий розклад: ключ — черга, значення — today/tomorrow зі слотами."""
    return _get(PLANNED_URL.format(region_id=region_id, dso_id=dso_id))


def minutes_to_hhmm(minutes: int) -> str:
    """1440 → "00:00": кінець доби модель трактує як перехід через північ."""
    return f"{(minutes // 60) % 24:02d}:{minutes % 60:02d}"


def slots_to_windows(slots: list[dict]) -> list[Window]:
    """Лишаємо тільки відключення й склеюємо суміжні слоти в одне вікно."""
    windows: list[Window] = []
    for slot in sorted((s for s in slots if s.get("type") == OUTAGE_TYPE),
                       key=lambda s: s["start"]):
        if windows and windows[-1].end == minutes_to_hhmm(slot["start"]):
            windows[-1] = Window(start=windows[-1].start,
                                 end=minutes_to_hhmm(slot["end"]))
        else:
            windows.append(Window(start=minutes_to_hhmm(slot["start"]),
                                  end=minutes_to_hhmm(slot["end"])))
    return windows


def day_schedules(raw: dict[str, Any], group: str, provider_id: str) -> list[DaySchedule]:
    """Розклади на сьогодні й завтра для однієї черги."""
    block = raw.get(group)
    if not block:
        return []
    out: list[DaySchedule] = []
    for key in ("today", "tomorrow"):
        day = block.get(key) or {}
        if not day.get("date"):
            continue
        out.append(DaySchedule(
            date=Date.fromisoformat(day["date"][:10]).isoformat(),
            provider=provider_id,
            group=group,
            source=f"yasno:{day.get('status', '')}",
            updated_at=block.get("updatedOn", ""),
            windows=slots_to_windows(day.get("slots", [])),
        ))
    return out


def groups(raw: dict[str, Any]) -> list[str]:
    """Черги в порядку «1.1, 1.2, 2.1…», а не в лексикографічному."""
    def key(g: str) -> tuple[float, ...]:
        try:
            return tuple(float(x) for x in g.split("."))
        except ValueError:
            return (float("inf"),)
    return sorted(raw.keys(), key=key)


def streets(region_id: int, dso_id: int, query: str) -> list[dict]:
    """Вулиці за частиною назви: [{"id": 1011, "value": "вул. Хрещатик"}]."""
    return _get(STREETS_URL, {"regionId": region_id, "dsoId": dso_id, "query": query})


def houses(region_id: int, dso_id: int, street_id: int, query: str = "") -> list[dict]:
    """Будинки на вулиці. Усі чотири параметри обовʼязкові — інакше API віддає 404."""
    return _get(HOUSES_URL, {"regionId": region_id, "dsoId": dso_id,
                             "streetId": street_id, "query": query})


def find_group(region_id: int, dso_id: int, street_id: int, house_id: int) -> str | None:
    """Черга за адресою — щоб користувач не шукав її на сайті постачальника."""
    data = _get(GROUP_BY_ADDRESS_URL, {"regionId": region_id, "dsoId": dso_id,
                                       "streetId": street_id, "houseId": house_id})
    # API віддає номер черги числом (19), а розклад ключований рядком ("19.1").
    value = data.get("group") or data.get("value") if isinstance(data, dict) else data
    return None if value is None else str(value)


def resolve_group(raw: dict[str, Any], group: str) -> list[str]:
    """Ключі розкладу, що відповідають черзі з пошуку за адресою.

    Пошук віддає основний номер ("19"), а розклад ключований з підчергою ("19.1").
    Повертаємо всі збіги: зараз у Києві підчерга завжди одна, але якщо зʼявиться
    друга, вибір має лишитись за користувачем, а не за нашим здогадом.
    """
    group = str(group or "")
    if not group:
        return []
    if group in raw:
        return [group]
    return [k for k in groups(raw) if k.split(".")[0] == group.split(".")[0]]
