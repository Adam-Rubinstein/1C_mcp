"""Shared utilities for 1C MCP toolkit packages."""

from __future__ import annotations

import json
import os
import re
import secrets
import subprocess
import tempfile
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath
from typing import Any

from dotenv import load_dotenv

TYPE_MAP_RU_TO_EN = {
    "Документ": "Document",
    "Справочник": "Catalog",
    "ОбщийМодуль": "CommonModule",
    "РегистрСведений": "InformationRegister",
    "РегистрНакопления": "AccumulationRegister",
    "Обработка": "DataProcessor",
    "Отчет": "Report",
    "Перечисление": "Enum",
    "ПланВидовХарактеристик": "ChartOfCharacteristicTypes",
    "БизнесПроцесс": "BusinessProcess",
    "Задача": "Task",
    "Константа": "Constant",
    "Роль": "Role",
    "Подсистема": "Subsystem",
    "РегистрБухгалтерии": "AccountingRegister",
    "РегистрРасчета": "CalculationRegister",
    "ПланСчетов": "ChartOfAccounts",
    "ПланОбмена": "ExchangePlan",
    "ПланВидовРасчета": "ChartOfCalculationTypes",
    "ХранилищеНастроек": "SettingsStorage",
    "ОбщаяФорма": "CommonForm",
    "ОбщаяКоманда": "CommonCommand",
    "ОбщийМакет": "CommonTemplate",
    "ОбщаяКартинка": "CommonPicture",
    "ОпределяемыйТип": "DefinedType",
    "ФункциональнаяОпция": "FunctionalOption",
    "ПараметрСеанса": "SessionParameter",
    "КритерийОтбора": "FilterCriterion",
    "HTTPСервис": "HTTPService",
    "WebСервис": "WebService",
    "WSСсылка": "WSReference",
    "ЭлементСтиля": "StyleItem",
    "Стиль": "Style",
    "Язык": "Language",
    "Интерфейс": "Interface",
    "XDTOПакет": "XDTOPackage",
    "ВнешнийИсточникДанных": "ExternalDataSource",
}

STORAGE_HINTS = (
    "не захвачен",
    "захвачен другим",
    "не удалось захватить",
    "object is locked",
    "locked by",
    "требуется захват",
)

STORAGE_GET_HINTS = (
    "требуется получение",
    "получение объектов",
    "операция с хранилищем конфигурации отменена",
)

STORAGE_OFFLINE_HINTS = (
    "хранилище не установлено",
    "соединение с хранилищем конфигурации не установлено",
    "соединение с хранилищем не установлено",
)

STORAGE_ACCESS_HINTS = (
    "не удалось заблокировать таблицу",
    "ошибка совместного доступа к хранилищу",
)


def load_env_files(*paths: str | Path) -> None:
    for p in paths:
        path = Path(p)
        if path.is_file():
            load_dotenv(path, override=False)
    # also default .env in cwd
    load_dotenv(override=False)


def env(name: str, default: str | None = None) -> str | None:
    value = os.environ.get(name)
    if value is None or value == "":
        return default
    return value


def require_env(name: str) -> str:
    value = env(name)
    if not value:
        raise ValueError(f"Missing required env: {name}")
    return value


def normalize_object_name(name: str) -> str:
    name = name.strip()
    if not name:
        return name
    if "." not in name:
        return name
    prefix, rest = name.split(".", 1)
    mapped = TYPE_MAP_RU_TO_EN.get(prefix, prefix)
    return f"{mapped}.{rest}"


def redact_cmd(argv: list[str]) -> list[str]:
    out: list[str] = []
    skip_next = False
    secret_flags = {"/P", "-P", "/ConfigurationRepositoryP"}
    for i, arg in enumerate(argv):
        if skip_next:
            skip_next = False
            out.append("***")
            continue
        if arg in secret_flags:
            out.append(arg)
            skip_next = True
            continue
        if arg.startswith("/P") and len(arg) > 2:
            out.append("/P***")
            continue
        out.append(arg)
    return out


@dataclass
class DesignerResult:
    exit_code: int
    log_path: str
    log_tail: str
    command: list[str]
    dump_dir: str | None = None
    dumped_paths: list[str] = field(default_factory=list)
    objects_to_capture: list[str] = field(default_factory=list)
    objects_to_get: list[str] = field(default_factory=list)
    storage_error: bool = False
    storage_offline: bool = False
    storage_access_error: bool = False
    designer_busy: bool = False

    def to_dict(self) -> dict[str, Any]:
        data = {
            "exitCode": self.exit_code,
            "logPath": self.log_path,
            "logTail": self.log_tail,
            "command": self.command,
            "dumpDir": self.dump_dir,
            "dumpedPaths": self.dumped_paths,
            "objectsToCapture": self.objects_to_capture,
            "objectsToGet": self.objects_to_get,
            "storageError": self.storage_error,
            "storageOffline": self.storage_offline,
            "storageAccessError": self.storage_access_error,
            "ok": self.exit_code == 0
            and not self.storage_error
            and not self.storage_offline
            and not self.storage_access_error
            and not self.designer_busy,
        }
        if self.designer_busy:
            data["ok"] = False
            data["step"] = "work_designer_busy"
            data["hint"] = "Wait for work_designer.lock; do not taskkill /IM 1cv8.exe."
        return data


def _match_objects_in_log(log_text: str, objects: list[str]) -> list[str]:
    found: list[str] = []
    for obj in objects:
        short = obj.split(".")[-1]
        if obj in log_text or short in log_text:
            found.append(obj)
    if not found:
        found = list(objects)
    seen: set[str] = set()
    uniq: list[str] = []
    for o in found:
        if o not in seen:
            seen.add(o)
            uniq.append(o)
    return uniq


def is_storage_offline(log_text: str) -> bool:
    low = log_text.lower()
    return any(h in low for h in STORAGE_OFFLINE_HINTS)


def is_storage_access_error(log_text: str) -> bool:
    low = log_text.lower()
    return any(h in low for h in STORAGE_ACCESS_HINTS)


def parse_storage_get_required(log_text: str, objects: list[str]) -> tuple[bool, list[str]]:
    low = log_text.lower()
    if not any(h in low for h in STORAGE_GET_HINTS):
        return False, []
    return True, _match_objects_in_log(log_text, objects)


def parse_storage_errors(log_text: str, objects: list[str]) -> tuple[bool, list[str]]:
    """Lock/capture phrases only — offline is handled separately (ok on DEV dump)."""
    low = log_text.lower()
    if not any(h in low for h in STORAGE_HINTS):
        return False, []
    return True, _match_objects_in_log(log_text, objects)


def is_work_target(target: str) -> bool:
    return (target or "dev").strip().lower() in ("work", "prod", "base3")


def require_storage_path() -> str:
    path = (env("ONEC_STORAGE_PATH") or "").strip()
    if not path:
        raise ValueError(
            "ONEC_STORAGE_PATH is required for configuration repository operations. "
            "Set path like \\\\server\\share\\repo in .env / mcp.json."
        )
    return path


def list_dumped_paths(dump_dir: Path) -> list[str]:
    if not dump_dir.is_dir():
        return []
    paths: list[str] = []
    for p in dump_dir.rglob("*"):
        if p.is_file():
            paths.append(str(p.relative_to(dump_dir)).replace("\\", "/"))
    return sorted(paths)


def resolve_ib(target: str = "dev") -> str:
    """Resolve file IB path for target: dev (sandbox) or work (with storage)."""
    t = (target or "dev").strip().lower()
    if t in ("dev", "develop", "sandbox", "base2"):
        path = env("ONEC_IB_DEV") or env("ONEC_IB")
        label = "ONEC_IB_DEV / ONEC_IB"
    elif t in ("work", "prod", "base3"):
        path = env("ONEC_IB_WORK")
        label = "ONEC_IB_WORK"
    else:
        raise ValueError(f"Unknown IB target: {target!r} (use 'dev' or 'work')")
    if not path:
        raise ValueError(f"Set {label} for target={t}")
    return path


def resolve_ib_auth(target: str = "dev") -> tuple[str, str]:
    """
    Per-IB credentials.

    WORK: ONEC_USER_WORK / ONEC_PASSWORD_WORK (fallback ONEC_USER / ONEC_PASSWORD)
    DEV:  ONEC_USER_DEV / ONEC_PASSWORD_DEV (fallback ONEC_USER / ONEC_PASSWORD)
    """
    t = (target or "dev").strip().lower()
    if t in ("work", "prod", "base3"):
        user = env("ONEC_USER_WORK") or env("ONEC_USER", "") or ""
        password = env("ONEC_PASSWORD_WORK")
        if password is None:
            password = env("ONEC_PASSWORD", "") or ""
    else:
        user = env("ONEC_USER_DEV") or env("ONEC_USER", "") or ""
        password = env("ONEC_PASSWORD_DEV")
        if password is None:
            password = env("ONEC_PASSWORD", "") or ""
    return user, password or ""


def auth_for_ib_path(ib_path: str | Path) -> tuple[str, str]:
    """Pick WORK vs DEV credentials by comparing resolved IB paths."""
    needle = str(Path(ib_path).resolve()).lower().replace("/", "\\")
    work = env("ONEC_IB_WORK") or ""
    if work and str(Path(work).resolve()).lower().replace("/", "\\") == needle:
        return resolve_ib_auth("work")
    return resolve_ib_auth("dev")


def build_ib_args(target: str = "dev", *, prefer_ib_name: bool = False) -> list[str]:
    """Build /F, /IBName or /S auth args. File IB prefers ONEC_IB_DEV/WORK; server uses ONEC_SERVER+ONEC_REF.

    prefer_ib_name=True (WORK + storage): open via list title so configuration
    repository binding on the IB is restored — do not pair with
    /ConfigurationRepository* (second auth → «Ошибка аутентификации»).
    """
    user, password = resolve_ib_auth(target)
    args: list[str] = []
    # Prefer explicit file targets
    try:
        ib = resolve_ib(target)
        if prefer_ib_name:
            from onec_mcp_shared.session import ib_name_for_path

            ib_name = ib_name_for_path(ib)
            if ib_name:
                args.extend(["/IBName", ib_name])
            else:
                args.extend(["/F", ib])
        else:
            args.extend(["/F", ib])
    except ValueError:
        server = env("ONEC_SERVER")
        ref = env("ONEC_REF")
        if server and ref:
            args.extend(["/S", f"{server}\\{ref}"])
        else:
            raise
    if user:
        args.extend(["/N", user])
    args.extend(["/P", password])
    return args


def parent_configuration_blob(relative: str) -> bool:
    """True for Ext/ParentConfigurations/*.cf written by an extension dump.

    That file is the whole parent configuration, not project source.
    """
    rel = relative.replace("\\", "/")
    return "ParentConfigurations" in PurePosixPath(rel).parts and rel.lower().endswith(".cf")


def _dump_config_output_dir(args: list[str]) -> Path | None:
    try:
        index = args.index("/DumpConfigToFiles")
    except ValueError:
        return None
    if index + 1 >= len(args):
        return None
    value = args[index + 1]
    if not value or value.startswith("-") or value.startswith("/"):
        return None
    return Path(value)


def discard_parent_configuration_blobs(root: Path) -> list[str]:
    """Delete extension parent-configuration binaries under a dump directory."""
    removed: list[str] = []
    if not root.is_dir():
        return removed
    blobs = [
        path
        for path in root.rglob("*")
        if path.is_file() and parent_configuration_blob(path.relative_to(root).as_posix())
    ]
    parents = [path.parent for path in blobs]
    for path in blobs:
        rel = path.relative_to(root).as_posix()
        try:
            path.unlink()
        except OSError:
            continue
        removed.append(rel)
    for directory in sorted(set(parents), key=lambda item: len(item.parts), reverse=True):
        try:
            directory.rmdir()
        except OSError:
            pass
    return removed


def run_designer(
    dump_or_load_args: list[str],
    *,
    work_dir: Path | None = None,
    objects: list[str] | None = None,
    timeout_sec: int = 3600,
    target: str = "dev",
    attach_storage: bool | None = None,
    extension_storage: bool = False,
    prefer_ib_name: bool | None = None,
) -> DesignerResult:
    """
    Run Designer batch.

    attach_storage:
      None — attach when ONEC_STORAGE_PATH set AND target=work
      True — require storage for this run
      False — never attach

    Headless WORK batch uses /F + /ConfigurationRepositoryF/N (and /P only if
    password non-empty). Interactive reopen uses /IBName without CLI re-auth
    (see session.start_ib_session). extension_storage → ONEC_STORAGE_PATH_CFE.
    """
    from onec_mcp_shared.session import storage_cli_args
    from onec_mcp_shared.work_gates import DesignerBusy, designer_busy_payload, designer_mutex

    onec_bin = require_env("ONEC_BIN")
    work = work_dir or Path(tempfile.mkdtemp(prefix="1c-mcp-"))
    work.mkdir(parents=True, exist_ok=True)
    log_path = work / "designer.out"
    storage_args: list[str] = []
    do_attach = attach_storage
    if do_attach is None:
        do_attach = is_work_target(target) and bool((env("ONEC_STORAGE_PATH") or "").strip())
    if do_attach:
        require_storage_path()
        storage_args = storage_cli_args(extension=extension_storage)
        if not storage_args:
            raise ValueError("attach_storage requested but ONEC_STORAGE_PATH is empty")
    use_ib_name = prefer_ib_name
    if use_ib_name is None:
        # WORK batch load: /IBName + IB-bound storage (no CLI re-auth). /F often fails
        # «база уже открыта» on file IB when Configurator uses /IBName"Title".
        use_ib_name = is_work_target(target) and not do_attach
    argv = [
        onec_bin,
        "DESIGNER",
        *build_ib_args(target=target, prefer_ib_name=use_ib_name),
        *storage_args,
        "/DisableStartupDialogs",
        "/Out",
        str(log_path),
        *dump_or_load_args,
    ]
    dump_output = _dump_config_output_dir(dump_or_load_args)
    try:
        try:
            with designer_mutex(target, tool="run_designer"):
                proc = subprocess.run(
                    argv,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=timeout_sec,
                )
        except DesignerBusy as exc:
            payload = exc.payload
            return DesignerResult(
                exit_code=1,
                log_path=str(log_path),
                log_tail=str(payload.get("error") or ""),
                command=redact_cmd(argv),
                designer_busy=True,
            )
        except subprocess.TimeoutExpired:
            tail = ""
            if log_path.is_file():
                tail = "\n".join(
                    log_path.read_text(encoding="utf-8", errors="replace").splitlines()[-80:]
                )
            return DesignerResult(
                exit_code=1,
                log_path=str(log_path),
                log_tail=(tail + "\nDesigner timed out").strip(),
                command=redact_cmd(argv),
            )
        log_text = ""
        if log_path.is_file():
            log_text = log_path.read_text(encoding="utf-8", errors="replace")
        if proc.stdout:
            log_text += "\n" + proc.stdout
        if proc.stderr:
            log_text += "\n" + proc.stderr
        tail = "\n".join(log_text.splitlines()[-80:])
        objs = objects or []
        storage_error, to_capture = parse_storage_errors(log_text, objs)
        get_needed, to_get = parse_storage_get_required(log_text, objs)
        offline = is_storage_offline(log_text)
        access_err = is_storage_access_error(log_text)
        if get_needed or access_err:
            storage_error = True
            if get_needed and not to_capture:
                to_capture = []
        exit_code = proc.returncode
        if (storage_error or offline or access_err or get_needed) and exit_code == 0:
            exit_code = 1
        ib = None
        try:
            ib = resolve_ib(target)
        except Exception:
            ib = None
        busy = designer_busy_payload(log_text=log_text, exit_code=exit_code, ib=ib)
        return DesignerResult(
            exit_code=exit_code,
            log_path=str(log_path),
            log_tail=tail,
            command=redact_cmd(argv),
            objects_to_capture=to_capture,
            objects_to_get=to_get,
            storage_error=storage_error or get_needed or access_err,
            storage_offline=offline,
            storage_access_error=access_err,
            designer_busy=bool(busy),
        )
    finally:
        if dump_output is not None and extension_storage:
            discard_parent_configuration_blobs(dump_output)


TYPE_TO_FOLDER = {
    "Document": "Documents",
    "Catalog": "Catalogs",
    "CommonModule": "CommonModules",
    "InformationRegister": "InformationRegisters",
    "AccumulationRegister": "AccumulationRegisters",
    "DataProcessor": "DataProcessors",
    "Report": "Reports",
    "Enum": "Enums",
    "ChartOfCharacteristicTypes": "ChartsOfCharacteristicTypes",
    "BusinessProcess": "BusinessProcesses",
    "Task": "Tasks",
    "Constant": "Constants",
    "Role": "Roles",
    "Subsystem": "Subsystems",
    "AccountingRegister": "AccountingRegisters",
    "CalculationRegister": "CalculationRegisters",
    "ChartOfAccounts": "ChartsOfAccounts",
    "ExchangePlan": "ExchangePlans",
    "ChartOfCalculationTypes": "ChartsOfCalculationTypes",
    "CommonForm": "CommonForms",
    "CommonCommand": "CommonCommands",
    "CommonTemplate": "CommonTemplates",
    "CommonPicture": "CommonPictures",
    "DefinedType": "DefinedTypes",
    "FunctionalOption": "FunctionalOptions",
    "SessionParameter": "SessionParameters",
    "FilterCriterion": "FilterCriteria",
    "HTTPService": "HTTPServices",
    "WebService": "WebServices",
    "WSReference": "WSReferences",
    "XDTOPackage": "XDTOPackages",
}


# Nested metadata under an object (load hierarchical paths)
_CHILD_KIND_FOLDER = {
    "Form": "Forms",
    "Форма": "Forms",
    "Command": "Commands",
    "Команда": "Commands",
    "Template": "Templates",
    "Макет": "Templates",
}


def object_to_list_entry(name: str, *, for_load: bool = False) -> str:
    """Metadata name for dump listFile; hierarchical relative path for load listFile."""
    canon = normalize_object_name(name)
    low = canon.lower().replace("\\", "/")
    if for_load and low in ("configuration", "конфигурация", "configuration.xml"):
        return "Configuration.xml"
    if not for_load or "." not in canon:
        return canon
    parts = canon.split(".")
    kind = parts[0]
    folder = TYPE_TO_FOLDER.get(kind, kind + "s")
    # Document.X.Form.Y → Documents/X/Forms/Y.xml
    if len(parts) >= 4 and parts[2] in _CHILD_KIND_FOLDER:
        obj_name = parts[1]
        child_folder = _CHILD_KIND_FOLDER[parts[2]]
        child_name = ".".join(parts[3:])
        return f"{folder}/{obj_name}/{child_folder}/{child_name}.xml"
    obj = ".".join(parts[1:])
    return f"{folder}/{obj}.xml"


def write_list_file(objects: list[str], path: Path, *, for_load: bool = False) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    lines = [object_to_list_entry(o, for_load=for_load) for o in objects if o.strip()]
    # UTF-8 with BOM helps Designer on Windows with Cyrillic
    path.write_text("\n".join(lines) + "\n", encoding="utf-8-sig")
    return path


def write_storage_objects_file(
    objects: list[str],
    path: Path,
    *,
    include_child_objects: bool = True,
) -> Path:
    """XML object list for /ConfigurationRepository* -Objects (not dump listFile).

    Format: https://kb.1ci.com/ … Object list file — <Objects><Object fullName=…/>.
    Plain-text Document.X is rejected («Document is empty» XML parse error).
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    child = "true" if include_child_objects else "false"
    parts = [
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<Objects xmlns="http://v8.1c.ru/8.3/config/objects" version="1.0">',
    ]
    for raw in objects:
        name = normalize_object_name(raw.strip())
        if not name:
            continue
        low = name.lower().replace("\\", "/")
        if low in ("configuration", "конфигурация", "configuration.xml"):
            parts.append(f'\t<Configuration includeChildObjects="{child}"/>')
        else:
            # Escape XML attribute quotes in names (none expected in metadata names)
            safe = name.replace("&", "&amp;").replace('"', "&quot;")
            parts.append(
                f'\t<Object fullName="{safe}" includeChildObjects="{child}"/>'
            )
    parts.append("</Objects>")
    path.write_text("\n".join(parts) + "\n", encoding="utf-8")
    return path


def merge_copy(src_dir: Path, dest_dir: Path) -> dict[str, Any]:
    overwrite: list[str] = []
    created: list[str] = []
    for src in src_dir.rglob("*"):
        if not src.is_file():
            continue
        rel = src.relative_to(src_dir)
        if parent_configuration_blob(rel.as_posix()):
            continue
        dst = dest_dir / rel
        if dst.exists():
            overwrite.append(str(rel).replace("\\", "/"))
        else:
            created.append(str(rel).replace("\\", "/"))
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_bytes(src.read_bytes())
    return {"overwrite": overwrite, "created": created}


def json_result(data: Any) -> str:
    return json.dumps(data, ensure_ascii=False, indent=2)


def generate_token() -> str:
    return secrets.token_urlsafe(32)


def now_stamp() -> str:
    return datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
