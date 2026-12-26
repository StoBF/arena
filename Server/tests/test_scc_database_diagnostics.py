"""Managed START database failures. No network, database or credentials required."""
import hashlib
import io
import json
from pathlib import Path
import sys
from types import SimpleNamespace
from unittest.mock import patch

import psycopg2
import pytest
from sqlalchemy.engine import URL
from sqlalchemy.exc import OperationalError

from app.services import control_center_prepare as prepare

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "ARENA_SERVER_ONE_LUNCHER/scripts"))
from server_control import lifecycle
from server_control.runtime import ControlRuntime


# Exact connection failure shape observed in Stage 3.4A, b-absent. At connect
# time psycopg2 often has no result object from which to read SQLSTATE.
MISSING = ('connection to server at "127.0.0.1", port 51980 failed: FATAL:  '
           'database "arena_34a_absent_test" does not exist\n')


def prepare_failure(error):
    url = URL.create("postgresql+asyncpg", username="arena_scc34_local",
                     host="127.0.0.1", port=51980, database="arena_34a_absent_test")
    with patch.object(prepare, "create_engine") as factory:
        factory.return_value.connect.side_effect = error
        reply = prepare.prepare_database({"protocol": 1}, database_url=url.render_as_string())
        assert factory.call_args.args[0].drivername == "postgresql+psycopg2"
        factory.return_value.connect.assert_called_once_with()
        factory.return_value.dispose.assert_called_once_with()
    assert not reply["ok"] and reply["complete"] and reply["stage"] == "database"
    return reply


def test_captured_missing_database_no_sqlstate():
    native = psycopg2.OperationalError(MISSING)
    assert native.pgcode is None and native.diag.sqlstate is None
    wrapped = OperationalError(None, None, native)
    assert str(wrapped).startswith("(psycopg2.OperationalError) " + MISSING.rstrip())
    reply = prepare_failure(wrapped)
    assert reply["code"] == "CONTROL_DATABASE_MISSING"
    assert "не існує" in reply["message"] and "парол" not in reply["message"].lower()
    assert "sqlstate" not in reply


@pytest.mark.parametrize("state,expected", [
    ("3D000", "CONTROL_DATABASE_MISSING"),
    ("28P01", "DATABASE_AUTHENTICATION_FAILED"),
    ("28000", "DATABASE_ACCESS_DENIED"),
    ("42501", "DATABASE_ACCESS_DENIED"),
    ("08001", "DATABASE_UNAVAILABLE"),
    ("57P03", "DATABASE_UNAVAILABLE"),
    ("08004", "DATABASE_CONNECTION_FAILED"),
    ("XX000", "DATABASE_CONNECTION_FAILED"),
])
def test_native_state_in_wrapped_diag(state, expected):
    native = Exception("збій без англомовного тексту")
    native.diag = SimpleNamespace(sqlstate=state)
    outer = RuntimeError("untrusted wrapper")
    outer.__cause__ = OperationalError(None, None, native)
    reply = prepare_failure(outer)
    assert reply["code"] == expected and reply["sqlstate"] == state
    assert "untrusted" not in reply["message"]


def test_native_state_beats_wrapper_text_and_sqlalchemy_code():
    inner = Exception()
    inner.pgcode = "28P01"
    outer = RuntimeError(MISSING)
    outer.code = "3D000"
    outer.__context__ = inner
    assert prepare_failure(outer)["code"] == "DATABASE_AUTHENTICATION_FAILED"


def test_conflicting_native_states_and_cyclic_orig_are_neutral():
    outer = RuntimeError()
    inner = Exception()
    outer.orig = inner
    inner.orig = outer
    outer.sqlstate = "28P01"
    inner.pgcode = "3D000"
    reply = prepare_failure(outer)
    assert reply["code"] == "DATABASE_CONNECTION_FAILED" and "sqlstate" not in reply


PREFIX = MISSING.split("FATAL:")[0]
WRONG = 'FATAL:  password authentication failed for user "arena_scc34_local"'


@pytest.mark.parametrize("diagnostic, expected", [
    (WRONG, "DATABASE_AUTHENTICATION_FAILED"),
    ('FATAL:  pg_hba.conf rejects connection for host "127.0.0.1", user "arena_scc34_local", '
     'database "arena_34a_absent_test", no encryption', "DATABASE_ACCESS_DENIED"),
    ('FATAL:  permission denied for database "arena_34a_absent_test"\n'
     'DETAIL:  User does not have CONNECT privilege.', "DATABASE_ACCESS_DENIED"),
    ('Connection refused (0x0000274D/10061)\n\tIs the server running on that host and accepting TCP/IP connections?',
     "DATABASE_UNAVAILABLE"),
    ('server closed the connection unexpectedly', "DATABASE_CONNECTION_FAILED"),
    ('FATAL:  database "other" does not exist', "DATABASE_CONNECTION_FAILED"),
    ('FATAL:  role "arena_scc34_local" does not exist', "DATABASE_CONNECTION_FAILED"),
    ('FATAL:  database connection: relation "x" does not exist', "DATABASE_CONNECTION_FAILED"),
    ('FATAL:  пароль або доступ не перевірено', "DATABASE_CONNECTION_FAILED"),
    (WRONG + "\n" + MISSING, "DATABASE_CONNECTION_FAILED"),
])
def test_no_state_requires_unambiguous_driver_evidence(diagnostic, expected):
    native = psycopg2.OperationalError(PREFIX + diagnostic)
    reply = prepare_failure(OperationalError(None, None, native))
    assert reply["code"] == expected and "sqlstate" not in reply
    assert "arena_scc34_local" not in reply["message"] and "FATAL" not in reply["message"]


def test_distinct_cause_and_orig_disagree():
    outer = OperationalError(None, None, psycopg2.OperationalError(MISSING))
    outer.__cause__ = psycopg2.OperationalError(PREFIX + WRONG)
    assert prepare_failure(outer)["code"] == "DATABASE_CONNECTION_FAILED"


def test_untrusted_text_and_parameters_do_not_escape():
    canary = "qa-hidden-marker"
    url = URL.create("postgresql", username=canary, password=canary, host="localhost")
    err = RuntimeError(MISSING + " password=" + canary + url.render_as_string(hide_password=False))
    err.pgcode = canary
    reply = prepare_failure(OperationalError(canary, {canary: canary}, err))
    assert reply["code"] == "DATABASE_CONNECTION_FAILED"
    public = json.dumps(reply)
    assert canary not in public and "://" not in public and "sqlstate" not in reply


def test_explicit_preparation_error_keeps_precedence():
    error = prepare.PreparationError("DATABASE_CLUSTER_MISMATCH", "Інший кластер.")
    error.__cause__ = psycopg2.OperationalError(MISSING)
    assert prepare_failure(error)["code"] == error.code


def controller(tmp_path):
    ctl = ControlRuntime(tmp_path)
    ctl.python = Path(sys.executable)
    config = tmp_path / "empty.env"
    config.write_bytes(b"")
    ctl._configuration_digest = hashlib.sha256(b"").hexdigest()
    ctl.config = dict(config_file=str(config), database={"name": "arena_34a_absent_test"})
    ctl._start_generation = lifecycle.generation(ctl.directory)
    return ctl


def child(event, exit_code):
    return SimpleNamespace(stdin=io.StringIO(), stdout=io.StringIO(json.dumps(event) + "\n"),
                           poll=lambda: exit_code, wait=lambda: exit_code, returncode=exit_code)


@pytest.mark.parametrize("state,check", [
    ("3D000", "database_existence"), ("28P01", "database_authentication"),
    ("42501", "database_preparation"), ("57P03", "database_preparation"),
    (None, "database_preparation"),
])
def test_preparation_json_check_log_and_error(tmp_path, state, check):
    cause = RuntimeError("qa-private-text")
    cause.sqlstate = state
    event = prepare_failure(cause)
    ctl = controller(tmp_path)
    with patch("server_control.startup.subprocess.Popen", return_value=child(event, 2)):
        with pytest.raises(RuntimeError) as failure:
            ctl._prepare_database()
    view = ctl.progress()
    assert view["preparation_state"]["code"] == view["postgres_state"]["database_code"] == event["code"]
    assert [r["name"] for r in view["checks"] if r["status"] == "error"] == [check]
    log = ctl.log_path.read_text(encoding="utf-8")
    for text in (log, str(failure.value)):
        assert event["code"] in text and event["message"] in text
        assert "qa-private-text" not in text and "://" not in text
    assert not ctl.owned


def test_nonzero_process_cannot_report_success(tmp_path):
    ctl = controller(tmp_path)
    ok = dict(event="result", ok=True, complete=True, stage="prepared", code="DATABASE_PREPARED")
    with patch("server_control.startup.subprocess.Popen", return_value=child(ok, 9)):
        with pytest.raises(RuntimeError, match="кодом 9"):
            ctl._prepare_database()
    assert not ctl.owned and ctl.status != "ONLINE" and not ctl.postgres_state.get("database_connected")


def test_offscreen_missing_database_does_not_instruct_password_change(tmp_path, monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication, QLabel, QPlainTextEdit, QProgressBar
    from server_control import gui
    app = QApplication.instance() or QApplication(["qa"])
    ctl = controller(tmp_path)
    event = prepare_failure(psycopg2.OperationalError(MISSING))
    with patch("server_control.startup.subprocess.Popen", return_value=child(event, 2)):
        with pytest.raises(RuntimeError):
            ctl._prepare_database()
    view = SimpleNamespace(latest=ctl.progress(), busy=False, stage_label=QLabel(), revision_label=QLabel(),
                           details=QPlainTextEdit(), progress=QProgressBar(), pretty=gui.Window.pretty)
    gui.Window.render_preparation(view)
    assert app and "підключення до БД" in view.stage_label.text()
    assert "ПОМИЛКА" in view.stage_label.text()
    assert event["message"] in view.stage_label.toolTip() and "парол" not in view.stage_label.toolTip().lower()
