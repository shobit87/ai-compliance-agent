"""SQLite store for remediation tickets. Stands in for Jira or ServiceNow in the demo."""

from __future__ import annotations

import os
import sqlite3
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

_SCHEMA = """
CREATE TABLE IF NOT EXISTS tickets (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    ticket_id TEXT UNIQUE,
    idempotency_key TEXT UNIQUE NOT NULL,
    run_id TEXT NOT NULL,
    control_id TEXT NOT NULL,
    title TEXT NOT NULL,
    severity TEXT NOT NULL,
    owner_role TEXT NOT NULL,
    due_date TEXT NOT NULL,
    description TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'open',
    approved_by TEXT NOT NULL,
    created_at TEXT NOT NULL
)
"""
_COLUMNS = (
    "ticket_id", "run_id", "control_id", "title", "severity", "owner_role", "due_date",
    "description", "status", "approved_by", "created_at",
)


def db_path() -> Path:
    root = Path(os.getenv("DATA_DIR", "data"))
    root.mkdir(parents=True, exist_ok=True)
    return root / "tickets.db"


def _connect() -> sqlite3.Connection:
    connection = sqlite3.connect(db_path(), timeout=10)
    connection.execute(_SCHEMA)
    return connection


def _row_to_dict(row: tuple) -> dict:
    return dict(zip(_COLUMNS, row, strict=True))


def create_ticket(
    *,
    run_id: str,
    control_id: str,
    title: str,
    severity: str,
    owner_role: str,
    due_days: int,
    description: str,
    approved_by: str,
) -> dict:
    """Insert once per (run, control). A retried call returns the existing ticket."""

    key = f"{run_id}:{control_id}"
    due = (date.today() + timedelta(days=due_days)).isoformat()
    created = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with closing(_connect()) as connection, connection:
        cursor = connection.execute(
            "INSERT OR IGNORE INTO tickets (idempotency_key, run_id, control_id, title, severity,"
            " owner_role, due_date, description, approved_by, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (key, run_id, control_id, title, severity, owner_role, due, description, approved_by, created),
        )
        created_now = cursor.rowcount == 1
        if created_now:
            connection.execute(
                "UPDATE tickets SET ticket_id = ? WHERE seq = ?",
                (f"REM-{cursor.lastrowid:04d}", cursor.lastrowid),
            )
        row = connection.execute(
            f"SELECT {', '.join(_COLUMNS)} FROM tickets WHERE idempotency_key = ?", (key,)
        ).fetchone()
    ticket = _row_to_dict(row)
    ticket["created_now"] = created_now
    return ticket


def list_tickets(run_id: str = "") -> list[dict]:
    query = f"SELECT {', '.join(_COLUMNS)} FROM tickets"
    params: tuple = ()
    if run_id:
        query += " WHERE run_id = ?"
        params = (run_id,)
    with closing(_connect()) as connection:
        rows = connection.execute(query + " ORDER BY seq DESC LIMIT 200", params).fetchall()
    return [_row_to_dict(row) for row in rows]
