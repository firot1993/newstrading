import sqlite3
from app.db import init_schema
from app.config import Settings
from app.scheduler import build_trigger


def test_build_trigger_uses_settings(memdb: sqlite3.Connection):
    init_schema(memdb)
    s = Settings(memdb)
    s.set("schedule_cron", "30 7 * * 1-5")
    s.set("schedule_tz", "America/New_York")
    trig = build_trigger(s)
    repr_s = repr(trig)
    assert "30" in repr_s
    assert "7" in repr_s
    assert "America/New_York" in repr_s


def test_build_trigger_falls_back_to_default(memdb: sqlite3.Connection):
    init_schema(memdb)
    s = Settings(memdb)
    trig = build_trigger(s)
    assert "hour='8'" in repr(trig) or "hour=8" in repr(trig)
