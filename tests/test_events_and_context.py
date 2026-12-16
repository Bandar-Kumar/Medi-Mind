"""Phase 8 WS5: the event taxonomy and correlation-context wiring (PHASE_8_PLAN §11).

The pipeline test reuses ``tests/test_document_pipeline.py``'s world; the LangGraph test reuses
the fakes of ``tests/test_prep_graph.py``. No database, no model.
"""

import io
import json
import logging
import uuid

import pytest
from langgraph.checkpoint.memory import InMemorySaver

from app.core import events
from app.core.events import ALLOWED_FIELDS, EVENTS, REDACTED, event_fields, log_event
from app.core.logging import (
    CONTEXT_ID_PARAMETERS,
    configure_logging,
    current_context,
    log_context,
    operation,
)
from app.services import prep_graph
from app.workflows.contracts import PrepRequest
from tests.test_appointment_prep_service import P, env  # noqa: F401

SENTINEL = "SENTINEL-events-Ravi-Kumar-name.pdf"
LOG = logging.getLogger("app.test.events")


def _json_lines(stream: io.StringIO) -> list[dict]:
    return [json.loads(line) for line in stream.getvalue().splitlines() if line.strip()]


# --- event taxonomy -----------------------------------------------------------------------------


def test_unknown_event_names_are_rejected_without_echoing_them() -> None:
    with pytest.raises(ValueError) as caught:
        event_fields(SENTINEL, {})
    assert SENTINEL not in str(caught.value)


def test_every_named_event_constant_is_registered() -> None:
    constants = {
        value
        for name, value in vars(events).items()
        if name.isupper() and isinstance(value, str) and name != "REDACTED"
    }
    assert constants == EVENTS


def test_disallowed_fields_are_dropped_and_named() -> None:
    fields = event_fields(
        events.STAGE_FINISH, {"stage": "parse", "filename": SENTINEL, "question": SENTINEL}
    )
    assert fields["stage"] == "parse"
    assert "filename" not in fields and "question" not in fields
    assert fields["dropped_fields"] == "filename,question"
    assert SENTINEL not in json.dumps(fields)


@pytest.mark.parametrize(
    "value",
    [SENTINEL + " with spaces", "x" * 129, b"bytes", RuntimeError(SENTINEL), ["list"], {"a": 1}],
    ids=["free_text", "too_long", "bytes", "exception", "list", "dict"],
)
def test_content_like_values_are_redacted(value: object) -> None:
    fields = event_fields(events.STAGE_FAIL, {"reason": value})
    assert fields["reason"] == REDACTED


def test_identifiers_numbers_and_codes_are_kept() -> None:
    doc = uuid.uuid4()
    fields = event_fields(
        events.STAGE_FINISH,
        {"document_id": doc, "duration_ms": 12, "status": "failed", "reason": None, "pages": 3},
    )
    assert fields["document_id"] == str(doc)
    assert fields["duration_ms"] == 12 and fields["pages"] == 3
    assert fields["status"] == "failed" and fields["reason"] is None


def test_allowed_fields_never_collide_with_log_record_attributes() -> None:
    reserved = set(vars(logging.makeLogRecord({}))) | {"message", "asctime"}
    assert not (ALLOWED_FIELDS & reserved)


@pytest.mark.parametrize("fmt", ["text", "json"])
def test_log_event_message_and_json_fields(fmt: str) -> None:
    stream = io.StringIO()
    configure_logging("DEBUG", fmt, stream=stream)  # type: ignore[arg-type]
    log_event(LOG, events.STAGE_FAIL, stage="parse", status="failed", reason="parser_failed")
    output = stream.getvalue()
    assert "event=stage.fail" in output
    assert "stage=parse status=failed reason=parser_failed" in output  # existing test contract
    if fmt == "json":
        record = json.loads(output)
        assert record["event"] == "stage.fail" and record["stage"] == "parse"


# --- operation decorator ------------------------------------------------------------------------


def test_operation_takes_only_uuid_identifier_arguments() -> None:
    patient = uuid.uuid4()
    seen: dict[str, object] = {}

    @operation("test.op")
    def service(patient_id: uuid.UUID, document_id: object, note: str) -> None:
        context = current_context()
        assert context is not None
        seen.update(context.ids, op=context.operation)

    service(patient, SENTINEL, note=SENTINEL)
    assert seen == {"patient_id": str(patient), "op": "test.op"}  # the text "document_id" is not
    assert set(CONTEXT_ID_PARAMETERS) >= {"patient_id", "document_id"}


def test_operation_nests_under_the_callers_correlation_id() -> None:
    @operation("inner")
    def inner() -> str:
        context = current_context()
        assert context is not None and context.parent_operation == "outer"
        return context.correlation_id

    with log_context("outer") as outer:
        assert inner() == outer.correlation_id


def test_operation_keeps_the_signature_and_lets_errors_through() -> None:
    @operation("x")
    def f(patient_id: uuid.UUID) -> None:
        raise KeyError("k")

    with pytest.raises(KeyError):
        f(uuid.uuid4())
    with pytest.raises(TypeError):
        f()  # type: ignore[call-arg]
    assert f.__name__ == "f"
    assert current_context() is None


# --- LangGraph propagation ----------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _no_tracing(monkeypatch: pytest.MonkeyPatch) -> None:
    for name in prep_graph._TRACING_VARIABLES:
        monkeypatch.delenv(name, raising=False)


def test_graph_nodes_inherit_the_callers_correlation_id(env) -> None:  # noqa: F811
    _, store, gateway = env
    graph = prep_graph.build_graph(store=store, gateway=gateway, checkpointer=InMemorySaver())
    stream = io.StringIO()
    configure_logging("DEBUG", "json", stream=stream)
    with log_context("ui.rerun") as outer:
        out = prep_graph.start(P, PrepRequest(), graph=graph)
    lines = _json_lines(stream)
    steps = [line for line in lines if line.get("event") == events.GRAPH_STEP]
    assert {line["node"] for line in steps} >= {"enter", "prepare", "human_review"}
    # Every line of this execution carries the one correlation id of the UI action.
    assert {line.get("correlation_id") for line in lines} == {outer.correlation_id}
    assert all(line["parent_operation"].startswith("ui.rerun") for line in steps)
    prepare = next(line for line in steps if line["node"] == "prepare")
    assert prepare["patient_id"] == str(P)
    assert out.awaiting_review


def test_a_refused_workflow_action_logs_one_refusal_event_with_its_kind(env) -> None:  # noqa: F811
    from app.services import appointment_prep as svc
    from app.workflows.reasons import WorkflowError

    stream = io.StringIO()
    configure_logging("DEBUG", "json", stream=stream)
    with pytest.raises(WorkflowError) as caught:
        svc.cancel(P, uuid.uuid4(), 0, store=env[1])
    refusals = [r for r in _json_lines(stream) if r.get("event") == events.WORKFLOW_REFUSED]
    assert len(refusals) == 1
    assert refusals[0]["action"] == "cancel"
    assert refusals[0]["error_code"] == caught.value.kind
    assert refusals[0]["operation"] == "prep.cancel"
