"""Клієнт Home Assistant: читання стану приладів і керування ними.

HEMS сам не вміє вмикати чайник — зате це вміє Home Assistant. Під час
відключення частину навантаження треба скидати, і рішення, що саме скидати,
приймає HEMS, бо лише він знає заряд, графік і прогноз.
"""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass
from typing import Any

import requests
import websockets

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
        self._token = token
        self._headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}

    def _call(self, method: str, path: str, payload: dict | None = None) -> Any:
        try:
            r = requests.request(method, f"{self.base_url}{path}", headers=self._headers,
                                 json=payload, timeout=self.timeout_s)
        except UnicodeEncodeError as e:
            # Заголовки HTTP лише ASCII: кирилиця чи «розумні» лапки з буфера
            # обміну інакше валять запит нечитабельною помилкою кодування.
            raise HomeAssistantError("токен містить недопустимі символи — скопіюйте його ще раз") from e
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

    def _registry_categories(self) -> dict[str, str | None]:
        """entity_category з реєстру сутностей — через REST його не віддають.

        Саме за ним відрізняються справжні прилади від службових перемикачів
        на кшталт «LED» чи «Auto-update enabled», які вимикати безглуздо.
        """
        url = self.base_url.replace("http://", "ws://").replace("https://", "wss://") + "/api/websocket"

        async def fetch() -> dict[str, str | None]:
            async with websockets.connect(url, open_timeout=self.timeout_s) as ws:
                await ws.recv()  # auth_required
                await ws.send(json.dumps({"type": "auth", "access_token": self._token}))
                if json.loads(await ws.recv()).get("type") != "auth_ok":
                    raise HomeAssistantError("Home Assistant не прийняв токен для WebSocket")
                await ws.send(json.dumps({"id": 1, "type": "config/entity_registry/list"}))
                while True:
                    msg = json.loads(await ws.recv())
                    if msg.get("id") == 1:
                        if not msg.get("success", False):
                            raise HomeAssistantError("реєстр сутностей недоступний")
                        return {e["entity_id"]: e.get("entity_category") for e in msg["result"]}

        try:
            return asyncio.run(asyncio.wait_for(fetch(), timeout=self.timeout_s * 2))
        except HomeAssistantError:
            raise
        except Exception:
            return {}  # без реєстру просто не фільтруємо — краще показати зайве, ніж нічого

    def entities(self, controllable_only: bool = True, skip_service: bool = True) -> list[Entity]:
        categories = self._registry_categories() if skip_service else {}
        out = []
        for item in self._call("GET", "/api/states") or []:
            entity_id = item.get("entity_id", "")
            domain = entity_id.split(".", 1)[0]
            if controllable_only and domain not in CONTROLLABLE:
                continue
            # config/diagnostic — службові перемикачі самого пристрою, не навантаження
            if skip_service and categories.get(entity_id):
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
