"""SQLite storage for incidents, agent steps and the audit log."""
import json
import sqlite3
import threading
from contextlib import closing
from datetime import datetime, timezone

import config

_lock = threading.Lock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS incidents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    service TEXT, status TEXT, source TEXT, llm_mode TEXT,
    error_rate REAL,
    root_cause TEXT, evidence TEXT, confidence INTEGER, uncertainties TEXT,
    proposed_action TEXT, suspect_sha TEXT,
    approved_by TEXT, decided_at TEXT, reject_reason TEXT,
    rollback_output TEXT, post_error_rate REAL,
    postmortem TEXT,
    created_at TEXT, diagnosed_at TEXT, resolved_at TEXT
);
CREATE TABLE IF NOT EXISTS steps (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    incident_id INTEGER, seq INTEGER, ts TEXT,
    kind TEXT, tool TEXT, input TEXT, output TEXT
);
CREATE TABLE IF NOT EXISTS audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    incident_id INTEGER, ts TEXT, actor TEXT, action TEXT, detail TEXT
);
"""

INCIDENT_COLUMNS = {
    "status", "llm_mode", "root_cause", "evidence", "confidence", "uncertainties",
    "proposed_action", "suspect_sha", "approved_by", "decided_at", "reject_reason",
    "rollback_output", "post_error_rate", "postmortem", "diagnosed_at", "resolved_at",
}


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def _connect() -> sqlite3.Connection:
    conn = sqlite3.connect(config.DB_PATH, timeout=15)
    conn.row_factory = sqlite3.Row
    return conn


def init() -> None:
    config.DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    with _lock, closing(_connect()) as conn:
        conn.executescript(SCHEMA)
        conn.commit()


def execute(sql: str, args: tuple = ()) -> int:
    with _lock, closing(_connect()) as conn:
        cur = conn.execute(sql, args)
        conn.commit()
        return cur.lastrowid


def query(sql: str, args: tuple = ()) -> list[dict]:
    with closing(_connect()) as conn:
        return [dict(r) for r in conn.execute(sql, args).fetchall()]


# ---------------------------------------------------------------- incidents
def create_incident(service: str, error_rate: float, source: str) -> int:
    return execute(
        "INSERT INTO incidents (service, status, source, error_rate, created_at) VALUES (?,?,?,?,?)",
        (service, "investigating", source, error_rate, now()),
    )


def _decode(row: dict | None) -> dict | None:
    if not row:
        return None
    for key in ("evidence", "uncertainties"):
        row[key] = json.loads(row[key]) if row.get(key) else []
    return row


def get_incident(incident_id: int) -> dict | None:
    rows = query("SELECT * FROM incidents WHERE id=?", (incident_id,))
    return _decode(rows[0]) if rows else None


def latest_incident() -> dict | None:
    rows = query("SELECT * FROM incidents ORDER BY id DESC LIMIT 1")
    return _decode(rows[0]) if rows else None


def active_incident(service: str) -> dict | None:
    rows = query(
        "SELECT * FROM incidents WHERE service=? AND status IN "
        "('investigating','awaiting_approval','rolling_back') ORDER BY id DESC LIMIT 1",
        (service,),
    )
    return _decode(rows[0]) if rows else None


def list_incidents() -> list[dict]:
    return [_decode(r) for r in query("SELECT * FROM incidents ORDER BY id DESC LIMIT 50")]


def update_incident(incident_id: int, **fields) -> None:
    sets, args = [], []
    for key, val in fields.items():
        if key not in INCIDENT_COLUMNS:
            raise ValueError(f"unknown incident column: {key}")
        if key in ("evidence", "uncertainties") and not isinstance(val, str):
            val = json.dumps(val)
        sets.append(f"{key}=?")
        args.append(val)
    if sets:
        execute(f"UPDATE incidents SET {', '.join(sets)} WHERE id=?", (*args, incident_id))


# -------------------------------------------------------------------- steps
def add_step(incident_id: int, kind: str, tool: str = "", tool_input: dict | None = None, output: str = "") -> int:
    row = query("SELECT COALESCE(MAX(seq),0)+1 AS n FROM steps WHERE incident_id=?", (incident_id,))
    seq = row[0]["n"]
    execute(
        "INSERT INTO steps (incident_id, seq, ts, kind, tool, input, output) VALUES (?,?,?,?,?,?,?)",
        (incident_id, seq, now(), kind, tool, json.dumps(tool_input or {}), output[:4000]),
    )
    return seq


def get_steps(incident_id: int) -> list[dict]:
    rows = query("SELECT * FROM steps WHERE incident_id=? ORDER BY seq", (incident_id,))
    for r in rows:
        r["input"] = json.loads(r["input"] or "{}")
    return rows


# -------------------------------------------------------------------- audit
def add_audit(incident_id: int, actor: str, action: str, detail: str = "") -> None:
    execute(
        "INSERT INTO audit_log (incident_id, ts, actor, action, detail) VALUES (?,?,?,?,?)",
        (incident_id, now(), actor, action, detail),
    )


def get_audit(incident_id: int) -> list[dict]:
    return query("SELECT ts, actor, action, detail FROM audit_log WHERE incident_id=? ORDER BY id", (incident_id,))
