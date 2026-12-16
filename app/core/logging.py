"""Centralized logging setup.

Call ``configure_logging`` once at startup; every module then uses
``logger = logging.getLogger(__name__)``.

Rules:
- Logs go to stderr, so command output on stdout stays clean.
- Never log document text, patient values or secret settings (ARCHITECTURE.md section 12).
- ``configure_logging`` manages only the handler it created itself (tagged with
  ``_MEDIMIND_HANDLER``). Calling it again replaces that handler; handlers owned by other code,
  such as pytest or third-party libraries, are never touched.

Phase 8 (ADR-048, PHASE_8_PLAN §11):
- **Safe exceptions (default).** Tracebacks show only exception types, MediMind error codes and
  frame locations (``file:line in function``). Exception messages, ``args``, chained messages,
  source lines and local variables are never written: a driver, parser or validation message can
  contain document text, patient data or a secret. An exception passed as a ``%s`` argument is
  replaced by its type name for the same reason.
- **Correlation context.** ``log_context`` gives one ``correlation_id`` per execution (a CLI
  command, a Streamlit action, an evaluation run). Nested operations inherit it; the filter on
  MediMind's handler adds ``correlation_id``, ``operation`` and ``parent_operation`` to every
  record. Correlation ids are not persisted: after a restart a new execution gets a new id, and
  persistent run ids (``pipeline_runs.id``, ``workflow_runs.id``) join the two.
- **Unsafe tracebacks** (full messages) are available only for local debugging on synthetic data
  and only when the caller passes ``unsafe_tracebacks=True`` after ``unsafe_tracebacks_allowed``
  confirms every condition: the environment opt-in, ``--debug-local``, the ``medimind_test``
  database, text format and not Streamlit.
"""

import contextvars
import functools
import inspect
import json
import logging
import os
import sys
import types
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal, TextIO

LogFormat = Literal["text", "json"]

_MEDIMIND_HANDLER = "_medimind_handler"
_TEXT_FORMAT = "%(asctime)s %(levelname)-7s %(name)s: %(message)s"
_DATE_FORMAT = "%Y-%m-%d %H:%M:%S"

UNSAFE_TRACEBACKS_ENV = "MEDIMIND_LOG_UNSAFE_TRACEBACKS"
# The only database for which unsafe tracebacks may be enabled; equals TEST_DATABASE in
# tests/integration/_guards.py.
UNSAFE_TRACEBACKS_DATABASE = "medimind_test"
MAX_OPERATION_CHAIN = 8  # parent_operation keeps at most this many enclosing operations
MAX_CHAINED_EXCEPTIONS = 10  # guards against pathological __cause__/__context__ chains

# Attributes every LogRecord has; anything else on a record came from `extra=...`.
_STANDARD_ATTRS = set(vars(logging.makeLogRecord({}))) | {"message", "asctime", "taskName"}


# --- Correlation context ---------------------------------------------------------------------


@dataclass(frozen=True)
class LogContext:
    """The correlation state of the current execution. Holds identifiers only, never content."""

    correlation_id: str
    operations: tuple[str, ...]
    ids: dict[str, str] = field(default_factory=dict)

    @property
    def operation(self) -> str:
        return self.operations[-1]

    @property
    def parent_operation(self) -> str | None:
        return "/".join(self.operations[:-1]) or None


_CONTEXT: contextvars.ContextVar[LogContext | None] = contextvars.ContextVar(
    "medimind_log_context", default=None
)


def current_context() -> LogContext | None:
    """The active correlation context, or None outside any ``log_context``."""
    return _CONTEXT.get()


def current_correlation_id() -> str | None:
    """The active correlation id (shown to users next to an error code), or None."""
    context = _CONTEXT.get()
    return context.correlation_id if context else None


@contextmanager
def log_context(operation: str, **ids: object) -> Iterator[LogContext]:
    """Run a block inside a correlation context.

    The outermost call starts an execution and creates its ``correlation_id``. A nested call
    inherits that id and pushes ``operation`` onto the chain; it never creates a new id.

    ``ids`` must be identifiers (UUIDs, run ids, stage names). Values are converted with ``str``;
    never pass names, filenames, questions or any other content.
    """
    if not operation or not isinstance(operation, str):
        raise ValueError("operation must be a non-empty string")
    parent = _CONTEXT.get()
    merged = dict(parent.ids) if parent else {}
    merged.update({key: str(value) for key, value in ids.items() if value is not None})
    if parent is None:
        context = LogContext(uuid.uuid4().hex, (operation,), merged)
    else:
        chain = (*parent.operations, operation)[-MAX_OPERATION_CHAIN:]
        context = LogContext(parent.correlation_id, chain, merged)
    token = _CONTEXT.set(context)
    try:
        yield context
    finally:
        _CONTEXT.reset(token)


# Parameters whose values an ``operation`` context records. Only UUID values are taken, so a
# parameter that happens to share a name but holds text can never be logged.
CONTEXT_ID_PARAMETERS = ("patient_id", "document_id", "run_id", "workflow_run_id")


def operation[**P, R](name: str) -> Callable[[Callable[P, R]], Callable[P, R]]:
    """Decorator: run the function inside ``log_context(name, ...)``.

    Identifier arguments named in ``CONTEXT_ID_PARAMETERS`` are added to the context when their
    value is a ``uuid.UUID``. Nested calls inherit the caller's correlation id.
    """

    def decorate(function: Callable[P, R]) -> Callable[P, R]:
        signature = inspect.signature(function)
        wanted = tuple(p for p in CONTEXT_ID_PARAMETERS if p in signature.parameters)

        @functools.wraps(function)
        def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
            ids: dict[str, object] = {}
            if wanted:
                try:
                    bound = signature.bind_partial(*args, **kwargs)
                except TypeError:
                    bound = None  # the call itself will raise the proper TypeError
                if bound is not None:
                    for parameter in wanted:
                        value = bound.arguments.get(parameter)
                        if isinstance(value, uuid.UUID):
                            ids[parameter] = value
            with log_context(name, **ids):
                return function(*args, **kwargs)

        return wrapper

    return decorate


class ContextFilter(logging.Filter):
    """Adds the correlation fields to each record that passes through MediMind's handler.

    Fields already set on a record (through ``extra=``) are kept unchanged. ``parent_operation``
    is ``None`` (JSON ``null``) for a top-level operation.
    """

    def filter(self, record: logging.LogRecord) -> bool:
        context = _CONTEXT.get()
        if context is None:
            return True
        values: dict[str, object] = {
            "correlation_id": context.correlation_id,
            "operation": context.operation,
            "parent_operation": context.parent_operation,
            **context.ids,
        }
        for key, value in values.items():
            if not hasattr(record, key):
                setattr(record, key, value)
        return True


# --- Safe exception formatting ---------------------------------------------------------------


def error_code(exc: BaseException) -> str | None:
    """The stable MediMind code of an exception (``kind`` or ``reason``), if it has one."""
    for attribute in ("kind", "reason"):
        value = getattr(exc, attribute, None)
        if isinstance(value, str) and value:
            return value
    return None


def _type_name(exc: BaseException) -> str:
    cls = type(exc)
    module = cls.__module__
    return (
        cls.__qualname__ if module in ("builtins", "__main__") else f"{module}.{cls.__qualname__}"
    )


def _frames(tb: types.TracebackType | None) -> list[str]:
    """Frame locations only. Reads code objects; never loads source lines or local variables."""
    lines: list[str] = []
    for frame, lineno in _walk_tb(tb):
        code = frame.f_code
        lines.append(f'  File "{code.co_filename}", line {lineno}, in {code.co_name}')
    return lines


def _walk_tb(tb: types.TracebackType | None) -> Iterator[tuple[types.FrameType, int]]:
    while tb is not None:
        yield tb.tb_frame, tb.tb_lineno
        tb = tb.tb_next


def _describe(exc: BaseException) -> str:
    code = error_code(exc)
    return f"{_type_name(exc)} [error_code={code}]" if code else _type_name(exc)


def safe_exception_text(exc: BaseException | None) -> str:
    """A traceback without messages, args, source lines or locals, including chained exceptions."""
    if exc is None:
        return ""
    chain: list[tuple[BaseException, str | None]] = []
    seen: set[int] = set()
    current: BaseException | None = exc
    link: str | None = None
    while current is not None and id(current) not in seen and len(chain) < MAX_CHAINED_EXCEPTIONS:
        seen.add(id(current))
        chain.append((current, link))
        if current.__cause__ is not None:
            current, link = current.__cause__, "cause"
        elif current.__context__ is not None and not current.__suppress_context__:
            current, link = current.__context__, "context"
        else:
            current = None
    blocks: list[str] = []
    for item, how in reversed(chain):  # oldest first, like the standard traceback
        lines = [
            "Traceback (most recent call last; messages suppressed):",
            *_frames(item.__traceback__),
        ]
        lines.append(_describe(item))
        blocks.append("\n".join(lines))
        if how == "cause":
            blocks.append("The above exception was the direct cause of the following exception:")
        elif how == "context":
            blocks.append("During handling of the above exception, another exception occurred:")
    return "\n\n".join(blocks)


def safe_stack_text(stack_info: str | None) -> str | None:
    """``stack_info`` with source lines removed: only ``File ... line ... in ...`` lines stay."""
    if not stack_info:
        return stack_info
    kept = [line for line in stack_info.splitlines() if line.lstrip().startswith("File ")]
    return "Stack (most recent call last; source lines suppressed):\n" + "\n".join(kept)


def _scrubbed_copy(record: logging.LogRecord) -> logging.LogRecord:
    """A copy whose exception arguments are replaced by type names; the original is untouched.

    Formatting a copy also keeps this formatter from reusing (or leaving behind) the ``exc_text``
    another handler cached on the shared record.
    """
    copy = logging.makeLogRecord(dict(vars(record)))
    copy.exc_text = None
    args = record.args
    if isinstance(args, tuple):
        copy.args = tuple(f"<{_type_name(a)}>" if isinstance(a, BaseException) else a for a in args)
    elif isinstance(args, dict):
        copy.args = {
            k: f"<{_type_name(v)}>" if isinstance(v, BaseException) else v for k, v in args.items()
        }
    if isinstance(record.msg, BaseException):
        copy.msg, copy.args = f"<{_type_name(record.msg)}>", ()
    return copy


def _exc_payload(record: logging.LogRecord) -> dict[str, object]:
    exc = record.exc_info[1] if record.exc_info else None
    if exc is None:
        return {}
    payload: dict[str, object] = {"exc_type": _type_name(exc)}
    code = error_code(exc)
    if code:
        payload["error_code"] = code
    return payload


class SafeTextFormatter(logging.Formatter):
    """Text formatter with safe exceptions (the default for ``fmt="text"``)."""

    def format(self, record: logging.LogRecord) -> str:
        return super().format(_scrubbed_copy(record))

    def formatException(self, ei: Any) -> str:  # noqa: N802 (logging API name)
        return safe_exception_text(ei[1] if ei else None)

    def formatStack(self, stack_info: str) -> str:  # noqa: N802 (logging API name)
        return safe_stack_text(stack_info) or ""


class JsonFormatter(logging.Formatter):
    """Format each record as one JSON object per line, with safe exceptions by default."""

    def __init__(self, *, unsafe_tracebacks: bool = False) -> None:
        super().__init__()
        self._unsafe = unsafe_tracebacks

    def format(self, record: logging.LogRecord) -> str:
        source = record if self._unsafe else _scrubbed_copy(record)
        payload: dict[str, object] = {
            "timestamp": datetime.fromtimestamp(record.created, tz=UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": source.getMessage(),
        }
        for key, value in vars(record).items():
            if key not in _STANDARD_ATTRS:
                payload[key] = value
        if record.exc_info:
            payload.update(_exc_payload(record))
            payload["exception"] = (
                logging.Formatter.formatException(self, record.exc_info)
                if self._unsafe
                else safe_exception_text(record.exc_info[1])
            )
        if record.stack_info:
            payload["stack"] = (
                record.stack_info if self._unsafe else safe_stack_text(record.stack_info)
            )
        return json.dumps(payload, default=str)


def unsafe_tracebacks_allowed(
    fmt: LogFormat, *, database_name: str | None, debug_local: bool, streamlit: bool
) -> bool:
    """Whether full tracebacks may be enabled (PHASE_8_PLAN §11.3, decision D10).

    Every condition must hold; none of them authorizes unsafe logging on its own:
    1. the environment variable ``MEDIMIND_LOG_UNSAFE_TRACEBACKS`` is exactly ``1``;
    2. the CLI was given ``--debug-local`` (explicit opt-in per command);
    3. the configured database is exactly ``medimind_test`` (``UNSAFE_TRACEBACKS_DATABASE``, the
       same fixed name the integration guards use), never a suffix match;
    4. the log format is text;
    5. this is not Streamlit.

    The database check compares the configured name only. It does not query
    ``current_database()``: logging is configured before any connection is opened and must not
    open one. Intended for local debugging on synthetic data only.
    """
    return (
        os.environ.get(UNSAFE_TRACEBACKS_ENV) == "1"
        and debug_local is True
        and database_name == UNSAFE_TRACEBACKS_DATABASE
        and fmt == "text"
        and streamlit is False
    )


# Third-party loggers whose INFO output is startup/progress noise. Docling logs per-document
# progress; RapidOCR ("RapidOCR" logger, its own console handler) logs model paths. Neither is given
# document content by us (Docling only ever sees the neutral stream name "document.pdf").
_QUIET_LOGGERS: dict[str, int] = {
    "alembic.runtime.plugins": logging.WARNING,
    "docling": logging.WARNING,
    "RapidOCR": logging.WARNING,
}


def configure_logging(
    level: str = "INFO",
    fmt: LogFormat = "text",
    stream: TextIO | None = None,
    *,
    unsafe_tracebacks: bool = False,
) -> logging.Handler:
    """Install (or replace) MediMind's handler on the root logger and return it.

    Args:
        level: Minimum level to output, e.g. "INFO".
        fmt: "text" for humans or "json" for machine-readable lines.
        stream: Where to write; defaults to the current ``sys.stderr``.
        unsafe_tracebacks: full exception messages, for local debugging on synthetic data only.
            Callers must check ``unsafe_tracebacks_allowed`` first; ignored for ``fmt="json"``.
    """
    root = logging.getLogger()

    for handler in list(root.handlers):
        if getattr(handler, _MEDIMIND_HANDLER, False):
            root.removeHandler(handler)
            handler.close()

    unsafe = unsafe_tracebacks and fmt == "text"
    handler = logging.StreamHandler(stream if stream is not None else sys.stderr)
    if fmt == "json":
        formatter: logging.Formatter = JsonFormatter()
    elif unsafe:
        formatter = logging.Formatter(_TEXT_FORMAT, _DATE_FORMAT)
    else:
        formatter = SafeTextFormatter(_TEXT_FORMAT, _DATE_FORMAT)
    handler.setFormatter(formatter)
    handler.addFilter(ContextFilter())
    setattr(handler, _MEDIMIND_HANDLER, True)

    root.addHandler(handler)
    root.setLevel(level)
    # Third-party startup noise: Alembic 1.20 logs one INFO line per internal plugin while it is
    # imported (seven lines in every `health` run). Its migration progress messages are kept.
    for name, quiet_level in _QUIET_LOGGERS.items():
        logging.getLogger(name).setLevel(quiet_level)
    if unsafe:
        logging.getLogger(__name__).warning(
            "Unsafe tracebacks are enabled: exception messages will be logged. "
            "Use only for local debugging on synthetic data."
        )
    return handler
