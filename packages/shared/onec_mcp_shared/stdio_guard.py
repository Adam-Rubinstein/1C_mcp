"""Stdio MCP lifecycle: crash log, one reconnect, duplicate note. Does not kill processes."""

from __future__ import annotations

import os
import sys
import time
import traceback
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]


def _log_dir() -> Path:
    raw = (os.environ.get("MCP_GATES_ROOT") or "").strip()
    base = Path(raw).parent if raw else ROOT / ".tmp"
    path = base / "logs"
    path.mkdir(parents=True, exist_ok=True)
    return path


def log_path(server: str) -> Path:
    safe = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in server) or "server"
    return _log_dir() / f"stdio-{safe}.log"


def log_line(server: str, message: str) -> None:
    stamp = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    line = f"{stamp} pid={os.getpid()} ppid={os.getppid()} {message}\n"
    try:
        with log_path(server).open("a", encoding="utf-8") as handle:
            handle.write(line)
    except OSError:
        pass


def pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except OSError:
        return False
    except SystemError:
        return False
    return True


def _pid_file(server: str) -> Path:
    folder = _log_dir().parent / "stdio-guard"
    folder.mkdir(parents=True, exist_ok=True)
    safe = "".join(ch if ch.isalnum() or ch in "-_" else "_" for ch in server) or "server"
    return folder / f"{safe}.pid"


def note_duplicate(server: str) -> int | None:
    """Remember this pid. If another live pid of the same server is recorded, log it and leave it running."""
    path = _pid_file(server)
    previous = 0
    try:
        text = path.read_text(encoding="utf-8").strip()
        previous = int(text.split()[0]) if text else 0
    except (OSError, ValueError):
        previous = 0
    mine = {os.getpid(), os.getppid()}
    duplicate = previous if previous not in mine and pid_alive(previous) else None
    if duplicate:
        log_line(server, f"duplicate live pid={duplicate}; left running")
    try:
        path.write_text(str(os.getpid()), encoding="utf-8")
    except OSError:
        pass
    return duplicate


def stdin_closed() -> bool:
    stream = sys.stdin
    if stream is None:
        return True
    try:
        return bool(stream.closed)
    except Exception:
        return True


def fatal_stdio(exc: BaseException) -> bool:
    if isinstance(exc, (BrokenPipeError, EOFError, KeyboardInterrupt, SystemExit)):
        return True
    if type(exc).__name__ in {"BrokenResourceError", "ClosedResourceError", "EndOfStream"}:
        return True
    return stdin_closed()


def run_stdio_with_retry(server: str, runner) -> None:
    """Run stdio server. One retry only when the pipe is still open and the failure is not a closed transport."""
    attempt = 0
    while True:
        attempt += 1
        log_line(server, f"stdio start attempt={attempt}")
        try:
            runner()
        except BaseException as exc:
            log_line(server, f"stdio crash attempt={attempt} {type(exc).__name__}: {exc}")
            try:
                with log_path(server).open("a", encoding="utf-8") as handle:
                    handle.write(traceback.format_exc())
            except OSError:
                pass
            if attempt >= 2 or fatal_stdio(exc):
                log_line(server, "stdio stop without retry")
                raise
            log_line(server, "stdio retry once")
            time.sleep(0.4)
            continue
        log_line(server, "stdio exit")
        return
