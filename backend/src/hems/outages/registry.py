"""Довідник постачальників і черг.

Постачальники — дані (`config/providers.yaml`), а не код: додавання нової області
не потребує змін у Python. Черги НЕ зашиваються: там, де є API постачальника, їх
тягнемо звідти (у Києві, наприклад, 60 черг), а запасний список — лише підказка
для операторів без машинного джерела.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import yaml
from pydantic import BaseModel

DEFAULT_PATH = Path(__file__).resolve().parents[3] / "config" / "providers.yaml"


class Provider(BaseModel):
    id: str
    name: str
    region: str
    source: str = "manual"
    url: str | None = None
    groups: list[str] = []
    # Для source="yasno": ідентифікатори регіону й оператора в їхньому API.
    region_id: int | None = None
    dso_id: int | None = None


class Registry(BaseModel):
    fallback_groups: list[str] = []
    providers: list[Provider] = []

    def groups_for(self, provider_id: str) -> list[str]:
        """Запасний список черг. Для постачальників з API черги беруться живими."""
        p = self.get(provider_id)
        if p is None:
            return self.fallback_groups
        return p.groups or self.fallback_groups

    def get(self, provider_id: str) -> Provider | None:
        return next((p for p in self.providers if p.id == provider_id), None)

    def regions(self) -> list[dict]:
        """Постачальники, згруповані за регіоном — у такому вигляді їх показує інтерфейс."""
        out: dict[str, list[Provider]] = {}
        for p in self.providers:
            out.setdefault(p.region, []).append(p)
        return [
            {"region": r, "providers": [p.model_dump() for p in ps]}
            for r, ps in sorted(out.items())
        ]


@lru_cache(maxsize=1)
def load_registry(path: str | Path | None = None) -> Registry:
    p = Path(path) if path else DEFAULT_PATH
    if not p.exists():
        return Registry()
    return Registry.model_validate(yaml.safe_load(p.read_text(encoding="utf-8")) or {})
