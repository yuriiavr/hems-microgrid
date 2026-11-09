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

-- Плани MILP у тіньовому режимі: що система записала б у регістри.
-- Потрібні, щоб після пілоту порівняти намір із тим, що сталося насправді.
CREATE TABLE IF NOT EXISTS plans (
    ts        TEXT PRIMARY KEY,
    mode      TEXT NOT NULL,
    charge_a  INTEGER NOT NULL,
    soc_pct   REAL,
    reason    TEXT NOT NULL,
    status    TEXT NOT NULL,
    applied   INTEGER NOT NULL DEFAULT 0,
    payload   TEXT NOT NULL
);

-- Спрацювання захисту по напрузі. Це доказова база KPI 2: скільки разів дім
-- лишився б на напрузі, якої техніка не витримує, і скільки часу загалом.
CREATE TABLE IF NOT EXISTS voltage_events (
    ts       TEXT PRIMARY KEY,
    kind     TEXT NOT NULL,
    grid_v   REAL NOT NULL,
    soc_pct  REAL,
    reason   TEXT NOT NULL,
    applied  INTEGER NOT NULL DEFAULT 0,
    payload  TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS voltage_events_ts ON voltage_events (ts);

-- Погода, за якою система планувала. Потрібна, щоб потім зіставити прогноз
-- генерації з фактом: без збереженого опромінення порівнювати нема з чим, бо
-- заднім числом погоду на конкретну чверть години вже не дістати.
CREATE TABLE IF NOT EXISTS weather (
    ts       TEXT PRIMARY KEY,
    ghi      REAL,
    temp_air REAL,
    source   TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS weather_ts ON weather (ts);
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

    def add_plan(self, plan: dict[str, Any], applied: bool) -> None:
        cmd = plan.get("command", {})
        self._db.execute(
            "INSERT OR REPLACE INTO plans (ts, mode, charge_a, soc_pct, reason, status, applied, payload) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [plan["at"], cmd.get("output_priority", ""), int(cmd.get("ac_charge_current_a", 0)),
             plan.get("soc_now_pct"), plan.get("reason", ""), plan.get("status", ""),
             int(applied), json.dumps(plan, ensure_ascii=False)],
        )
        self._db.commit()

    def recent_plans(self, limit: int = 50) -> list[dict[str, Any]]:
        rows = self._db.execute(
            "SELECT ts, mode, charge_a, soc_pct, reason, status, applied FROM plans "
            "ORDER BY ts DESC LIMIT ?", (limit,)
        ).fetchall()
        return [dict(r) for r in rows]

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

    def add_weather(self, ts: str, ghi: float | None, temp_air: float | None, source: str) -> None:
        """Опромінення й температура на момент `ts` — як їх бачила система."""
        self._db.execute(
            "INSERT OR REPLACE INTO weather (ts, ghi, temp_air, source) VALUES (?,?,?,?)",
            (ts, ghi, temp_air, source),
        )
        self._db.commit()

    def weather_rows(self, days: float = 30) -> list[dict[str, Any]]:
        since = (datetime.now() - timedelta(days=days)).isoformat(timespec="seconds")
        rows = self._db.execute(
            "SELECT ts, ghi, temp_air, source FROM weather WHERE ts >= ? AND ghi IS NOT NULL ORDER BY ts",
            (since,),
        ).fetchall()
        return [dict(r) for r in rows]

    def pv_rows(self, days: float = 30) -> list[dict[str, Any]]:
        """Генерація для підгонки моделі СЕС під конкретний дах.

        Разом із генерацією віддаємо заряд і потужність АКБ: за повної батареї
        інвертор сам зменшує збір із панелей, і такі проби для підгонки не
        годяться — модель виглядала б завищеною на кожному сонячному дні.
        """
        since = (datetime.now() - timedelta(days=days)).isoformat(timespec="seconds")
        rows = self._db.execute(
            "SELECT ts, pv_w, soc, battery_w, load_w FROM telemetry "
            "WHERE ts >= ? AND pv_w IS NOT NULL ORDER BY ts",
            (since,),
        ).fetchall()
        return [dict(r) for r in rows]

    def diagnostic_rows(self, days: float = 30, step_s: float = 60) -> list[dict[str, Any]]:
        """Зрізи з повним payload для діагностики, проріджені до `step_s`.

        Діагностика шукає тренди на годинах і добах, тож опитування кожні 10 с
        їй ні до чого: повний ряд за місяць — це 260 тис. рядків із JSON, і
        розбирати його щоразу немає сенсу.
        """
        since = (datetime.now() - timedelta(days=days)).isoformat(timespec="seconds")
        first = self._db.execute(
            "SELECT ts FROM telemetry WHERE ts >= ? ORDER BY ts LIMIT 2", (since,)
        ).fetchall()
        period_s = 10.0
        if len(first) == 2:
            period_s = max(1.0, (datetime.fromisoformat(first[1]["ts"])
                                 - datetime.fromisoformat(first[0]["ts"])).total_seconds())
        step = max(1, round(step_s / period_s))
        rows = self._db.execute(
            f"SELECT ts, {', '.join(COLUMNS)}, payload FROM telemetry WHERE ts >= ? "
            f"AND rowid % {step} = 0 ORDER BY ts",
            (since,),
        ).fetchall()
        return [dict(r) for r in rows]

    def add_voltage_event(self, event: dict[str, Any], applied: bool) -> None:
        self._db.execute(
            "INSERT OR REPLACE INTO voltage_events (ts, kind, grid_v, soc_pct, reason, applied, payload) "
            "VALUES (?,?,?,?,?,?,?)",
            [event["at"], event["kind"], event["grid_v"], event.get("soc_pct"),
             event["reason"], int(applied), json.dumps(event, ensure_ascii=False)],
        )
        self._db.commit()

    def recent_voltage_events(self, limit: int = 50) -> list[dict[str, Any]]:
        rows = self._db.execute(
            "SELECT payload, applied FROM voltage_events ORDER BY ts DESC LIMIT ?", (limit,)
        ).fetchall()
        return [{**json.loads(r["payload"]), "applied": bool(r["applied"])} for r in rows]

    def voltage_quality(self, days: float = 30) -> dict[str, Any]:
        """Якість напруги за спостереженнями: частка часу поза межами ДСТУ.

        Це і показник проблеми, і аргумент для звернення до постачальника:
        рахується зі справжніх зчитувань, а не з відчуттів.
        """
        since = (datetime.now() - timedelta(days=days)).isoformat(timespec="seconds")
        row = self._db.execute(
            """SELECT COUNT(*) n,
                      SUM(grid_v > 0 AND (grid_v < 207 OR grid_v > 253)) out_of_range,
                      SUM(grid_v > 0 AND grid_v < 200) below_200,
                      SUM(grid_v > 0 AND grid_v < 180) below_180,
                      MIN(CASE WHEN grid_v > 0 THEN grid_v END) min_v,
                      MAX(grid_v) max_v,
                      AVG(CASE WHEN grid_v > 0 THEN grid_v END) avg_v
                 FROM telemetry WHERE ts >= ?""",
            (since,),
        ).fetchone()
        n = row["n"] or 0
        share = lambda k: round(100 * (row[k] or 0) / n, 2) if n else None  # noqa: E731
        return {
            "days": days,
            "samples": n,
            "min_v": row["min_v"],
            "max_v": row["max_v"],
            "avg_v": round(row["avg_v"], 1) if row["avg_v"] else None,
            "share_out_of_range_pct": share("out_of_range"),
            "share_below_200_pct": share("below_200"),
            "share_below_180_pct": share("below_180"),
        }
