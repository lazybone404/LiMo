"""对话用量流水。保留实际发生的调用，独立于消息的编辑与删除。"""

import sqlite3
from contextlib import closing
from datetime import date, datetime, timedelta
from pathlib import Path


def _connect(root: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(root / "usage.sqlite3")
    conn.row_factory = sqlite3.Row
    conn.execute("""
        CREATE TABLE IF NOT EXISTS usage_events (
            id TEXT PRIMARY KEY,
            timestamp TEXT NOT NULL,
            provider TEXT NOT NULL,
            model TEXT NOT NULL,
            input INTEGER NOT NULL,
            output INTEGER NOT NULL,
            cached INTEGER,
            reasoning INTEGER,
            cost REAL,
            price_in REAL,
            price_out REAL
        )
    """)
    return conn


def record(root: Path, event_id: str, usage: dict, price_in: float | None,
           price_out: float | None) -> None:
    with closing(_connect(root)) as conn, conn:
        conn.execute("""
            INSERT OR IGNORE INTO usage_events
                (id, timestamp, provider, model, input, output, cached, reasoning, cost, price_in, price_out)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, (event_id, datetime.now().isoformat(), usage["provider"], usage["model"],
              usage["input"], usage["output"], usage.get("cached"), usage.get("reasoning"),
              usage.get("cost"), price_in, price_out))


def summary(root: Path, days: int) -> dict:
    if not (root / "usage.sqlite3").exists():
        return {"models": [], "days": []}
    since = (date.today() - timedelta(days=days - 1)).isoformat()
    columns = """COUNT(*) AS turns, SUM(input) AS input, SUM(output) AS output,
                 SUM(cached) AS cached, SUM(reasoning) AS reasoning,
                 CASE WHEN COUNT(cost) = COUNT(*) THEN ROUND(SUM(cost), 6) END AS cost"""
    with closing(_connect(root)) as conn:
        models = conn.execute(f"""
            SELECT provider, model, {columns} FROM usage_events WHERE timestamp >= ?
            GROUP BY provider, model ORDER BY SUM(input + output) DESC
        """, (since,))
        dates = conn.execute(f"""
            SELECT substr(timestamp, 1, 10) AS date, {columns}
            FROM usage_events WHERE timestamp >= ? GROUP BY date ORDER BY date
        """, (since,))
        return {"models": [dict(row) for row in models], "days": [dict(row) for row in dates]}
