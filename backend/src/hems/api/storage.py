"""Сховище телеметрії: SQLite, один рядок на зчитування.

Ключові величини лежать окремими колонками (щоб будувати графіки запитом),
повний декодований зріз — у JSON-полі, щоб нічого не втратити для подальшого аналізу.
"""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterable
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

DEFAULT_DB = Path(__file__).resolve().parents[3] / "data" / "telemetry.sqlite"

SCHEMA = """
CREATE TABLE IF NOT EXISTS telemetry (
    ts            TEXT PRIMARY KEY,
    status        INTEGER,
    soc           REAL,
    battery_v     REAL,
    battery_w     REAL,
    load_w        REAL,
    grid_w        REAL,
    grid_v        REAL,
    pv_w          REAL,
    cell_min_v    REAL,
    cell_max_v    REAL,
    bms_ok        INTEGER,
    payload       TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS telemetry_ts ON telemetry (ts);

CREATE TABLE IF NOT EXISTS decisions (
    ts       TEXT PRIMARY KEY,
    charge   INTEGER NOT NULL,
    reason   TEXT NOT NULL,
    applied  INTEGER NOT NULL DEFAULT 0,
    payload  TEXT NOT NULL
);
"""

COLUMNS = ("status", "soc", "battery_v", "battery_w", "load_w", "grid_w",
           "grid_v", "pv_w", "cell_min_v", "cell_max_v", "bms_ok")


class Storage:
    def __init__(self, path: Path | str = DEFAULT_DB):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(self.path, check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._db.executescript(SCHEMA)
        self._db.commit()

    def close(self) -> None:
        self._db.close()

    def add(self, sample: dict[str, Any]) -> None:
        values = [sample.get(c) for c in COLUMNS]
        self._db.execute(
            f"INSERT OR REPLACE INTO telemetry (ts, {', '.join(COLUMNS)}, payload) "
            f"VALUES (?, {', '.join('?' * len(COLUMNS))}, ?)",
            [sample["ts"], *values, json.dumps(sample, ensure_ascii=False)],
        )
        self._db.commit()

    def history(self, hours: float = 24, limit: int = 2000) -> list[dict[str, Any]]:
        """Зріз за останні `hours` годин, прорідений до `limit` точок."""
        since = (datetime.now() - timedelta(hours=hours)).isoformat(timespec="seconds")
        total = self._db.execute(
            "SELECT COUNT(*) FROM telemetry WHERE ts >= ?", (since,)
        ).fetchone()[0]
        step = max(1, total // limit)
        rows = self._db.execute(
            f"SELECT ts, {', '.join(COLUMNS)} FROM telemetry WHERE ts >= ? "
            f"AND rowid % {step} = 0 ORDER BY ts",
            (since,),
        ).fetchall()
        return [dict(r) for r in rows]

    def add_decision(self, decision: dict[str, Any], applied: bool) -> None:
        self._db.execute(
            "INSERT OR REPLACE INTO decisions (ts, charge, reason, applied, payload) VALUES (?,?,?,?,?)",
            (decision["at"], int(decision["charge"]), decision["reason"], int(applied),
             json.dumps(decision, ensure_ascii=False)),
        )
        self._db.commit()

    def recent_decisions(self, limit: int = 50) -> list[dict[str, Any]]:
        rows = self._db.execute(
            "SELECT payload, applied FROM decisions ORDER BY ts DESC LIMIT ?", (limit,)
        ).fetchall()
        return [{**json.loads(r["payload"]), "applied": bool(r["applied"])} for r in rows]

    def load_rows(self, days: float = 30) -> list[dict[str, Any]]:
        """Час і навантаження без проріджування — для побудови профілю споживання."""
        since = (datetime.now() - timedelta(days=days)).isoformat(timespec="seconds")
        rows = self._db.execute(
            "SELECT ts, load_w FROM telemetry WHERE ts >= ? AND load_w IS NOT NULL ORDER BY ts",
            (since,),
        ).fetchall()
        return [dict(r) for r in rows]

    def last(self) -> dict[str, Any] | None:
        row = self._db.execute(
            "SELECT payload FROM telemetry ORDER BY ts DESC LIMIT 1"
        ).fetchone()
        return json.loads(row["payload"]) if row else None

    def span(self) -> tuple[str | None, str | None, int]:
        """Межі накопичених даних і кількість зчитувань — для сторінки стану."""
        row = self._db.execute(
            "SELECT MIN(ts) AS lo, MAX(ts) AS hi, COUNT(*) AS n FROM telemetry"
        ).fetchone()
        return row["lo"], row["hi"], row["n"]
