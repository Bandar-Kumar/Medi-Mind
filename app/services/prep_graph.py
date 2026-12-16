"""Appointment preparation as a LangGraph graph (Phase 7; docs/PHASE_7_PLAN.md).

LangGraph orchestrates; it decides nothing clinical and writes nothing by itself:
- the deterministic domain logic stays in ``app.workflows`` (no LangGraph import there);
- every write, transaction, version lock, retry and validation stays in
  ``app.services.appointment_prep``; each node calls ONE whole service operation, so the
  compute-then-lock protocol is never split across nodes;
- ``workflow_runs`` in PostgreSQL stays authoritative. The checkpoint is a process-local cache
  (``InMemorySaver``): when it is missing (restart, other process), ``enter`` re-reads the run and
  pauses at ``human_review`` again, so nothing is lost.

Graph::

    START -> enter -+-> prepare -------+-> human_review  (interrupt: waits for the reviewer)
                    |                  +-> END            (failed / refused)
                    +-> human_review   (run awaiting review)
                    +-> END            (run approved, closed, running elsewhere, or an error)
    human_review -> validate_resume -+-> apply_decision -+-> human_review (new round / refused)
                                     |                   +-> END          (approved / closed)
                                     +-> enter  (decision for another round: reload, ask again)

State holds identifiers, hashes, statuses and the request (dates and section keys) only: never
evidence, excerpts, lines or export bytes. Exports are not graph steps: they are repeatable on an
approved run, change no status, and their bytes must stay in the Streamlit session (D28).
Logs carry identifiers, statuses and codes only.

Concurrency: ``start``, ``decide`` and ``forget`` hold one lock per graph thread (that is, per
patient), so operations on one patient's checkpoint run one at a time IN THIS PROCESS; other
patients are not blocked. Nothing here synchronises separate processes: across processes, and as
the authority in all cases, the service's compare-and-set and version locks decide.
"""

import functools
import logging
import os
import threading
import uuid
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, Final, Literal, TypedDict

from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.types import Command, interrupt
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.core import events
from app.core.events import log_event
from app.core.logging import log_context, operation
from app.services import appointment_prep as prep
from app.services.workflow_tools import EvidenceGateway
from app.workflows.contracts import PrepRequest
from app.workflows.reasons import RunStatus, WorkflowError

logger = logging.getLogger(__name__)

GRAPH_NAME: Final = "appointment-prep"
MAX_EXCLUSION_KEYS: Final = 500
_TRACING_VARIABLES: Final = (
    "LANGSMITH_TRACING",
    "LANGSMITH_TRACING_V2",
    "LANGCHAIN_TRACING",
    "LANGCHAIN_TRACING_V2",
)
_CLOSED: Final = frozenset(
    {RunStatus.APPROVED, RunStatus.REJECTED, RunStatus.FAILED, RunStatus.CANCELLED,
     RunStatus.STALE}
)  # fmt: skip


class PrepState(TypedDict, total=False):
    """The graph state. Identifiers, hashes and statuses only (it is checkpointed)."""

    patient_id: str
    run_id: str | None
    request: dict[str, Any] | None  # PrepRequest as JSON: dates and section keys
    status: str | None
    review_round: int | None
    draft_hash: str | None
    decision: dict[str, Any] | None  # the last validated ReviewDecision as JSON
    error_kind: str | None


class ReviewDecision(BaseModel):
    """What a reviewer sends to resume the paused graph. Validated twice: here against the paused
    state, then by the service against the saved run (ownership, status, round, draft hash,
    evidence version, exclusion set)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    action: Literal["approve", "reject", "cancel", "revise_exclusions"]
    run_id: uuid.UUID
    review_round: int = Field(ge=0)
    draft_hash: str = Field(min_length=1, max_length=128)
    exclude: frozenset[str] = Field(default=frozenset(), max_length=MAX_EXCLUSION_KEYS)
    restore: frozenset[str] = Field(default=frozenset(), max_length=MAX_EXCLUSION_KEYS)


@dataclass(frozen=True)
class GraphOutcome:
    run_id: uuid.UUID
    status: str
    review_round: int
    awaiting_review: bool
    # True only when this decision had already been saved before an unexpected exception in this
    # process (``decide``): nothing was written by this call, the status is the saved one.
    recovered: bool = False


def thread_id(patient_id: uuid.UUID) -> str:
    """One thread per patient: at most one run per patient is active (partial unique index), and
    the patient id is part of the key, so one patient's checkpoint is never another's."""
    return f"{GRAPH_NAME}:{patient_id}"


def _config(patient_id: uuid.UUID) -> dict[str, Any]:
    return {"configurable": {"thread_id": thread_id(patient_id)}}


_LOCKS: dict[str, threading.RLock] = {}
_LOCKS_GUARD: Final = threading.Lock()


@contextmanager
def _serialized(patient_id: uuid.UUID) -> Iterator[None]:
    """Hold this patient's graph-thread lock (in-process only). Re-entrant, so a nested call from
    the same Python thread cannot deadlock; the guard makes creating a lock race-free. One small
    lock per patient seen by this process is kept for the process lifetime."""
    key = thread_id(patient_id)
    with _LOCKS_GUARD:
        lock = _LOCKS.setdefault(key, threading.RLock())
    with lock:
        yield


def _run_fields(run: prep.RunRecord) -> PrepState:
    return {
        "run_id": str(run.id),
        "status": run.status,
        "review_round": run.review_round,
        "draft_hash": run.draft_hash,
    }


_RESET: Final[PrepState] = {
    "run_id": None, "request": None, "status": None, "review_round": None, "draft_hash": None,
    "decision": None, "error_kind": None,
}  # fmt: skip
# A run whose reload failed: no status, round or hash is kept, so routing can never pause the graph
# again on what an earlier read said (the run may be gone, or the database may say otherwise).
_UNREAD: Final[PrepState] = {"status": None, "review_round": None, "draft_hash": None}
# The saved status each final decision produces; used only to recognise a decision of this process
# that was saved before an unexpected exception (``decide``).
_ACTION_OUTCOME: Final = {
    "approve": RunStatus.APPROVED, "reject": RunStatus.REJECTED, "cancel": RunStatus.CANCELLED,
}  # fmt: skip


def _traced_node(
    name: str, node: Callable[[PrepState], PrepState]
) -> Callable[[PrepState], PrepState]:
    """Run a node inside a ``graph.<name>`` log context (PHASE_8_PLAN §11.2).

    When LangGraph runs the node with the caller's ``contextvars`` (the expected case), the node
    inherits the caller's correlation id. If it ever runs without them, the node gets its own
    context, and the persistent ``workflow_run_id`` still joins its lines to the caller's. Only
    identifiers and the node name are logged. ``interrupt`` (an exception) passes through.
    """

    @functools.wraps(node)
    def run(state: PrepState) -> PrepState:
        ids: dict[str, object] = {}
        for key, field in (("patient_id", "patient_id"), ("run_id", "workflow_run_id")):
            try:
                ids[field] = uuid.UUID(str(state.get(key)))
            except ValueError:
                pass
        with log_context(f"graph.{name}", **ids):
            log_event(logger, events.GRAPH_STEP, level=logging.DEBUG, node=name)
            return node(state)

    return run


def build_graph(
    *,
    store: prep.Store | None = None,
    gateway: EvidenceGateway | None = None,
    checkpointer: BaseCheckpointSaver | None = None,
) -> CompiledStateGraph:
    """Compile the graph. ``store``/``gateway`` are passed to the service only when given, so the
    service keeps its own defaults (production, or whatever a test patched in)."""
    with_store: dict[str, Any] = {} if store is None else {"store": store}
    with_both: dict[str, Any] = with_store | ({} if gateway is None else {"gateway": gateway})

    def _current(state: PrepState) -> prep.RunRecord:
        patient_id = uuid.UUID(state["patient_id"])
        return prep.history(patient_id, uuid.UUID(state["run_id"]), **with_store).run

    # --- nodes ------------------------------------------------------------------------------------

    def enter(state: PrepState) -> PrepState:
        """Start a run, or re-enter one from the database (the authoritative status).

        A refused reload clears the status, round and hash (``after_enter`` then ends the graph).
        A ``run_changed`` carried in from ``validate_resume`` becomes ``run_closed`` when the run
        turns out to be closed. Other exceptions propagate (the checkpoint stays mid-node, which
        ``decide`` never resumes)."""
        if state.get("run_id") is None:
            if state.get("request") is None:  # e.g. a resume without a checkpoint
                return {"error_kind": "run_changed"}
            return {"error_kind": None}
        try:
            run = _current(state)
        except WorkflowError as exc:
            return {**_UNREAD, "error_kind": exc.kind}
        carried = state.get("error_kind")
        if carried == "run_changed" and run.status in _CLOSED:
            carried = "run_closed"
        return {**_run_fields(run), "error_kind": carried}

    def prepare(state: PrepState) -> PrepState:
        """Round 0: ``start_preparation`` does compute-then-lock and validation in one call."""
        try:
            run = prep.start_preparation(
                uuid.UUID(state["patient_id"]),
                PrepRequest.model_validate(state["request"]),
                **with_both,
            )
        except WorkflowError as exc:
            return {"error_kind": exc.kind}
        return {**_run_fields(run), "error_kind": None}

    def human_review(state: PrepState) -> PrepState:
        """Pause until the reviewer decides. Only identifiers leave the graph; the UI shows the
        draft through ``appointment_prep.view_run``. Nothing before ``interrupt`` has side
        effects, because LangGraph re-runs this node from the top on resume."""
        value = interrupt(
            {
                "run_id": state["run_id"],
                "review_round": state["review_round"],
                "draft_hash": state["draft_hash"],
            }
        )
        return {"decision": value, "error_kind": None}

    def validate_resume(state: PrepState) -> PrepState:
        """Structural checks against the paused state. Not authorisation: the service decides."""
        try:
            decision = ReviewDecision.model_validate(state.get("decision"))
        except ValidationError:
            return {"decision": None, "error_kind": "invalid_decision"}
        if (
            str(decision.run_id) != state["run_id"]
            or decision.review_round != state["review_round"]
            or decision.draft_hash != state["draft_hash"]
        ):
            return {"decision": None, "error_kind": "run_changed"}
        return {"decision": decision.model_dump(mode="json"), "error_kind": None}

    def apply_decision(state: PrepState) -> PrepState:
        """One service call; the service re-checks everything under its own transactions."""
        decision = ReviewDecision.model_validate(state["decision"])
        patient_id = uuid.UUID(state["patient_id"])
        args = (patient_id, decision.run_id, decision.review_round)
        try:
            if decision.action == "approve":
                run = prep.approve(*args, decision.draft_hash, **with_both)
            elif decision.action == "reject":
                run = prep.reject(*args, decision.draft_hash, **with_store)
            elif decision.action == "cancel":
                run = prep.cancel(*args, **with_store)
            else:
                run = prep.revise_exclusions(
                    *args, decision.draft_hash, exclude=decision.exclude,
                    restore=decision.restore, **with_both,
                )  # fmt: skip
        except WorkflowError as exc:
            try:  # the refusal may have changed the run (e.g. stale): reload it
                fields = _run_fields(_current(state))
            except WorkflowError:  # unreadable: end; the next ``decide`` re-enters from the db
                fields = _UNREAD
            return {**fields, "decision": None, "error_kind": exc.kind}
        logger.info(
            "Review decision applied: patient_id=%s run_id=%s action=%s status=%s",
            patient_id, run.id, decision.action, run.status,
        )  # fmt: skip
        return {**_run_fields(run), "decision": None, "error_kind": None}

    # --- routing ----------------------------------------------------------------------------------

    def after_enter(state: PrepState) -> str:
        if state.get("run_id") is None:  # a new preparation (or a resume without a checkpoint)
            return END if state.get("error_kind") is not None else "prepare"
        if state.get("status") is None:  # the reload was refused
            return END
        return "human_review" if state.get("status") == RunStatus.AWAITING_REVIEW else END

    def after_prepare(state: PrepState) -> str:
        return "human_review" if state.get("status") == RunStatus.AWAITING_REVIEW else END

    def after_validate(state: PrepState) -> str:
        if state.get("error_kind") == "run_changed":
            return "enter"  # reload round and draft hash from the database, then ask again
        return "human_review" if state.get("error_kind") else "apply_decision"

    def after_decision(state: PrepState) -> str:
        return "human_review" if state.get("status") == RunStatus.AWAITING_REVIEW else END

    graph = StateGraph(PrepState)
    graph.add_node("enter", _traced_node("enter", enter))
    graph.add_node("prepare", _traced_node("prepare", prepare))
    graph.add_node("human_review", _traced_node("human_review", human_review))
    graph.add_node("validate_resume", _traced_node("validate_resume", validate_resume))
    graph.add_node("apply_decision", _traced_node("apply_decision", apply_decision))
    graph.add_edge(START, "enter")
    graph.add_conditional_edges("enter", after_enter, ["prepare", "human_review", END])
    graph.add_conditional_edges("prepare", after_prepare, ["human_review", END])
    graph.add_edge("human_review", "validate_resume")
    graph.add_conditional_edges(
        "validate_resume", after_validate, ["enter", "human_review", "apply_decision"]
    )
    graph.add_conditional_edges("apply_decision", after_decision, ["human_review", END])
    return graph.compile(checkpointer=checkpointer or InMemorySaver(), name=GRAPH_NAME)


@functools.cache
def default_graph() -> CompiledStateGraph:
    """The production graph: one per process, so its in-memory checkpoints are shared by all
    Streamlit sessions of this (single-user, local; ADR-013) app."""
    return build_graph()


# --- the API the UI calls -----------------------------------------------------------------------


def _refuse_tracing() -> None:
    """LangSmith tracing would send graph inputs to an external service: refuse to run."""
    for name in _TRACING_VARIABLES:
        if os.environ.get(name, "").strip().lower() in ("1", "true", "yes", "on"):
            raise WorkflowError("Graph tracing must be disabled", kind="tracing_enabled")


def _paused(graph: CompiledStateGraph, patient_id: uuid.UUID) -> PrepState | None:
    """The state when this patient's thread waits at ``human_review``; otherwise None."""
    snapshot = graph.get_state(_config(patient_id))
    if snapshot.next != ("human_review",) or not snapshot.interrupts:
        return None
    return snapshot.values


def _outcome(result: dict[str, Any]) -> GraphOutcome:
    if result.get("error_kind"):
        raise WorkflowError("The workflow refused this action", kind=result["error_kind"])
    return GraphOutcome(
        run_id=uuid.UUID(result["run_id"]),
        status=result["status"],
        review_round=result["review_round"],
        awaiting_review=bool(result.get("__interrupt__")),
    )


@operation("prep_graph.start")
def start(
    patient_id: uuid.UUID, request: PrepRequest, *, graph: CompiledStateGraph | None = None
) -> GraphOutcome:
    """Prepare round 0 and pause for review (or end: failed or refused)."""
    _refuse_tracing()
    g = graph or default_graph()
    state: PrepState = {
        **_RESET, "patient_id": str(patient_id), "request": request.model_dump(mode="json"),
    }  # fmt: skip
    with _serialized(patient_id):
        return _outcome(g.invoke(state, _config(patient_id)))


@operation("prep_graph.decide")
def decide(
    patient_id: uuid.UUID,
    run_id: uuid.UUID,
    *,
    action: str,
    review_round: int,
    draft_hash: str | None,
    exclude: Iterable[str] = (),
    restore: Iterable[str] = (),
    graph: CompiledStateGraph | None = None,
) -> GraphOutcome:
    """Resume the paused review with the reviewer's decision.

    A missing or mismatched checkpoint is never resumed (LangGraph would restart the graph with no
    input): the run is re-entered from the database first, which pauses it again when it is still
    awaiting review. The decision then goes through ``validate_resume`` and the service.
    """
    _refuse_tracing()
    g = graph or default_graph()
    try:
        decision = ReviewDecision(
            action=action, run_id=run_id, review_round=review_round,
            draft_hash=draft_hash or "", exclude=frozenset(exclude), restore=frozenset(restore),
        )  # fmt: skip
    except ValidationError:
        raise WorkflowError("This decision is not valid", kind="invalid_decision") from None
    config = _config(patient_id)
    with _serialized(patient_id):  # check-then-resume must not interleave with another caller
        paused = _paused(g, patient_id)
        if paused is None or paused.get("run_id") != str(run_id):
            # Never resume a missing or foreign checkpoint, nor one left mid-node by an exception
            # (``next == ("apply_decision",)``): re-enter from the database instead.
            in_flight = _in_flight(g, patient_id)
            state: PrepState = {**_RESET, "patient_id": str(patient_id), "run_id": str(run_id)}
            result = g.invoke(state, config)
            if result.get("error_kind"):
                _outcome(result)  # raises
            if _paused(g, patient_id) is None:
                if _was_saved(decision, in_flight, result):
                    logger.info(
                        "Review decision already saved: patient_id=%s run_id=%s action=%s",
                        patient_id, run_id, decision.action,
                    )  # fmt: skip
                    return GraphOutcome(
                        run_id=run_id, status=result["status"],
                        review_round=result["review_round"], awaiting_review=False,
                        recovered=True,
                    )  # fmt: skip
                kind = "run_closed" if result.get("status") in _CLOSED else "run_changed"
                raise WorkflowError("This preparation is not awaiting review", kind=kind)
        return _outcome(g.invoke(Command(resume=decision.model_dump(mode="json")), config))


def _in_flight(graph: CompiledStateGraph, patient_id: uuid.UUID) -> ReviewDecision | None:
    """The validated decision ``apply_decision`` was running when an exception stopped it; None
    when the thread is not stopped there (finished, paused, or no checkpoint after a restart)."""
    snapshot = graph.get_state(_config(patient_id))
    value = snapshot.values.get("decision") if snapshot.next == ("apply_decision",) else None
    if value is None:
        return None
    try:
        return ReviewDecision.model_validate(value)
    except ValidationError:
        return None


def _was_saved(
    decision: ReviewDecision, in_flight: ReviewDecision | None, result: dict[str, Any]
) -> bool:
    """True when THIS decision was in flight here and the database now shows its outcome for the
    same round and draft. Without that evidence (a restart, another action, another round) the
    caller reports the run as closed or changed instead."""
    return (
        in_flight is not None
        and in_flight == decision
        and decision.action in _ACTION_OUTCOME
        and result.get("status") == _ACTION_OUTCOME[decision.action]
        and result.get("review_round") == decision.review_round
        and result.get("draft_hash") == decision.draft_hash
    )


def forget(patient_id: uuid.UUID, *, graph: CompiledStateGraph | None = None) -> None:
    """Drop this patient's checkpoints (after history deletion). The database is unaffected."""
    g = graph or default_graph()
    if g.checkpointer is not None:
        with _serialized(patient_id):
            g.checkpointer.delete_thread(thread_id(patient_id))


def mermaid() -> str:
    """The graph as a Mermaid diagram (used to document the graph; no runtime role)."""
    return default_graph().get_graph().draw_mermaid()
