"""WORK gate: do not start Enterprise until the database configuration is updated."""

from __future__ import annotations

import json
import os
import re
from datetime import datetime, timedelta, timezone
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
    now = datetime.now().isoformat(timespec="seconds")
    previous = data.get(key) if isinstance(data.get(key), dict) else None
    since = now
    if previous and previous.get("required"):
        since = str(previous.get("since") or previous.get("at") or now)
    item = {
        "ib": str(ib_path),
        "required": True,
        "reason": reason,
        "task": task or (str(previous.get("task") or "") if previous else ""),
        "at": now,
        "since": since,
    }
    data[key] = item
    _write_markers(data)
    return item


_EVENT_LINE = re.compile(
    r"\{(\d{14}),N,\s*\{[^}]+\},(?:\d+,){4}(\d+),I,",
    re.MULTILINE,
)
_LOAD_DIR = re.compile(r"^\d{8}T\d{6}Z$")


def _read_text_guess(path: Path) -> str:
    raw = path.read_bytes()
    if raw.startswith(b"\xff\xfe") or raw.startswith(b"\xfe\xff"):
        return raw.decode("utf-16", errors="replace")
    if raw.startswith(b"\xef\xbb\xbf"):
        return raw.decode("utf-8-sig", errors="replace")
    for encoding in ("utf-8", "cp1251"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace")


def db_config_update_event_id(ib_path: str | Path) -> str | None:
    lgf = Path(ib_path) / "1Cv8Log" / "1Cv8.lgf"
    if not lgf.is_file():
        return None
    text = _read_text_guess(lgf)
    match = re.search(r'_\$InfoBase\$_\.DBConfigUpdate",(\d+)', text)
    return match.group(1) if match else None


def last_db_config_update_at(ib_path: str | Path) -> datetime | None:
    """Latest `_$InfoBase$_.DBConfigUpdate` timestamp from the IB registration log."""
    event_id = db_config_update_event_id(ib_path)
    if not event_id:
        return None
    log_dir = Path(ib_path) / "1Cv8Log"
    if not log_dir.is_dir():
        return None
    latest: datetime | None = None
    for log_file in sorted(log_dir.glob("*.lgp"), reverse=True):
        try:
            text = _read_text_guess(log_file)
        except OSError:
            continue
        for stamp, found_id in _EVENT_LINE.findall(text):
            if found_id != event_id:
                continue
            try:
                when = datetime.strptime(stamp, "%Y%m%d%H%M%S")
            except ValueError:
                continue
            if latest is None or when > latest:
                latest = when
        if latest is not None:
            return latest
    return latest


_EXT_HASH = re.compile(r'\{"S","([0-9a-f]{40})"\}')


def db_config_extension_update_event_id(ib_path: str | Path) -> str | None:
    lgf = Path(ib_path) / "1Cv8Log" / "1Cv8.lgf"
    if not lgf.is_file():
        return None
    text = _read_text_guess(lgf)
    match = re.search(r'_\$InfoBase\$_\.DBConfigExtensionUpdate",(\d+)', text)
    return match.group(1) if match else None


def extension_hash_events(
    ib_path: str | Path,
    extension_name: str,
) -> list[tuple[datetime, str]]:
    """`(timestamp, hash)` of `DBConfigExtensionUpdate` for one extension."""
    event_id = db_config_extension_update_event_id(ib_path)
    name = (extension_name or "").strip()
    if not event_id or not name:
        return []
    log_dir = Path(ib_path) / "1Cv8Log"
    if not log_dir.is_dir():
        return []
    found: list[tuple[datetime, str]] = []
    needle = '{"S","' + name + '"}'
    for log_file in sorted(log_dir.glob("*.lgp")):
        try:
            text = _read_text_guess(log_file)
        except OSError:
            continue
        for match in _EVENT_LINE.finditer(text):
            stamp, found_id = match.group(1), match.group(2)
            if found_id != event_id:
                continue
            chunk = text[match.start() : match.start() + 1200]
            if needle not in chunk:
                continue
            hashed = _EXT_HASH.search(chunk)
            if not hashed:
                continue
            try:
                when = datetime.strptime(stamp, "%Y%m%d%H%M%S")
            except ValueError:
                continue
            found.append((when, hashed.group(1)))
    found.sort(key=lambda item: item[0])
    return found


def extension_db_updated_after_pending(
    ib_path: str | Path,
    pending: dict[str, Any] | None,
    extension_name: str,
    *,
    exit_code: int,
) -> bool:
    """True when the extension database hash changed after the load.

    8.3.27 writes only a BOM for `/UpdateDBCfg -Extension` of a BSL-only
    change. Main-config `DBConfigUpdate` does not fire. Require exit 0 and a
    new `DBConfigExtensionUpdate` hash at or after the load that set the mark.
    """
    if exit_code != 0 or not pending:
        return False
    since = pending_update_since(pending)
    if since is None:
        return False
    events = extension_hash_events(ib_path, extension_name)
    if not events:
        return False
    before = ""
    after = ""
    for when, hashed in events:
        if when + timedelta(seconds=2) < since:
            before = hashed
        else:
            after = hashed
    return bool(after) and after != before


def latest_load_receipt_extension() -> str | None:
    """Extension name of the newest WORK load receipt, if that load was an extension."""
    from .work_gates import _gates_root

    root = _gates_root() / "work_integrity"
    if not root.is_dir():
        return None
    newest: tuple[float, str] | None = None
    for path in root.glob("load_work__*.json"):
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(data, dict):
            continue
        ext = data.get("extension")
        if not isinstance(ext, str) or not ext.strip() or ext.strip() in {"__main", "false"}:
            continue
        try:
            stamp = float(data.get("ts") or path.stat().st_mtime)
        except (TypeError, ValueError, OSError):
            continue
        if newest is None or stamp > newest[0]:
            newest = (stamp, ext.strip())
    return newest[1] if newest else None


def latest_verified_load_at() -> datetime | None:
    """Local time of the newest WORK load that wrote post-load-snapshot."""
    root = Path(env("DUMP_TMP_ROOT", "") or "")
    if not root.is_dir():
        return None
    latest: datetime | None = None
    for child in root.iterdir():
        if not child.is_dir() or not _LOAD_DIR.match(child.name):
            continue
        if not (child / "post-load-snapshot").is_dir():
            continue
        try:
            stamp = datetime.strptime(child.name, "%Y%m%dT%H%M%SZ").replace(
                tzinfo=timezone.utc
            )
        except ValueError:
            continue
        local = stamp.astimezone().replace(tzinfo=None)
        if latest is None or local > latest:
            latest = local
    return latest


def pending_update_since(pending: dict[str, Any] | None) -> datetime | None:
    if not pending:
        return None
    raw = str(pending.get("since") or "").strip()
    if raw:
        try:
            return datetime.fromisoformat(raw)
        except ValueError:
            pass
    if str(pending.get("reason") or "") == "update_db_cfg":
        load_at = latest_verified_load_at()
        if load_at is not None:
            return load_at
    raw_at = str(pending.get("at") or "").strip()
    if not raw_at:
        return None
    try:
        return datetime.fromisoformat(raw_at)
    except ValueError:
        return None


def db_already_updated_after_pending(
    ib_path: str | Path,
    pending: dict[str, Any] | None,
    *,
    exit_code: int,
) -> bool:
    """True when UpdateDBCfg wrote no log because the DB already matches.

    Empty designer.out alone is not success (6568). Require exit 0 and a
    registration-log DBConfigUpdate at or after the load that set the mark.
    """
    if exit_code != 0 or not pending:
        return False
    last = last_db_config_update_at(ib_path)
    since = pending_update_since(pending)
    if last is None or since is None:
        return False
    # Designer and the marker can disagree by a couple of seconds.
    return last + timedelta(seconds=2) >= since


def clear_db_update_required(
    ib_path: str | Path,
    *,
    log_text: str = "",
    confirmed: bool = False,
) -> dict[str, Any]:
    if not confirmed and not log_has_db_update(log_text):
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
