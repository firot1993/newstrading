import stat
from pathlib import Path


def test_startup_script_contract():
    script = Path("startup.sh")

    assert script.exists()
    assert script.stat().st_mode & stat.S_IXUSR

    text = script.read_text(encoding="utf-8")
    assert text.startswith("#!/usr/bin/env bash\n")
    assert "set -euo pipefail" in text
    assert 'HOST="${HOST:-127.0.0.1}"' in text
    assert 'PORT="${PORT:-8765}"' in text
    assert 'PYTHON="${PYTHON:-$ROOT_DIR/.venv/bin/python}"' in text
    assert "app.main:app" in text
    assert 'exec "$PYTHON" -m uvicorn' in text
