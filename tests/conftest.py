"""All test effects belong to tmp_path; network access is a test failure."""
import builtins
import io
import itertools
import json
import os
from pathlib import Path
import socket
import sys
import urllib.request

import pytest

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(autouse=True)
def isolate_effects(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    for key in ("DISCORD_WEBHOOK_URL", "SLACK_WEBHOOK_URL", "LLM_BACKEND", "DEFAULT_MODEL"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("PYTHONDONTWRITEBYTECODE", "1")
    attempts = []

    def forbid_network(*args, **kwargs):
        attempts.append("network")
        raise AssertionError("Network access is forbidden in offline tests")

    monkeypatch.setattr(socket.socket, "connect", forbid_network)
    monkeypatch.setattr(socket.socket, "connect_ex", forbid_network)
    monkeypatch.setattr(socket, "create_connection", forbid_network)
    monkeypatch.setattr(socket, "getaddrinfo", forbid_network)
    monkeypatch.setattr(urllib.request, "urlopen", forbid_network)

    def check_write(path):
        if isinstance(path, int):
            return
        target = Path(os.fsdecode(path)).resolve()
        if not target.is_relative_to(tmp_path):
            attempts.append("write")
            raise AssertionError(f"Write outside tmp_path: {target}")

    def guarded_open(original):
        def open_file(file, mode="r", *args, **kwargs):
            if any(flag in mode for flag in "wax+"):
                check_write(file)
            return original(file, mode, *args, **kwargs)
        return open_file

    monkeypatch.setattr(builtins, "open", guarded_open(builtins.open))
    monkeypatch.setattr(io, "open", guarded_open(io.open))
    original_mkdir = os.mkdir

    def mkdir(path, *args, **kwargs):
        check_write(path)
        return original_mkdir(path, *args, **kwargs)

    monkeypatch.setattr(os, "mkdir", mkdir)
    yield
    # Detect even attempted effects swallowed by production error handling.
    assert attempts == []


@pytest.fixture
def config_dir():
    return ROOT / "config"


@pytest.fixture
def states_factory(tmp_path):
    ids = itertools.count()

    def write(states, defaults=None):
        path = tmp_path / f"states-{next(ids)}.json"
        path.write_text(json.dumps({"defaults": defaults or {}, "states": states}), encoding="utf-8")
        return path

    return write


@pytest.fixture
def router_factory(tmp_path, config_dir):
    ids = itertools.count()

    def write(**overrides):
        doc = {
            "active": "base", "shadow": "tuned", "shadow_mode": False,
            "base_path": str(config_dir / "states.standard.json"),
            "tuned_path": str(config_dir / "states.standard.tuned.json"),
        }
        doc.update(overrides)
        path = tmp_path / f"router-{next(ids)}.json"
        path.write_text(json.dumps(doc), encoding="utf-8")
        return path

    return write

