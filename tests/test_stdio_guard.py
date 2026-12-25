from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "packages" / "shared"))

from onec_mcp_shared.stdio_guard import (  # noqa: E402
    fatal_stdio,
    log_line,
    log_path,
    note_duplicate,
    run_stdio_with_retry,
)


def test_note_duplicate_leaves_live_pid(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("MCP_GATES_ROOT", str(tmp_path / "gates"))
    guard = tmp_path / "stdio-guard"
    guard.mkdir()
    real = os.getpid()
    (guard / "load.pid").write_text(str(real), encoding="utf-8")
    monkeypatch.setattr("onec_mcp_shared.stdio_guard.os.getpid", lambda: real + 100000)
    monkeypatch.setattr("onec_mcp_shared.stdio_guard.os.getppid", lambda: real + 100001)
    monkeypatch.setattr("onec_mcp_shared.stdio_guard.pid_alive", lambda pid: pid == real)
    found = note_duplicate("load")
    assert found == real
    text = log_path("load").read_text(encoding="utf-8")
    assert "duplicate live pid=" in text
    assert "left running" in text


def test_retry_once_then_success(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("MCP_GATES_ROOT", str(tmp_path / "gates"))
    calls = {"n": 0}

    def runner():
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("temporary")

    run_stdio_with_retry("storage", runner)
    assert calls["n"] == 2
    assert "stdio retry once" in log_path("storage").read_text(encoding="utf-8")


def test_closed_pipe_is_not_retried(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("MCP_GATES_ROOT", str(tmp_path / "gates"))
    calls = {"n": 0}

    def runner():
        calls["n"] += 1
        raise BrokenPipeError("closed")

    with pytest.raises(BrokenPipeError):
        run_stdio_with_retry("load", runner)
    assert calls["n"] == 1
    assert fatal_stdio(BrokenPipeError("closed")) is True


def test_log_line_writes(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("MCP_GATES_ROOT", str(tmp_path / "gates"))
    log_line("dump", "probe")
    assert "probe" in log_path("dump").read_text(encoding="utf-8")
