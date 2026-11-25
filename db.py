from contextlib import contextmanager
import sqlite3
from datetime import datetime

DB_PATH = "clinic_bot.db"


@contextmanager
def _conn():
    conn = sqlite3.connect(DB_PATH)
    try:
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


def list_leads():
    with _conn() as conn:
        return conn.execute(
            "SELECT created_at, name, phone, preferred_time, reason, doctor FROM leads "
            "ORDER BY id DESC"
        ).fetchall()
