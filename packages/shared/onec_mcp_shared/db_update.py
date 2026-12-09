"""WORK gate: do not start Enterprise until the database configuration is updated."""

from __future__ import annotations

import json
import os
from datetime import datetime
from pathlib import Path
from typing import Any

from . import env

DB_UPDATE_PHRASE = "Обновление конфигурации базы данных успешно завершено"

# Saved configuration changed. These lines are not a database update.
_CONFIG_SAVED_HINTS = (
    "получен из хранилища",
    "Обновление конфигурации успешно завершено",
    "Обновление конфигурации из хранилища успешно завершено",
    "Загрузка конфигурации успешно завершена",
)


def read_designer_log(path: str | Path) -> str:
    file_path = Path(path)
    if not file_path.is_file():
        return ""
    raw = file_path.read_bytes()
    if raw.startswith(b"\xff\xfe") or raw.startswith(b"\xfe\xff"):
        return raw.decode("utf-16", errors="replace")
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw.decode("utf-8-sig", errors="replace")
    if b"\x00" in raw[:400]:
        return raw.decode("utf-16-le", errors="replace")
    return raw.decode("utf-8", errors="replace")


def log_has_db_update(log_text: str) -> bool:
    text = log_text or ""
    if DB_UPDATE_PHRASE in text:
        return True
    # 8.3.27.1719 ends a real database update with the shorter sentence,
    # after structure processing. That sentence alone is a config accept.
    return (
        "Обработка структуры базы данных" in text
        and "Принятие изменений" in text
        and "Обновление конфигурации успешно завершено" in text
    )


def config_saved_without_db_update(log_text: str) -> bool:
    text = log_text or ""
    if log_has_db_update(text):
        return False
    lowered = text.lower()
    return any(hint.lower() in lowered for hint in _CONFIG_SAVED_HINTS)


def _marker_path() -> Path:
    from .work_gates import _gates_root

    return _gates_root() / "db_update_required.json"


def _ib_key(ib_path: str | Path) -> str:
    return os.path.normcase(os.path.normpath(str(ib_path)))


def _read_markers() -> dict[str, Any]:
    path = _marker_path()
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return data if isinstance(data, dict) else {}


def _write_markers(data: dict[str, Any]) -> None:
    path = _marker_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def db_update_pending(ib_path: str | Path) -> dict[str, Any] | None:
    item = _read_markers().get(_ib_key(ib_path))
    if isinstance(item, dict) and item.get("required"):
        return item
    return None


def mark_db_update_required(
    ib_path: str | Path,
    *,
    reason: str,
    task: str = "",
) -> dict[str, Any]:
    key = _ib_key(ib_path)
    data = _read_markers()
    item = {
        "ib": str(ib_path),
        "required": True,
        "reason": reason,
        "task": task,
        "at": datetime.now().isoformat(timespec="seconds"),
    }
    data[key] = item
    _write_markers(data)
    return item


def clear_db_update_required(ib_path: str | Path, *, log_text: str) -> dict[str, Any]:
    if not log_has_db_update(log_text):
        return {
            "ok": False,
            "cleared": False,
            "pending": db_update_pending(ib_path),
            "error": "Журнал без фразы обновления базы данных.",
        }
    key = _ib_key(ib_path)
    data = _read_markers()
    data.pop(key, None)
    if data:
        _write_markers(data)
    else:
        path = _marker_path()
        if path.is_file():
            path.unlink()
    return {"ok": True, "cleared": True}


def enterprise_start_block(ib_path: str | Path) -> dict[str, Any] | None:
    """Refusal dict when WORK Enterprise must not start. None when start is allowed."""
    work = (env("ONEC_IB_WORK") or "").strip()
    if not work:
        return None
    try:
        same = Path(ib_path).resolve() == Path(work).resolve()
    except OSError:
        same = os.path.normcase(os.path.normpath(str(ib_path))) == os.path.normcase(
            os.path.normpath(work)
        )
    if not same:
        return None
    pending = db_update_pending(ib_path)
    if not pending:
        pending = db_update_pending(work)
    if not pending:
        return None
    return {
        "ok": False,
        "refused": True,
        "pid": None,
        "mode": "ENTERPRISE",
        "ib": str(ib_path),
        "step": "refuse_enterprise_before_db_update",
        "error": (
            "Предприятие на WORK не запускается: конфигурация загружена, "
            "база данных не обновлена."
        ),
        "dbUpdateRequired": pending,
    }
