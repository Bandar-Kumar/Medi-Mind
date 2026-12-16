"""WS3 S7 and S11: no patient data or secrets in logs, errors or UI messages (PHASE_8_PLAN §9).

One sentinel string stands for every kind of sensitive value (a name, a date of birth, a filename,
page text, a question, a fact value, a password). It is planted in exception messages, chained
causes, exception arguments, driver errors and invalid settings, and must never appear in:
- MediMind's log output, text and JSON (the handler ``configure_logging`` installs);
- CLI stderr;
- what a Streamlit page shows for a failed action.

Exception *types*, error codes and frame locations must still be there (§11.3). No database, no
model. Covers the forced-failure paths named in the plan; the workflow refusal path is covered in
``tests/test_events_and_context.py``.
"""

import io
import json
import logging
import uuid

import pytest
from sqlalchemy.exc import OperationalError

from app import main as main_module
from app.core.config import Settings, get_settings
from app.core.errors import (
    DocumentParseError,
    DocumentValidationError,
    PatientError,
)
from app.core.logging import configure_logging, log_context
from app.main import EXIT_CONFIG_ERROR, EXIT_FAILURE, main
from app.services import document_pipeline as pipe
from app.workflows.reasons import WorkflowError
from tests.test_document_pipeline import Doc, world  # noqa: F401 (fixture)

SENTINEL = "SENTINEL-c0ffee-Meera-Iyer-1979-03-14-filename.pdf"


def _driver_error() -> OperationalError:
    return OperationalError(
        f"SELECT * FROM patients WHERE name = '{SENTINEL}'",
        {"display_name": SENTINEL},
        Exception(f'password authentication failed for user "{SENTINEL}"'),
    )


def _chained() -> Exception:
    try:
        raise KeyError(SENTINEL)
    except KeyError as cause:
        try:
            raise RuntimeError(SENTINEL) from cause
        except RuntimeError as exc:
            return exc


FAILURES: dict[str, BaseException] = {
    "runtime": RuntimeError(SENTINEL),
    "value_with_args": ValueError(SENTINEL, {"value": SENTINEL}),
    "os_error_filename": OSError(13, "denied", SENTINEL),
    "driver": _driver_error(),
    "chained": _chained(),
    # MediMind errors whose message a careless caller filled with data: the kind survives,
    # the logged message must not carry the sentinel through the traceback.
    "parse_error": DocumentParseError(f"failed {SENTINEL}", kind="parser_failed"),
    "workflow_error": WorkflowError(f"refused {SENTINEL}", kind="run_changed"),
}


@pytest.mark.parametrize("fmt", ["text", "json"])
@pytest.mark.parametrize("name", sorted(FAILURES))
def test_logged_failures_never_carry_the_sentinel(fmt: str, name: str) -> None:
    stream = io.StringIO()
    configure_logging("DEBUG", fmt, stream=stream)  # type: ignore[arg-type]
    error = FAILURES[name]
    with log_context("security.test", patient_id=uuid.uuid4()):
        try:
            raise error
        except BaseException:
            logging.getLogger("app.test.leak").exception("operation failed")
            logging.getLogger("app.test.leak").error("failed with %s", error)
    output = stream.getvalue()
    assert SENTINEL not in output
    assert type(error).__name__ in output  # the type is kept
    assert "correlation_id" in output or fmt == "text"


@pytest.mark.parametrize("error", ["chained", "driver", "os_error_filename"])
def test_cli_failures_never_print_the_sentinel(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], error: str
) -> None:
    def failing(settings: object) -> int:
        raise FAILURES[error]

    monkeypatch.setitem(main_module.COMMANDS, "health", failing)
    for fmt in ("text", "json"):
        monkeypatch.setenv("MEDIMIND_LOG_FORMAT", fmt)
        get_settings.cache_clear()  # settings are cached per process
        assert main(["health"]) == EXIT_FAILURE
        captured = capsys.readouterr()
        assert SENTINEL not in captured.err and SENTINEL not in captured.out


def test_an_invalid_secret_setting_is_named_but_never_echoed(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setenv("MEDIMIND_LOG_LEVEL", SENTINEL)
    get_settings.cache_clear()
    assert main(["health"]) == EXIT_CONFIG_ERROR
    err = capsys.readouterr().err
    assert "MEDIMIND_LOG_LEVEL" in err and SENTINEL not in err


def test_settings_repr_never_shows_the_password(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("MEDIMIND_DB_PASSWORD", SENTINEL)
    settings = Settings()
    assert SENTINEL not in repr(settings) and SENTINEL not in str(settings.model_dump())


# --- the document pipeline, every stage failing ------------------------------------------------


@pytest.mark.parametrize("fmt", ["text", "json"])
def test_pipeline_with_every_stage_failing_logs_no_sentinel(world, fmt: str) -> None:  # noqa: F811
    doc = Doc(parse_error=DocumentParseError(f"failed {SENTINEL}", kind="parser_failed"))
    world(doc)
    stream = io.StringIO()
    configure_logging("DEBUG", fmt, stream=stream)  # type: ignore[arg-type]
    result = pipe.run_document_pipeline(None, None, None, doc.patient_id, doc.id)  # type: ignore[arg-type]
    assert SENTINEL not in repr(result)
    output = stream.getvalue()
    assert SENTINEL not in output
    assert "event=stage.fail" in output


@pytest.mark.parametrize(
    "error",
    [
        RuntimeError(SENTINEL),
        _driver_error(),
        DocumentValidationError(f"bad {SENTINEL}", reason="not_pdf"),
        PatientError(f"no {SENTINEL}", kind="patient_not_found"),
    ],
    ids=["runtime", "driver", "validation", "patient"],
)
def test_pipeline_stage_errors_are_reported_without_messages(world, error) -> None:  # noqa: F811
    doc = Doc(pages=True, classify_error=error, identity_error=error, extract_error=error)
    world(doc)
    stream = io.StringIO()
    configure_logging("DEBUG", "json", stream=stream)
    result = pipe.run_document_pipeline(None, None, None, doc.patient_id, doc.id)  # type: ignore[arg-type]
    assert SENTINEL not in repr(result) and SENTINEL not in stream.getvalue()


# --- the Streamlit error path ------------------------------------------------------------------


def test_a_failed_ui_action_shows_only_the_fixed_text_and_a_reference(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.ui import views

    shown: list[str] = []
    monkeypatch.setattr(views.st, "error", lambda text, **_: shown.append(str(text)))
    monkeypatch.setattr(views.st, "caption", lambda text, **_: shown.append(str(text)))
    stream = io.StringIO()
    configure_logging("DEBUG", "json", stream=stream)

    def action() -> None:
        raise FAILURES["chained"]

    with log_context("ui.rerun") as context:
        assert views.attempt(action) is None
    assert shown and all(SENTINEL not in text for text in shown)
    assert any(context.correlation_id[:12] in text for text in shown)
    lines = [json.loads(line) for line in stream.getvalue().splitlines()]
    assert lines and all(SENTINEL not in json.dumps(line) for line in lines)
    assert lines[-1]["event"] == "ui.action_failed"
    assert lines[-1]["correlation_id"] == context.correlation_id
