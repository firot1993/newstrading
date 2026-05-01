import sqlite3
from app.db import init_schema
from app.config import Settings


def test_set_and_get(memdb: sqlite3.Connection):
    init_schema(memdb)
    s = Settings(memdb)
    s.set("gemini_api_key", "abc123")
    assert s.get("gemini_api_key") == "abc123"


def test_get_missing_returns_default(memdb: sqlite3.Connection):
    init_schema(memdb)
    s = Settings(memdb)
    assert s.get("nope", default="x") == "x"


def test_set_overwrites(memdb: sqlite3.Connection):
    init_schema(memdb)
    s = Settings(memdb)
    s.set("k", "v1")
    s.set("k", "v2")
    assert s.get("k") == "v2"


def test_get_bool(memdb: sqlite3.Connection):
    init_schema(memdb)
    s = Settings(memdb)
    s.set("schedule_enabled", "true")
    assert s.get_bool("schedule_enabled") is True
    s.set("schedule_enabled", "false")
    assert s.get_bool("schedule_enabled") is False
    assert s.get_bool("missing", default=True) is True


def test_get_int(memdb: sqlite3.Connection):
    init_schema(memdb)
    s = Settings(memdb)
    s.set("max_concurrency", "7")
    assert s.get_int("max_concurrency") == 7
    assert s.get_int("missing", default=5) == 5


def test_all_returns_dict(memdb: sqlite3.Connection):
    init_schema(memdb)
    s = Settings(memdb)
    s.set("a", "1")
    s.set("b", "2")
    assert s.all() == {"a": "1", "b": "2"}
