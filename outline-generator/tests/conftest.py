import os
import socket
import sys
import threading
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "local_app"))
FIXTURES = ROOT / "tests" / "fixtures"
CHROME = os.environ.get("OG_CHROMIUM", "/opt/pw-browsers/chromium-1243/chrome-linux64/chrome")


def port_free(port):
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", port)) != 0


@pytest.fixture(scope="session")
def mock_portal():
    from outline_generator import mockportal

    if port_free(8766):
        srv = mockportal.serve(8766)
        yield "http://localhost:8766"
        srv.shutdown()
    else:
        yield "http://localhost:8766"


@pytest.fixture
def og_home(tmp_path, monkeypatch):
    home = tmp_path / "OutlineGenerator"
    monkeypatch.setenv("OG_HOME", str(home))
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    from outline_generator.config import load

    cfg = load(home)
    cfg.output_folder = tmp_path / "Grant Outlines"
    return cfg


def chromium_path():
    return CHROME if Path(CHROME).exists() else None
