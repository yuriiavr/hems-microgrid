"""Клієнт Home Assistant: читання стану приладів і керування ними.

HEMS сам не вміє вмикати чайник — зате це вміє Home Assistant. Під час
відключення частину навантаження треба скидати, і рішення, що саме скидати,
приймає HEMS, бо лише він знає заряд, графік і прогноз.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import requests

TIMEOUT_S = 10
# Домени, які взагалі можна вимикати. Решту (сенсори, камери) не чіпаємо.
CONTROLLABLE = ("switch", "light", "fan", "climate", "water_heater", "humidifier")


class HomeAssistantError(RuntimeError):
    pass


@dataclass(frozen=True)
class Entity:
    entity_id: str
    name: str
    state: str
    domain: str

    @property
    def is_on(self) -> bool:
        return self.state == "on"


class HomeAssistant:
    def __init__(self, base_url: str, token: str, timeout_s: float = TIMEOUT_S):
        self.base_url = base_url.rstrip("/")
        self.timeout_s = timeout_s
        self._headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}

    def _call(self, method: str, path: str, payload: dict | None = None) -> Any:
        try:
            r = requests.request(method, f"{self.base_url}{path}", headers=self._headers,
                                 json=payload, timeout=self.timeout_s)
        except requests.RequestException as e:
            raise HomeAssistantError(f"немає звʼязку з Home Assistant: {e}") from e
        if r.status_code == 401:
            raise HomeAssistantError("Home Assistant не прийняв токен")
        if not r.ok:
            raise HomeAssistantError(f"Home Assistant відповів {r.status_code}: {r.text[:200]}")
        return r.json() if r.content else None

    def ping(self) -> str:
        """Перевірка доступу: повертає повідомлення API."""
        data = self._call("GET", "/api/")
        return (data or {}).get("message", "ok")

    def entities(self, controllable_only: bool = True) -> list[Entity]:
        out = []
        for item in self._call("GET", "/api/states") or []:
            entity_id = item.get("entity_id", "")
            domain = entity_id.split(".", 1)[0]
            if controllable_only and domain not in CONTROLLABLE:
                continue
            out.append(Entity(
                entity_id=entity_id,
                name=(item.get("attributes") or {}).get("friendly_name") or entity_id,
                state=item.get("state", "unknown"),
                domain=domain,
            ))
        return sorted(out, key=lambda e: e.name)

    def turn(self, entity_id: str, on: bool) -> None:
        domain = entity_id.split(".", 1)[0]
        self._call("POST", f"/api/services/{domain}/turn_{'on' if on else 'off'}",
                   {"entity_id": entity_id})
