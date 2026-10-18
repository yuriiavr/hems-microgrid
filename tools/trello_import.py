"""Створює в Trello дошку спринту з docs/board.csv.

Колонки — статуси, мітки — тижні Т0–Т6, у картках дедлайн, напрям, KPI і нотатки.

Потрібні TRELLO_KEY і TRELLO_TOKEN у змінних середовища або у файлі .env
в корені проєкту (див. .env.example).

    python tools/trello_import.py --dry-run   # лише показати, що буде створено
    python tools/trello_import.py
"""

from __future__ import annotations

import argparse
import csv
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
API = "https://api.trello.com/1"
BOARD_NAME = "Спринт HEMS — магістерська робота"
STATUSES = ("Заплановано", "В роботі", "На перевірці", "Готово")
WEEK_COLORS = {"Т0": "sky", "Т1": "green", "Т2": "lime", "Т3": "yellow", "Т4": "orange", "Т5": "red", "Т6": "purple"}


def load_env() -> None:
    env = ROOT / ".env"
    if not env.exists():
        return
    for line in env.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, value = line.split("=", 1)
            os.environ.setdefault(key.strip(), value.strip().strip('"'))


def call(method: str, path: str, **params: str) -> dict:
    params |= {"key": os.environ["TRELLO_KEY"], "token": os.environ["TRELLO_TOKEN"]}
    url = f"{API}{path}?{urllib.parse.urlencode(params)}"
    try:
        with urllib.request.urlopen(urllib.request.Request(url, method=method), timeout=30) as resp:
            return json.load(resp)
    except urllib.error.HTTPError as e:
        sys.exit(f"Trello API {method} {path}: {e.code} {e.read().decode(errors='replace')}")


def card_description(row: dict[str, str]) -> str:
    lines = [
        f"**Тиждень:** {row['Week']} ({row['Start']} – {row['Due']})",
        f"**Напрям:** {row['Area']}",
        f"**KPI:** {row['KPI']}" if row["KPI"] else "",
        row["Notes"],
    ]
    return "\n\n".join(line for line in lines if line)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--csv", default=str(ROOT / "docs" / "board.csv"))
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args()

    with open(args.csv, encoding="utf-8", newline="") as f:
        rows = list(csv.DictReader(f))
    unknown = {r["Status"] for r in rows} - set(STATUSES) | {r["Week"] for r in rows} - set(WEEK_COLORS)
    if unknown:
        sys.exit(f"Невідомі статуси або тижні в CSV: {sorted(unknown)}")

    if args.dry_run:
        for status in STATUSES:
            cards = [r for r in rows if r["Status"] == status]
            print(f"\n[{status}] — {len(cards)}")
            for r in cards:
                print(f"  {r['Week']}  до {r['Due']}  {r['Title']}")
        return

    load_env()
    if not os.environ.get("TRELLO_KEY") or not os.environ.get("TRELLO_TOKEN"):
        sys.exit("Немає TRELLO_KEY / TRELLO_TOKEN: заповніть .env за зразком .env.example")

    board = call("POST", "/boards/", name=BOARD_NAME, defaultLists="false", defaultLabels="false")
    lists = {s: call("POST", "/lists", name=s, idBoard=board["id"], pos="bottom")["id"] for s in STATUSES}
    labels = {w: call("POST", "/labels", name=w, color=c, idBoard=board["id"])["id"] for w, c in WEEK_COLORS.items()}
    for r in rows:
        call(
            "POST",
            "/cards",
            idList=lists[r["Status"]],
            name=r["Title"],
            desc=card_description(r),
            due=f"{r['Due']}T16:00:00.000Z",  # 18:00–19:00 за Києвом
            dueComplete=str(r["Status"] == "Готово").lower(),
            idLabels=labels[r["Week"]],
            pos="bottom",
        )
    print(f"Створено {len(rows)} карток: {board['shortUrl']}")


if __name__ == "__main__":
    main()
