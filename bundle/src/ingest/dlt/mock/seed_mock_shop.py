"""Generate a folder of MOCK web shop exports, the kind of files clients drop on SFTP,
SharePoint or a storage account. English column names, fake data, deterministic.

    orders/orders_<YYYY-MM-DD>.csv   one file per day (semicolon-separated, like a Nordic
                                     Excel export), modified at the end of that day
    returns/returns.jsonl            every return so far, one JSON object per line
    budget/budget_2026.xlsx          monthly budget per sales channel (sheet "Budget")

Each run writes the files for the `days` days up to `today`. A file for a given day
always has the same content and modification time, so an incremental load reads only
the days it has not seen: the next day's run picks up one new orders file.

Used by `seed: mock_shop` on a filesystem source (docs/examples/ingestion-sources.yaml) and
by mock/demo_sources.py.
"""

from __future__ import annotations

import csv
import json
import os
import random
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

KIND = "files"  # read by ingest_config.py: this seed makes a folder of files, not a database

PRODUCTS = [
    ("SKU-1001", "Wool sweater", 899.0),
    ("SKU-1002", "Rain jacket", 1499.0),
    ("SKU-1003", "Hiking boots", 1899.0),
    ("SKU-1004", "Thermal socks", 149.0),
    ("SKU-1005", "Knitted hat", 249.0),
    ("SKU-1006", "Down vest", 1299.0),
]
CHANNELS = ["web", "app", "marketplace"]


def _stamp(path: Path, when: datetime) -> None:
    ts = when.timestamp()
    os.utime(path, (ts, ts))


def orders_for(day: date) -> list[dict]:
    rng = random.Random(day.toordinal())
    rows = []
    for n in range(rng.randint(8, 15)):
        sku, _, price = rng.choice(PRODUCTS)
        rows.append(
            {
                "order_id": f"{day:%Y%m%d}-{n + 1:03d}",
                "order_date": day.isoformat(),
                "customer_id": f"C{rng.randint(1, 60):04d}",
                "sku": sku,
                "quantity": rng.randint(1, 3),
                "unit_price_nok": price,
                "channel": rng.choice(CHANNELS),
            }
        )
    return rows


def seed(folder: str, days: int = 14, today: str | None = None) -> dict[str, int]:
    """Write the files; returns {file: rows} for the tests."""
    root = Path(folder)
    end = date.fromisoformat(today) if today else datetime.now(timezone.utc).date()
    counts: dict[str, int] = {}

    (root / "orders").mkdir(parents=True, exist_ok=True)
    all_orders = []
    for i in range(days - 1, -1, -1):
        day = end - timedelta(days=i)
        rows = orders_for(day)
        all_orders += rows
        path = root / "orders" / f"orders_{day.isoformat()}.csv"
        with path.open("w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0]), delimiter=";")
            w.writeheader()
            w.writerows(rows)
        _stamp(path, datetime.combine(day, time(23, 59), tzinfo=timezone.utc))
        counts[f"orders/{path.name}"] = len(rows)

    (root / "returns").mkdir(exist_ok=True)
    rng = random.Random(end.toordinal())
    returns = [
        {"return_id": f"R-{o['order_id']}", "order_id": o["order_id"], "reason": rng.choice(["wrong size", "damaged", "changed mind"]),
         "refund_nok": o["unit_price_nok"], "received_on": o["order_date"]}
        for o in all_orders
        if random.Random(o["order_id"]).random() < 0.08
    ]
    path = root / "returns" / "returns.jsonl"
    path.write_text("".join(json.dumps(r) + "\n" for r in returns), encoding="utf-8")
    _stamp(path, datetime.combine(end, time(23, 59), tzinfo=timezone.utc))
    counts["returns/returns.jsonl"] = len(returns)

    from openpyxl import Workbook

    (root / "budget").mkdir(exist_ok=True)
    wb = Workbook()
    ws = wb.active
    ws.title = "Budget"
    ws.append(["month", "channel", "budget_nok"])
    for m in range(1, 13):
        for c, ch in enumerate(CHANNELS):
            ws.append([f"2026-{m:02d}", ch, 250000 + 15000 * m + 40000 * c])
    path = root / "budget" / "budget_2026.xlsx"
    wb.save(path)
    _stamp(path, datetime(2026, 1, 5, 9, 0, tzinfo=timezone.utc))
    counts["budget/budget_2026.xlsx"] = 36
    return counts


if __name__ == "__main__":
    import sys

    print(seed(sys.argv[1] if len(sys.argv) > 1 else "mock_shop_files"))
