#!/usr/bin/env python3
"""Run a package MCP server: python scripts/run_server.py dump|load|storage|com|files|review|journal|debug|bsl|platform|ui"""

from __future__ import annotations

import runpy
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PACKAGES = {
    "platform": ROOT / "packages" / "mcp-1c-platform" / "server.py",
    "dump": ROOT / "packages" / "mcp-1c-dump" / "server.py",
    "load": ROOT / "packages" / "mcp-1c-load" / "server.py",
    "storage": ROOT / "packages" / "mcp-1c-storage" / "server.py",
    "com": ROOT / "packages" / "mcp-1c-com" / "server.py",
    "files": ROOT / "packages" / "mcp-1c-files" / "server.py",
    "review": ROOT / "packages" / "mcp-1c-review" / "server.py",
    "journal": ROOT / "packages" / "mcp-1c-journal" / "server.py",
    "debug": ROOT / "packages" / "mcp-1c-debug" / "server.py",
    "bsl": ROOT / "packages" / "mcp-1c-bsl" / "server.py",
    "ui": ROOT / "packages" / "mcp-1c-ui" / "server.py",
}


def main() -> int:
    if len(sys.argv) < 2 or sys.argv[1] not in PACKAGES:
        print("Usage: run_server.py <" + "|".join(PACKAGES) + ">", file=sys.stderr)
        return 2
    server = sys.argv[1]
    path = PACKAGES[server]
    sys.path.insert(0, str(ROOT / "packages" / "shared"))
    # Prefer monorepo .env regardless of process cwd
    try:
        from dotenv import load_dotenv

        load_dotenv(ROOT / ".env", override=False)
    except Exception:
        pass
    from onec_mcp_shared.stdio_guard import log_line, note_duplicate

    note_duplicate(server)
    log_line(server, "wrapper start")
    try:
        runpy.run_path(str(path), run_name="__main__")
    except SystemExit as exc:
        code = exc.code if isinstance(exc.code, int) else 1
        log_line(server, f"wrapper exit code={code}")
        raise
    except Exception as exc:
        log_line(server, f"wrapper crash {type(exc).__name__}: {exc}")
        raise
    log_line(server, "wrapper exit code=0")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
