import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "packages" / "shared"))

from onec_mcp_shared.db_update import (
    DB_UPDATE_PHRASE,
    clear_db_update_required,
    config_saved_without_db_update,
    db_already_updated_after_pending,
    db_update_pending,
    extension_db_updated_after_pending,
    last_db_config_update_at,
    log_has_db_update,
    mark_db_update_required,
    read_designer_log,
)


def test_phrase_is_not_config_accept_only():
    config_only = "Обновление конфигурации успешно завершено"
    assert not log_has_db_update(config_only)
    assert config_saved_without_db_update(config_only)
    assert log_has_db_update(DB_UPDATE_PHRASE)
    assert not config_saved_without_db_update(DB_UPDATE_PHRASE)
    assert not log_has_db_update("")
    assert not log_has_db_update("\ufeff")
    structure = (
        "Обработка структуры базы данных...\n"
        "Принятие изменений...\n"
        "Обновление конфигурации успешно завершено\n"
    )
    assert log_has_db_update(structure)
    assert not config_saved_without_db_update(structure)
    storage = "Обновление конфигурации из хранилища успешно завершено"
    assert not log_has_db_update(storage)


def _use_gates(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("MCP_GATES_ROOT", str(tmp_path / "gates"))


def test_marker_blocks_until_phrase(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    _use_gates(monkeypatch, tmp_path)
    ib = tmp_path / "InfoBase3"
    ib.mkdir()
    assert db_update_pending(ib) is None
    mark_db_update_required(ib, reason="load_objects", task="6647")
    pending = db_update_pending(ib)
    assert pending is not None
    assert pending["task"] == "6647"
    refused = clear_db_update_required(ib, log_text="Обновление конфигурации успешно завершено")
    assert refused["cleared"] is False
    assert db_update_pending(ib) is not None
    cleared = clear_db_update_required(ib, log_text=DB_UPDATE_PHRASE)
    assert cleared["cleared"] is True
    assert db_update_pending(ib) is None


def test_read_utf16_log(tmp_path: Path):
    log = tmp_path / "designer.out"
    log.write_bytes(DB_UPDATE_PHRASE.encode("utf-16"))
    assert log_has_db_update(read_designer_log(log))


def test_enterprise_refused_while_marker_set(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from onec_mcp_shared import session as sess

    ib = tmp_path / "InfoBase3"
    ib.mkdir()
    _use_gates(monkeypatch, tmp_path)
    monkeypatch.setenv("ONEC_IB_WORK", str(ib))
    mark_db_update_required(ib, reason="load_objects", task="6647")
    popped: list[list[str]] = []
    monkeypatch.setattr(sess.subprocess, "Popen", lambda argv, **_k: popped.append(argv))
    blocked = sess.start_ib_session(ib, mode="enterprise")
    assert blocked["refused"] is True
    assert blocked["step"] == "refuse_enterprise_before_db_update"
    assert popped == []
    clear_db_update_required(ib, log_text=DB_UPDATE_PHRASE)
    monkeypatch.setenv("ONEC_BIN", str(tmp_path / "1cv8.exe"))
    monkeypatch.setattr(sess, "auth_for_ib_path", lambda _ib: ("user", ""))
    monkeypatch.setattr(sess, "ib_name_for_path", lambda _ib: None)

    class _Proc:
        pid = 5

    monkeypatch.setattr(sess.subprocess, "Popen", lambda argv, **_k: popped.append(argv) or _Proc())
    started = sess.start_ib_session(ib, mode="enterprise", like_starter=False)
    assert started["pid"] == 5
    assert popped and popped[-1][1] == "ENTERPRISE"


def test_reopen_does_not_wait_when_enterprise_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    from onec_mcp_shared import session as sess

    ib = tmp_path / "InfoBase3"
    ib.mkdir()
    _use_gates(monkeypatch, tmp_path)
    monkeypatch.setenv("ONEC_IB_WORK", str(ib))
    mark_db_update_required(ib, reason="load_objects", task="6647")
    monkeypatch.setattr(
        sess,
        "find_ib_processes",
        lambda _ib: [sess.IbProcess(pid=1, kind="enterprise", cmdline="x")],
    )
    monkeypatch.setattr(sess, "close_ib_sessions", lambda _ib, force=False: [{"pid": 1}])
    monkeypatch.setattr(sess, "_wait_designer_ready", lambda *_a, **_k: (_ for _ in ()).throw(AssertionError("wait")))
    _result, meta = sess._with_managed_session_body(
        ib,
        lambda: "ok",
        force_close=True,
        reopen=True,
        restart_even_on_fail=False,
        attach_storage=False,
        meta={"ib": str(ib), "reopen": True},
    )
    assert meta["enterpriseRefused"] is True
    assert meta["started"][0]["refused"] is True
    assert meta["reopenReady"]["skipped"]


def _write_ib_log(ib: Path, event_id: int, stamp: str) -> None:
    log_dir = ib / "1Cv8Log"
    log_dir.mkdir(parents=True, exist_ok=True)
    (log_dir / "1Cv8.lgf").write_text(
        '{4,"_$InfoBase$_.DBConfigUpdate",' + str(event_id) + "}\n",
        encoding="utf-8",
    )
    (log_dir / "20261221000000.lgp").write_text(
        "{" + stamp + ",N,\n{0,0},2,1,1,1," + str(event_id) + ',I,"",0,\n',
        encoding="utf-8",
    )


def test_mark_keeps_since_across_update_retries(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    _use_gates(monkeypatch, tmp_path)
    ib = tmp_path / "InfoBase3"
    ib.mkdir()
    first = mark_db_update_required(ib, reason="load_objects", task="6896")
    second = mark_db_update_required(ib, reason="update_db_cfg", task="")
    assert second["since"] == first["since"]
    assert second["task"] == "6896"


def test_empty_log_noop_requires_registration_update(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    _use_gates(monkeypatch, tmp_path)
    ib = tmp_path / "InfoBase3"
    ib.mkdir()
    pending = mark_db_update_required(ib, reason="load_objects", task="6896")
    pending["since"] = "2026-12-25T11:05:00"
    pending["at"] = "2026-12-25T11:05:00"
    assert last_db_config_update_at(ib) is None
    assert not db_already_updated_after_pending(ib, pending, exit_code=0)
    _write_ib_log(ib, 9, "20261225110400")
    assert not db_already_updated_after_pending(ib, pending, exit_code=0)
    _write_ib_log(ib, 9, "20261225111032")
    assert db_already_updated_after_pending(ib, pending, exit_code=0)
    assert not db_already_updated_after_pending(ib, pending, exit_code=1)
    cleared = clear_db_update_required(ib, confirmed=True)
    assert cleared["cleared"] is True


def _write_ext_log(ib: Path, stamp: str, hashed: str) -> None:
    log_dir = ib / "1Cv8Log"
    log_dir.mkdir(parents=True, exist_ok=True)
    (log_dir / "1Cv8.lgf").write_text(
        '{4,"_$InfoBase$_.DBConfigExtensionUpdate",12}\n',
        encoding="utf-8",
    )
    (log_dir / "20261221000000.lgp").write_text(
        "{"
        + stamp
        + ",N,\n{0,0},2,1,1,1,12,I,\"\",0,\n"
        + '{"P",\n{\n{"S","Эстет_Доработки"},\n{"S",""},\n{"S",""},\n'
        + '{"S","79897a94-c23a-11ec-9c02-409f38fa3757"},\n{"S","'
        + hashed
        + '"}\n}\n},\n',
        encoding="utf-8",
    )


def test_extension_hash_change_after_load(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    _use_gates(monkeypatch, tmp_path)
    ib = tmp_path / "InfoBase3"
    ib.mkdir()
    pending = mark_db_update_required(ib, reason="load_objects", task="6740")
    pending["since"] = "2026-12-25T16:57:20"
    pending["at"] = "2026-12-25T16:57:20"
    old = "511c9b6b118ce8b6fa565dc91fe08bd2f75fecdf"
    new = "557b6756a17fa0a045d41079705a42e0160a8c2b"
    _write_ext_log(ib, "20261225131524", old)
    assert not extension_db_updated_after_pending(
        ib, pending, "Эстет_Доработки", exit_code=0
    )
    log_dir = ib / "1Cv8Log"
    previous = (log_dir / "20261221000000.lgp").read_text(encoding="utf-8")
    (log_dir / "20261221000000.lgp").write_text(
        previous
        + "{20261225170249,N,\n{0,0},2,1,1,1,12,I,\"\",0,\n"
        + '{"P",\n{\n{"S","Эстет_Доработки"},\n{"S",""},\n{"S",""},\n'
        + '{"S","79897a94-c23a-11ec-9c02-409f38fa3757"},\n{"S","'
        + new
        + '"}\n}\n},\n',
        encoding="utf-8",
    )
    assert extension_db_updated_after_pending(
        ib, pending, "Эстет_Доработки", exit_code=0
    )
    assert not extension_db_updated_after_pending(
        ib, pending, "Эстет_Доработки", exit_code=1
    )
