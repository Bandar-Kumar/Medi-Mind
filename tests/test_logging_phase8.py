"""Phase 8 logging: safe exceptions and correlation context (PHASE_8_PLAN §11.2, §11.3).

Every test uses a unique sentinel string and asserts it never reaches the log output, while the
exception type, the MediMind error code and frame locations do.
"""

import asyncio
import contextvars
import io
import json
import logging
import threading
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor

import pytest

from app.core.errors import DocumentParseError, PatientError
from app.core.logging import (
    UNSAFE_TRACEBACKS_DATABASE,
    UNSAFE_TRACEBACKS_ENV,
    configure_logging,
    current_correlation_id,
    log_context,
    safe_exception_text,
    unsafe_tracebacks_allowed,
)

SENTINEL = "SENTINEL-7f3a-Asha-Verma-1984"
LOG = logging.getLogger("app.test.phase8")


def _capture(fmt: str) -> io.StringIO:
    stream = io.StringIO()
    configure_logging("DEBUG", fmt, stream=stream)  # type: ignore[arg-type]
    return stream


def _raise_plain() -> None:
    raise RuntimeError(SENTINEL)


def _raise_chained_cause() -> None:
    try:
        raise KeyError(SENTINEL)
    except KeyError as exc:
        raise DocumentParseError("Parsing failed", kind="parser_failed") from exc


def _raise_chained_context() -> None:
    try:
        raise ValueError(SENTINEL)
    except ValueError:
        raise PatientError("Patient not found", kind="patient_not_found")  # noqa: B904


def _raise_with_args() -> None:
    raise OSError(2, SENTINEL, SENTINEL + ".pdf")


def _raise_with_local() -> None:
    secret_local = SENTINEL  # noqa: F841 (a local that must never be serialized)
    raise ZeroDivisionError("x")


FORCED_FAILURES: list[Callable[[], None]] = [
    _raise_plain,
    _raise_chained_cause,
    _raise_chained_context,
    _raise_with_args,
    _raise_with_local,
]


@pytest.mark.parametrize("fmt", ["text", "json"])
@pytest.mark.parametrize("failure", FORCED_FAILURES, ids=lambda f: f.__name__)
def test_forced_failures_never_log_the_message(fmt: str, failure: Callable[[], None]) -> None:
    stream = _capture(fmt)
    try:
        failure()
    except Exception:
        LOG.exception("operation failed")
    output = stream.getvalue()
    assert SENTINEL not in output
    assert "operation failed" in output
    assert "test_logging_phase8.py" in output  # frame locations are kept


def test_chained_exception_types_and_error_codes_are_kept() -> None:
    try:
        _raise_chained_cause()
    except DocumentParseError as exc:
        text = safe_exception_text(exc)
    assert "KeyError" in text
    assert "DocumentParseError [error_code=parser_failed]" in text
    assert "direct cause" in text
    assert SENTINEL not in text


def test_json_has_exc_type_and_error_code_fields() -> None:
    stream = _capture("json")
    try:
        _raise_chained_context()
    except PatientError:
        LOG.exception("failed")
    record = json.loads(stream.getvalue().strip())
    assert record["exc_type"] == "app.core.errors.PatientError"
    assert record["error_code"] == "patient_not_found"
    assert SENTINEL not in json.dumps(record)


@pytest.mark.parametrize("fmt", ["text", "json"])
def test_exception_passed_as_argument_is_reduced_to_its_type(fmt: str) -> None:
    stream = _capture(fmt)
    LOG.error("failed: %s", RuntimeError(SENTINEL))
    LOG.error(RuntimeError(SENTINEL))
    output = stream.getvalue()
    assert SENTINEL not in output
    assert "<RuntimeError>" in output


def test_stack_info_drops_source_lines() -> None:
    stream = _capture("text")
    LOG.info("with stack", stack_info=True)  # the source text of this line must not be logged
    output = stream.getvalue()
    assert "source lines suppressed" in output
    assert "test_logging_phase8.py" in output
    assert 'LOG.info("with stack"' not in output


def test_another_handlers_cached_exc_text_is_not_reused() -> None:
    # A default formatter elsewhere caches the unsafe text on the shared record first.
    record = logging.LogRecord("x", logging.ERROR, __file__, 1, "failed", None, None)
    try:
        _raise_plain()
    except RuntimeError:
        import sys

        record.exc_info = sys.exc_info()
    logging.Formatter().format(record)
    assert SENTINEL in (record.exc_text or "")
    stream = _capture("text")
    for handler in logging.getLogger().handlers:
        if getattr(handler, "_medimind_handler", False):
            handler.handle(record)
    assert SENTINEL not in stream.getvalue()
    assert SENTINEL in (record.exc_text or "")  # the shared record itself is unchanged


# --- correlation context ---


def test_nested_operations_inherit_one_correlation_id() -> None:
    stream = _capture("json")
    with log_context("pipeline", document_id="d-1") as outer:
        LOG.info("outer")
        with log_context("extract", run_id="r-9") as inner:
            LOG.info("inner")
    assert inner.correlation_id == outer.correlation_id
    outer_line, inner_line = (json.loads(line) for line in stream.getvalue().splitlines())
    assert outer_line["correlation_id"] == inner_line["correlation_id"] == outer.correlation_id
    assert outer_line["operation"] == "pipeline"
    assert outer_line["parent_operation"] is None
    assert inner_line["operation"] == "extract"
    assert inner_line["parent_operation"] == "pipeline"
    assert inner_line["document_id"] == "d-1"  # inherited identifier
    assert inner_line["run_id"] == "r-9"
    assert "run_id" not in outer_line


def test_separate_executions_get_separate_ids_and_context_is_reset() -> None:
    with log_context("first") as first:
        pass
    with log_context("second") as second:
        pass
    assert first.correlation_id != second.correlation_id
    assert current_correlation_id() is None


def test_extra_fields_win_over_context_fields() -> None:
    stream = _capture("json")
    with log_context("op", stage="parse"):
        LOG.info("x", extra={"stage": "index"})
    assert json.loads(stream.getvalue())["stage"] == "index"


def test_context_reaches_threads_only_through_copy_context() -> None:
    seen: dict[str, str | None] = {}
    with log_context("parent") as ctx:
        plain = threading.Thread(target=lambda: seen.update(plain=current_correlation_id()))
        plain.start()
        plain.join()
        with ThreadPoolExecutor(max_workers=1) as pool:
            copied = contextvars.copy_context()
            pool.submit(copied.run, lambda: seen.update(copied=current_correlation_id())).result()
    assert seen["plain"] is None  # documented: threads start with an empty context
    assert seen["copied"] == ctx.correlation_id


def test_context_is_inherited_by_asyncio_tasks() -> None:
    async def child() -> str | None:
        return current_correlation_id()

    async def main() -> tuple[str, str | None]:
        with log_context("async") as ctx:
            return ctx.correlation_id, await asyncio.create_task(child())

    expected, actual = asyncio.run(main())
    assert actual == expected


def test_empty_operation_is_rejected() -> None:
    with pytest.raises(ValueError):
        with log_context(""):
            pass


# --- unsafe mode gating ---


def _allowed(**overrides: object) -> bool:
    """The gate with every condition satisfied, except the ones overridden."""
    args: dict[str, object] = {
        "fmt": "text",
        "database_name": UNSAFE_TRACEBACKS_DATABASE,
        "debug_local": True,
        "streamlit": False,
    }
    args.update(overrides)
    fmt = args.pop("fmt")
    return unsafe_tracebacks_allowed(fmt, **args)  # type: ignore[arg-type]


@pytest.fixture
def opted_in(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(UNSAFE_TRACEBACKS_ENV, "1")


def test_unsafe_allowed_only_with_every_condition_on_the_test_database(opted_in: None) -> None:
    assert UNSAFE_TRACEBACKS_DATABASE == "medimind_test"
    assert _allowed()


def test_unsafe_refused_on_a_test_database_without_debug_local(opted_in: None) -> None:
    assert not _allowed(debug_local=False)


@pytest.mark.parametrize("database", ["medimind", "other_test", "medimind_test2", "", None])
def test_debug_local_never_authorizes_a_non_test_database(opted_in: None, database: object) -> None:
    # --debug-local must not on its own enable unsafe logging; suffix matches do not count.
    assert not _allowed(database_name=database, debug_local=True)


@pytest.mark.parametrize("value", [None, "", "0", "true", "yes", " 1"])
def test_unsafe_refused_without_the_exact_environment_opt_in(
    monkeypatch: pytest.MonkeyPatch, value: str | None
) -> None:
    if value is None:
        monkeypatch.delenv(UNSAFE_TRACEBACKS_ENV, raising=False)
    else:
        monkeypatch.setenv(UNSAFE_TRACEBACKS_ENV, value)
    assert not _allowed()


def test_unsafe_refused_for_json_logging(opted_in: None) -> None:
    assert not _allowed(fmt="json")


def test_unsafe_refused_in_streamlit(opted_in: None) -> None:
    assert not _allowed(streamlit=True)


def test_unsafe_mode_logs_messages_and_warns() -> None:
    stream = io.StringIO()
    configure_logging("INFO", "text", stream=stream, unsafe_tracebacks=True)
    try:
        _raise_plain()
    except RuntimeError:
        LOG.exception("failed")
    output = stream.getvalue()
    assert "Unsafe tracebacks are enabled" in output
    assert SENTINEL in output
    configure_logging("INFO", "text", stream=io.StringIO())  # back to the safe default


def test_unsafe_flag_is_ignored_for_json() -> None:
    stream = io.StringIO()
    configure_logging("INFO", "json", stream=stream, unsafe_tracebacks=True)
    try:
        _raise_plain()
    except RuntimeError:
        LOG.exception("failed")
    assert SENTINEL not in stream.getvalue()
