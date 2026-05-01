"""Key-value settings backed by the `settings` table."""
from __future__ import annotations

import sqlite3


DEFAULTS: dict[str, str] = {
    "schedule_enabled": "true",
    "schedule_cron": "0 8 * * *",
    "schedule_tz": "Asia/Hong_Kong",
    "max_concurrency": "5",
    "section_earnings": "true",
    "section_company": "true",
    "section_analyst": "true",
    "gemini_model": "gemini-2.0-flash",
}

# Known Gemini models that support `google_search` grounding. Surfaced in the
# settings UI as a dropdown; users can still type any model name they want.
GEMINI_MODELS: list[str] = [
    "gemini-2.0-flash",
    "gemini-2.0-flash-lite",
    "gemini-2.5-flash",
    "gemini-2.5-flash-lite",
    "gemini-2.5-pro",
]


class Settings:
    def __init__(self, conn: sqlite3.Connection) -> None:
        self._conn = conn

    def get(self, key: str, default: str | None = None) -> str | None:
        row = self._conn.execute(
            "SELECT value FROM settings WHERE key = ?", (key,)
        ).fetchone()
        if row is not None:
            return row["value"]
        if key in DEFAULTS:
            return DEFAULTS[key]
        return default

    def get_bool(self, key: str, default: bool = False) -> bool:
        v = self.get(key)
        if v is None:
            return default
        return v.strip().lower() in ("1", "true", "yes", "on")

    def get_int(self, key: str, default: int = 0) -> int:
        v = self.get(key)
        if v is None:
            return default
        try:
            return int(v)
        except ValueError:
            return default

    def set(self, key: str, value: str) -> None:
        self._conn.execute(
            "INSERT INTO settings (key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )

    def all(self) -> dict[str, str]:
        return {
            row["key"]: row["value"]
            for row in self._conn.execute("SELECT key, value FROM settings")
        }
