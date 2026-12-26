from contextlib import contextmanager
import os
import sqlite3
import time
from datetime import datetime

DB_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "clinic_bot.db")


@contextmanager
def _conn():
    conn = sqlite3.connect(DB_PATH, timeout=10)
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute(
            """CREATE TABLE IF NOT EXISTS leads (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at TEXT, name TEXT, phone TEXT,
                preferred_time TEXT, reason TEXT)"""
        )
        cols = {r[1] for r in conn.execute("PRAGMA table_info(leads)")}
        if "doctor" not in cols:
            conn.execute("ALTER TABLE leads ADD COLUMN doctor TEXT DEFAULT ''")
        conn.execute(
            """CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                created_at TEXT, session_id TEXT, role TEXT, content TEXT)"""
        )
        conn.execute(
            """CREATE TABLE IF NOT EXISTS admin_lockout (
                id INTEGER PRIMARY KEY CHECK (id = 1),
                failed_attempts INTEGER NOT NULL DEFAULT 0,
                locked_until REAL NOT NULL DEFAULT 0)"""
        )
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def save_lead(name, phone, reason, preferred_time="", doctor=""):
    with _conn() as conn:
        conn.execute(
            "INSERT INTO leads (created_at, name, phone, preferred_time, reason, doctor) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (datetime.now().isoformat(timespec="seconds"), name, phone,
             preferred_time, reason, doctor),
        )


def log_message(session_id, role, content):
    with _conn() as conn:
        conn.execute(
            "INSERT INTO messages (created_at, session_id, role, content) "
            "VALUES (?, ?, ?, ?)",
            (datetime.now().isoformat(timespec="seconds"), session_id, role, content),
        )


def lead_exists(phone, preferred_time):
    with _conn() as conn:
        row = conn.execute(
            "SELECT 1 FROM leads WHERE phone = ? AND lower(trim(preferred_time)) = lower(trim(?)) LIMIT 1",
            (phone, preferred_time),
        ).fetchone()
        return row is not None


def list_leads(limit=500):
    with _conn() as conn:
        return conn.execute(
            "SELECT created_at, name, phone, preferred_time, reason, doctor FROM leads "
            "ORDER BY id DESC LIMIT ?",
            (int(limit),),
        ).fetchall()


def get_latest_lead_by_phone(phone):
    with _conn() as conn:
        return conn.execute(
            "SELECT id, name, phone, preferred_time, reason, doctor FROM leads "
            "WHERE phone = ? ORDER BY id DESC LIMIT 1",
            (phone,),
        ).fetchone()


def update_lead_slot(lead_id, name, reason, preferred_time, doctor=""):
    with _conn() as conn:
        conn.execute(
            "UPDATE leads SET created_at = ?, name = ?, reason = ?, preferred_time = ?, doctor = ? "
            "WHERE id = ?",
            (datetime.now().isoformat(timespec="seconds"), name, reason,
             preferred_time, doctor, int(lead_id)),
        )


def check_admin_lockout():
    """Return remaining lockout seconds (0 if not locked)."""
    now = time.time()
    with _conn() as conn:
        row = conn.execute(
            "SELECT failed_attempts, locked_until FROM admin_lockout WHERE id = 1"
        ).fetchone()
        if not row:
            return 0
        _, locked_until = row
        if locked_until > now:
            return int(locked_until - now) + 1
        return 0


def record_admin_failure(max_attempts=5, lockout_seconds=900):
    """Increment persistent failed admin attempts; lock when threshold reached."""
    now = time.time()
    with _conn() as conn:
        row = conn.execute(
            "SELECT failed_attempts, locked_until FROM admin_lockout WHERE id = 1"
        ).fetchone()
        fails = (row[0] if row and row[1] <= now else 0) + 1
        locked_until = now + lockout_seconds if fails >= max_attempts else 0.0
        conn.execute(
            "INSERT INTO admin_lockout (id, failed_attempts, locked_until) VALUES (1, ?, ?) "
            "ON CONFLICT(id) DO UPDATE SET failed_attempts = excluded.failed_attempts, "
            "locked_until = excluded.locked_until",
            (fails, locked_until),
        )
        return fails, int(max(0.0, locked_until - now))


def reset_admin_failures():
    with _conn() as conn:
        conn.execute(
            "INSERT INTO admin_lockout (id, failed_attempts, locked_until) VALUES (1, 0, 0) "
            "ON CONFLICT(id) DO UPDATE SET failed_attempts = 0, locked_until = 0"
        )
