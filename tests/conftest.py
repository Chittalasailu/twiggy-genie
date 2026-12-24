"""Test setup: a throwaway SQLite database and a real server on a free port (MCP needs HTTP)."""
from __future__ import annotations

import os
import socket
import sys
import tempfile
import threading
import time
from pathlib import Path

_TMP = tempfile.mkdtemp(prefix="twiggy-test-")
# TEST_DATABASE_URL runs the suite against Postgres (an empty database); default is a throwaway SQLite file.
os.environ["DATABASE_URL"] = os.environ.get("TEST_DATABASE_URL") or f"sqlite:///{Path(_TMP, 'test.db').as_posix()}"
os.environ["AGENT_MODE"] = "rules"
os.environ["LLM_READS_MESSAGES"] = "0"  # tests of the reader switch it on
os.environ["SIM_SECONDS_PER_MINUTE"] = "0.05"
os.environ.pop("LLM_API_KEY", None)
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import httpx  # noqa: E402
import pytest  # noqa: E402
import uvicorn  # noqa: E402

from app.db import session_scope  # noqa: E402
from app.main import app  # noqa: E402
from app.seed import init_db  # noqa: E402

init_db()


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture(scope="session")
def base_url():
    port = _free_port()
    os.environ["PORT"] = str(port)
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(0.1)
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True
    thread.join(timeout=5)


@pytest.fixture()
def make_user(base_url):
    def _make(diet="veg", allergens=(), city="Bengaluru", budget=500):
        r = httpx.post(f"{base_url}/api/eval/token",
                       json={"diet": diet, "allergens": list(allergens), "city": city, "budget": budget})
        r.raise_for_status()
        return r.json()
    return _make


@pytest.fixture()
def db():
    with session_scope() as s:
        yield s
