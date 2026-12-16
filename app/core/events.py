"""Operational event taxonomy and a content-safe event logger (Phase 8, PHASE_8_PLAN §11, ADR-048).

``log_event(logger, "stage.finish", stage="parse", status="failed", ...)`` writes one line whose
message is ``event=<name> key=value ...`` (readable in text logs) and whose fields are also passed
through ``extra=`` (separate keys in JSON logs).

What may be logged is enforced here, not only by convention:
- the event name must be one of ``EVENTS``;
- field names must be in ``ALLOWED_FIELDS`` (identifiers, statuses, codes, counts, durations);
- values must be ``None``, ``bool``, ``int``, ``float``, ``uuid.UUID`` or a short code-like string
  (``SAFE_TOKEN``). Anything else (free text, a name, a filename, an exception) is replaced by
  ``<redacted>``, and a field that is not allowed is dropped and named in ``dropped_fields``.

So a mistake in a caller loses detail instead of leaking content.
"""

import logging
import re
import uuid
from collections.abc import Mapping
from typing import Final

from app.core.logging import operation

__all__ = ["ALLOWED_FIELDS", "EVENTS", "REDACTED", "SAFE_TOKEN", "event_fields", "log_event"]

# Pipeline stages (document_pipeline): one start and one finish/fail per stage attempt.
STAGE_START: Final = "stage.start"
STAGE_FINISH: Final = "stage.finish"
STAGE_FAIL: Final = "stage.fail"
PIPELINE_FINISH: Final = "pipeline.finish"
# Upload and parse claims.
UPLOAD_FINISH: Final = "upload.finish"
CLAIM_RECOVERED: Final = "claim.recovered"
# Copilot.
COPILOT_ANSWER: Final = "copilot.answer"
# Appointment preparation (service and LangGraph).
WORKFLOW_ACTION: Final = "workflow.action"
WORKFLOW_TRANSITION: Final = "workflow.transition"
WORKFLOW_REFUSED: Final = "workflow.refused"
GRAPH_STEP: Final = "graph.step"
EXPORT_AUTHORIZED: Final = "export.authorized"
EXPORT_REFUSED: Final = "export.refused"
# UI.
UI_ACTION_FAILED: Final = "ui.action_failed"
# Evaluation runs (Phase 8 held-out guard).
EVAL_HELDOUT_STATE: Final = "eval.heldout.state"

EVENTS: Final = frozenset(
    {
        STAGE_START,
        STAGE_FINISH,
        STAGE_FAIL,
        PIPELINE_FINISH,
        UPLOAD_FINISH,
        CLAIM_RECOVERED,
        COPILOT_ANSWER,
        WORKFLOW_ACTION,
        WORKFLOW_TRANSITION,
        WORKFLOW_REFUSED,
        GRAPH_STEP,
        EXPORT_AUTHORIZED,
        EXPORT_REFUSED,
        UI_ACTION_FAILED,
        EVAL_HELDOUT_STATE,
    }
)

ALLOWED_FIELDS: Final = frozenset(
    {
        # opaque identifiers
        "patient_id",
        "document_id",
        "run_id",
        "workflow_run_id",
        "attempt_id",
        "resumed_run_id",
        "export_id",
        # what happened
        "stage",
        "status",
        "from_status",
        "to_status",
        "action",
        "node",
        "route",
        "intent",
        "outcome",
        "reason",
        "error_code",
        "error_class",
        "generator",
        "mode",
        "version",
        # numbers
        "duration_ms",
        "count",
        "documents",
        "indexed",
        "failed",
        "facts",
        "needs_review",
        "citations",
        "claims",
        "pages",
        "attempt",
    }
)

REDACTED: Final = "<redacted>"
# Codes, statuses, class names and version strings: no spaces, at most 128 characters.
SAFE_TOKEN: Final = re.compile(r"[A-Za-z0-9_.:\-]{1,128}")


def _safe_value(value: object) -> object:
    if value is None or isinstance(value, bool | int | float):
        return value
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, str) and SAFE_TOKEN.fullmatch(value):
        return value
    return REDACTED


def event_fields(event: str, fields: Mapping[str, object]) -> dict[str, object]:
    """The validated ``extra`` mapping for one event (see the module docstring)."""
    if event not in EVENTS:
        raise ValueError("unknown event name")  # a programming error; names no value
    result: dict[str, object] = {"event": event}
    dropped = sorted(name for name in fields if name not in ALLOWED_FIELDS)
    for name, value in fields.items():
        if name in ALLOWED_FIELDS:
            result[name] = _safe_value(value)
    if dropped:
        result["dropped_fields"] = ",".join(dropped)
    return result


def log_event(
    logger: logging.Logger, event: str, *, level: int = logging.INFO, **fields: object
) -> None:
    """Log one event with validated fields; see the module docstring."""
    extra = event_fields(event, fields)
    parts = [f"{key}={value}" for key, value in extra.items() if key != "event"]
    logger.log(level, "event=%s %s", event, " ".join(parts), extra=extra)


# Re-exported so callers need one import for events and operation contexts.
__all__ += ["operation"]
