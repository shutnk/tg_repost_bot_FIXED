import sqlite3
import logging
from datetime import datetime

log = logging.getLogger(__name__)


class Database:
    def __init__(self, path: str = "posted.db"):
        self.path = path
        self._init()

    def _connect(self):
        conn = sqlite3.connect(self.path)
        conn.row_factory = sqlite3.Row
        return conn

    def _init(self):
        with self._connect() as conn:
            conn.execute("""
                CREATE TABLE IF NOT EXISTS posted_messages (
                    source_id INTEGER PRIMARY KEY,
                    posted_at TEXT NOT NULL,
                    status    TEXT DEFAULT 'ok'
                )
            """)
            conn.execute("""
                CREATE TABLE IF NOT EXISTS error_log (
                    id        INTEGER PRIMARY KEY AUTOINCREMENT,
                    source_id TEXT,
                    error     TEXT,
                    logged_at TEXT NOT NULL
                )
            """)
            conn.commit()
        log.info(f"База данных инициализирована: {self.path}")

    def is_posted(self, source_id: int) -> bool:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT 1 FROM posted_messages WHERE source_id = ?", (source_id,)
            ).fetchone()
        return row is not None

    def mark_posted(self, source_id: int, status: str = "ok"):
        with self._connect() as conn:
            conn.execute(
                "INSERT OR IGNORE INTO posted_messages (source_id, posted_at, status) VALUES (?, ?, ?)",
                (source_id, datetime.utcnow().isoformat(), status),
            )
            conn.commit()

    def log_error(self, source_id: str, error: str):
        with self._connect() as conn:
            conn.execute(
                "INSERT INTO error_log (source_id, error, logged_at) VALUES (?, ?, ?)",
                (source_id, error, datetime.utcnow().isoformat()),
            )
            conn.commit()

    def stats(self) -> dict:
        with self._connect() as conn:
            total = conn.execute("SELECT COUNT(*) FROM posted_messages").fetchone()[0]
            errors = conn.execute("SELECT COUNT(*) FROM error_log").fetchone()[0]
        return {"total_posted": total, "total_errors": errors}
