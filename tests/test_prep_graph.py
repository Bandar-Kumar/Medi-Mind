"""The LangGraph orchestration of appointment preparation, with in-memory fakes.

They pin what the graph adds and what it must not change: the graph structure and routing,
interrupt/resume, re-entry from the database when the checkpoint is gone, invalid and stale
resumes, patient isolation, repeated decisions, in-process serialisation of concurrent callers,
recovery after an unexpected exception, and that state never holds clinical text. Every decision
still goes through ``appointment_prep`` (its own tests pin the protocol itself).
"""

import json
import logging
import threading

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from sqlalchemy.exc import OperationalError

from app.services import appointment_prep as svc
from app.services import prep_graph
from app.workflows.contracts import PrepRequest
from app.workflows.reasons import WorkflowError
from tests.test_appointment_prep_service import OTHER, P, env  # noqa: F401
from tests.test_workflows_domain import replace_fact


@pytest.fixture
def graph(env):  # noqa: F811
    _, store, gateway = env
    return prep_graph.build_graph(store=store, gateway=gateway, checkpointer=InMemorySaver())


@pytest.fixture(autouse=True)
def _no_tracing(monkeypatch):
    for name in prep_graph._TRACING_VARIABLES:
        monkeypatch.delenv(name, raising=False)


def _decide(graph, run, action, patient=P, **kw):
    return prep_graph.decide(
        patient, run.run_id, action=action, review_round=run.review_round,
        draft_hash=kw.pop("draft_hash", _hash(graph, patient)), graph=graph, **kw,
    )  # fmt: skip


def _hash(graph, patient=P):
    return graph.get_state(prep_graph._config(patient)).values.get("draft_hash")


# --- structure ------------------------------------------------------------------------------------


def test_the_graph_has_the_documented_nodes_and_edges(graph) -> None:
    drawn = graph.get_graph()
    assert set(drawn.nodes) == {
        "__start__", "__end__", "enter", "prepare", "human_review", "validate_resume",
        "apply_decision",
    }  # fmt: skip
    edges = {(e.source, e.target) for e in drawn.edges}
    assert {
        ("__start__", "enter"), ("enter", "prepare"), ("enter", "human_review"),
        ("enter", "__end__"), ("prepare", "human_review"), ("prepare", "__end__"),
        ("human_review", "validate_resume"), ("validate_resume", "apply_decision"),
        ("validate_resume", "enter"), ("validate_resume", "human_review"),
        ("apply_decision", "human_review"), ("apply_decision", "__end__"),
    } == edges  # fmt: skip


# --- start, interrupt, resume ---------------------------------------------------------------------


def test_start_prepares_and_pauses_for_review(env, graph) -> None:  # noqa: F811
    _, store, _ = env
    out = prep_graph.start(P, PrepRequest(), graph=graph)
    assert out.awaiting_review and out.status == "awaiting_review" and out.review_round == 0
    state = graph.get_state(prep_graph._config(P))
    assert state.next == ("human_review",)
    draft_hash = store.runs[out.run_id]["draft_hash"]
    assert state.interrupts[0].value == {
        "run_id": str(out.run_id), "review_round": 0, "draft_hash": draft_hash,
    }  # fmt: skip


def test_approve_resumes_and_ends(env, graph) -> None:  # noqa: F811
    _, store, _ = env
    run = prep_graph.start(P, PrepRequest(), graph=graph)
    out = _decide(graph, run, "approve")
    assert (out.status, out.awaiting_review) == ("approved", False)
    assert graph.get_state(prep_graph._config(P)).next == ()
    assert [r.decision for r in store.reviews] == ["approve"]


def test_reject_and_cancel_end_the_run(env, graph) -> None:  # noqa: F811
    run = prep_graph.start(P, PrepRequest(), graph=graph)
    assert _decide(graph, run, "reject").status == "rejected"
    run = prep_graph.start(P, PrepRequest(), graph=graph)
    assert _decide(graph, run, "cancel").status == "cancelled"


def test_revising_exclusions_loops_back_to_review_with_a_new_round(env, graph) -> None:  # noqa: F811
    _, store, _ = env
    run = prep_graph.start(P, PrepRequest(), graph=graph)
    key = sorted(store.drafts[(run.run_id, 0)].manifest["excludable"])[0]
    out = _decide(graph, run, "revise_exclusions", exclude=[key])
    assert (out.status, out.review_round, out.awaiting_review) == ("awaiting_review", 1, True)
    assert _decide(graph, out, "approve").status == "approved"


# --- resume validation ----------------------------------------------------------------------------


def test_a_decision_for_an_old_round_is_refused_and_the_review_reloaded(env, graph) -> None:  # noqa: F811
    _, store, _ = env
    run = prep_graph.start(P, PrepRequest(), graph=graph)
    old_hash = _hash(graph)
    key = sorted(store.drafts[(run.run_id, 0)].manifest["excludable"])[0]
    _decide(graph, run, "revise_exclusions", exclude=[key])
    with pytest.raises(WorkflowError) as error:
        _decide(graph, run, "approve", draft_hash=old_hash)  # round 0, as a stale tab would
    assert error.value.kind == "run_changed"
    assert store.runs[run.run_id]["status"] == "awaiting_review"
    assert not [r for r in store.reviews if r.decision == "approve"]
    paused = graph.get_state(prep_graph._config(P))
    assert paused.next == ("human_review",) and paused.values["review_round"] == 1


def test_a_wrong_draft_hash_never_reaches_the_service(env, graph, monkeypatch) -> None:  # noqa: F811
    run = prep_graph.start(P, PrepRequest(), graph=graph)
    monkeypatch.setattr(svc, "approve", lambda *a, **k: pytest.fail("service reached"))
    with pytest.raises(WorkflowError) as error:
        _decide(graph, run, "approve", draft_hash="0" * 64)
    assert error.value.kind == "run_changed"


def test_malformed_decisions_are_refused(graph) -> None:
    run = prep_graph.start(P, PrepRequest(), graph=graph)
    for bad in ({"action": "delete"}, {"review_round": -1}, {"draft_hash": ""}):
        kw = {"action": "approve", "review_round": 0, "draft_hash": _hash(graph)} | bad
        with pytest.raises(WorkflowError) as error:
            prep_graph.decide(P, run.run_id, graph=graph, **kw)
        assert error.value.kind == "invalid_decision"


def test_invalid_exclusions_are_refused_by_the_service_and_review_continues(env, graph) -> None:  # noqa: F811
    run = prep_graph.start(P, PrepRequest(), graph=graph)
    with pytest.raises(WorkflowError) as error:
        _decide(graph, run, "revise_exclusions", exclude=["fact:not-in-this-draft"])
    assert error.value.kind == "invalid_exclusions"
    assert graph.get_state(prep_graph._config(P)).next == ("human_review",)
    assert _decide(graph, run, "approve").status == "approved"


def test_changed_evidence_makes_the_approval_stale_through_the_graph(env, graph) -> None:  # noqa: F811
    world, store, _ = env
    run = prep_graph.start(P, PrepRequest(), graph=graph)
    world.write(P, replace_fact(world.snapshots[P], "m1", review_status="verified"))
    out = _decide(graph, run, "approve")
    assert (out.status, out.awaiting_review) == ("stale", False)
    assert store.runs[run.run_id]["closed_reason"] == "evidence_changed"
    assert not [r for r in store.reviews if r.decision == "approve"]


# --- re-entry, idempotency, isolation -------------------------------------------------------------


def test_a_lost_checkpoint_is_rebuilt_from_the_database(env) -> None:  # noqa: F811
    _, store, gateway = env
    first = prep_graph.build_graph(store=store, gateway=gateway, checkpointer=InMemorySaver())
    run = prep_graph.start(P, PrepRequest(), graph=first)
    draft_hash = store.runs[run.run_id]["draft_hash"]
    restarted = prep_graph.build_graph(store=store, gateway=gateway, checkpointer=InMemorySaver())
    assert restarted.get_state(prep_graph._config(P)).values == {}
    out = prep_graph.decide(
        P, run.run_id, action="approve", review_round=0, draft_hash=draft_hash, graph=restarted
    )
    assert out.status == "approved"
    assert len(store.runs) == 1  # re-entry never starts a new preparation


def test_a_repeated_decision_is_refused_and_writes_nothing(env, graph) -> None:  # noqa: F811
    _, store, _ = env
    run = prep_graph.start(P, PrepRequest(), graph=graph)
    draft_hash = _hash(graph)
    _decide(graph, run, "approve", draft_hash=draft_hash)
    with pytest.raises(WorkflowError) as error:
        _decide(graph, run, "approve", draft_hash=draft_hash)
    assert error.value.kind == "run_closed"
    assert len(store.reviews) == 1


def test_another_patient_cannot_resume_or_re_enter_a_run(env, graph) -> None:  # noqa: F811
    _, store, _ = env
    run = prep_graph.start(P, PrepRequest(), graph=graph)
    with pytest.raises(WorkflowError) as error:
        _decide(graph, run, "approve", patient=OTHER, draft_hash=_hash(graph))
    assert error.value.kind == "run_not_found"
    assert store.runs[run.run_id]["status"] == "awaiting_review"
    assert prep_graph.thread_id(P) != prep_graph.thread_id(OTHER)
    assert graph.get_state(prep_graph._config(OTHER)).next == ()


def test_a_second_active_run_is_refused(graph) -> None:
    prep_graph.start(P, PrepRequest(), graph=graph)
    with pytest.raises(WorkflowError) as error:
        prep_graph.start(P, PrepRequest(), graph=graph)
    assert error.value.kind == "run_active"


def test_forget_drops_only_the_checkpoint(env, graph) -> None:  # noqa: F811
    _, store, _ = env
    run = prep_graph.start(P, PrepRequest(), graph=graph)
    prep_graph.forget(P, graph=graph)
    assert graph.get_state(prep_graph._config(P)).values == {}
    assert store.runs[run.run_id]["status"] == "awaiting_review"


# --- what the checkpoint holds ---------------------------------------------------------------


def test_checkpointed_state_holds_identifiers_only(env, graph) -> None:  # noqa: F811
    world, store, _ = env
    run = prep_graph.start(P, PrepRequest(), graph=graph)
    _decide(graph, run, "approve")
    dumped = json.dumps(
        [s.values for s in graph.get_state_history(prep_graph._config(P))], default=str
    )
    for fact in world.snapshots[P].facts:
        assert fact.excerpt not in dumped
    for document in world.snapshots[P].documents:
        assert not document.name or document.name not in dumped
    allowed = set(prep_graph.PrepState.__annotations__)
    for state in graph.get_state_history(prep_graph._config(P)):
        assert set(state.values) <= allowed


def test_tracing_must_be_off(monkeypatch, graph) -> None:
    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    with pytest.raises(WorkflowError) as error:
        prep_graph.start(P, PrepRequest(), graph=graph)
    assert error.value.kind == "tracing_enabled"


# --- concurrency (in-process serialisation per patient thread) ---------------------------------


class _Gate:
    """Wraps a service function: records calls and how many run at once, and holds the first
    caller inside until released, so a second caller can be started while the first is busy."""

    def __init__(self, real):
        self.real, self.calls, self.active, self.peak = real, 0, 0, 0
        self.inside, self.release = threading.Event(), threading.Event()
        self._count = threading.Lock()

    def __call__(self, *args, **kwargs):
        with self._count:
            self.calls += 1
            self.active += 1
            self.peak = max(self.peak, self.active)
        self.inside.set()
        self.release.wait(5)
        try:
            return self.real(*args, **kwargs)
        finally:
            with self._count:
                self.active -= 1


def _in_thread(results, name, call):
    def target():
        try:
            results[name] = call()
        except WorkflowError as exc:
            results[name] = exc.kind

    worker = threading.Thread(target=target, daemon=True)
    worker.start()
    return worker


def _linear(graph, patient=P) -> bool:
    """No checkpoint has two children: the thread's history never forked."""
    parents = [
        s.parent_config["configurable"]["checkpoint_id"]
        for s in graph.get_state_history(prep_graph._config(patient))
        if s.parent_config
    ]
    return len(parents) == len(set(parents))


def test_two_tabs_deciding_at_once_one_wins(env, graph, monkeypatch) -> None:  # noqa: F811
    """The loser waits for the lock, never reaches the approval service, and writes nothing."""
    _, store, _ = env
    run = prep_graph.start(P, PrepRequest(), graph=graph)
    draft_hash = store.runs[run.run_id]["draft_hash"]
    gate = _Gate(svc.approve)
    monkeypatch.setattr(svc, "approve", gate)
    decide = lambda: prep_graph.decide(  # noqa: E731
        P, run.run_id, action="approve", review_round=0, draft_hash=draft_hash, graph=graph
    )
    results: dict = {}
    first = _in_thread(results, "first", decide)
    assert gate.inside.wait(5)
    second = _in_thread(results, "second", decide)
    second.join(0.3)
    assert second.is_alive()  # waiting for the patient's lock, not inside the service
    gate.release.set()
    first.join(5)
    second.join(5)
    assert results["first"].status == "approved"
    assert results["second"] in ("run_closed", "run_changed")
    assert (gate.calls, gate.peak) == (1, 1)  # the loser never reached the approval service
    assert [r.decision for r in store.reviews] == ["approve"]
    assert store.exports == []
    final = graph.get_state(prep_graph._config(P))
    assert final.next == () and final.values["status"] == "approved"
    assert _linear(graph)


def test_concurrent_starts_create_one_run(env, graph, monkeypatch) -> None:  # noqa: F811
    """One run is created, the other start is refused, and the review stays reachable."""
    _, store, _ = env
    gate = _Gate(svc.start_preparation)
    monkeypatch.setattr(svc, "start_preparation", gate)
    start = lambda: prep_graph.start(P, PrepRequest(), graph=graph)  # noqa: E731
    results: dict = {}
    first = _in_thread(results, "first", start)
    assert gate.inside.wait(5)
    second = _in_thread(results, "second", start)
    second.join(0.3)
    assert second.is_alive()
    gate.release.set()
    first.join(5)
    second.join(5)
    assert gate.peak == 1
    assert results["first"].status == "awaiting_review" and results["second"] == "run_active"
    assert len(store.runs) == 1
    assert _linear(graph)
    # The refused start ended the thread; the run is re-entered from the database and decided once.
    run = results["first"]
    draft_hash = store.runs[run.run_id]["draft_hash"]
    out = prep_graph.decide(
        P, run.run_id, action="approve", review_round=0, draft_hash=draft_hash, graph=graph
    )
    assert out.status == "approved" and len(store.reviews) == 1


def test_forget_waits_for_a_running_start_and_the_run_survives(env, graph, monkeypatch) -> None:  # noqa: F811
    _, store, _ = env
    gate = _Gate(svc.start_preparation)
    monkeypatch.setattr(svc, "start_preparation", gate)
    results: dict = {}
    starting = _in_thread(results, "start", lambda: prep_graph.start(P, PrepRequest(), graph=graph))
    assert gate.inside.wait(5)
    forgetting = _in_thread(results, "forget", lambda: prep_graph.forget(P, graph=graph))
    forgetting.join(0.3)
    assert forgetting.is_alive()  # waits for the start to finish
    gate.release.set()
    starting.join(5)
    forgetting.join(5)
    assert graph.get_state(prep_graph._config(P)).values == {}  # forget ran last
    run = results["start"]
    assert store.runs[run.run_id]["status"] == "awaiting_review"
    draft_hash = store.runs[run.run_id]["draft_hash"]
    out = prep_graph.decide(
        P, run.run_id, action="approve", review_round=0, draft_hash=draft_hash, graph=graph
    )
    assert out.status == "approved"


def test_other_patients_are_not_blocked(env, graph, monkeypatch) -> None:  # noqa: F811
    gate = _Gate(svc.start_preparation)
    monkeypatch.setattr(svc, "start_preparation", gate)
    results: dict = {}
    blocked = _in_thread(results, "P", lambda: prep_graph.start(P, PrepRequest(), graph=graph))
    assert gate.inside.wait(5)
    other = _in_thread(results, "OTHER", lambda: prep_graph.forget(OTHER, graph=graph))
    other.join(5)
    assert not other.is_alive()  # finished while P's start was still held
    gate.release.set()
    blocked.join(5)


# --- recovery after an unexpected exception ------------------------------------------------------


def _commit_then_crash(monkeypatch, action, calls):
    """Patch the service so ``action`` saves the decision, then raises (the reply is lost)."""
    real = getattr(svc, action)

    def commit_then_crash(*args, **kwargs):
        calls.append(action)
        real(*args, **kwargs)  # the decision is saved ...
        raise RuntimeError("connection lost")  # ... and then the process loses the reply

    monkeypatch.setattr(svc, action, commit_then_crash)


def _decide_saved(graph, run_id, action, draft_hash):
    return prep_graph.decide(
        P, run_id, action=action, review_round=0, draft_hash=draft_hash, graph=graph
    )


@pytest.mark.parametrize("action", ["approve", "reject", "cancel"])
def test_a_crash_after_commit_is_never_replayed(env, graph, monkeypatch, action) -> None:  # noqa: F811
    _, store, _ = env
    run = prep_graph.start(P, PrepRequest(), graph=graph)
    draft_hash = store.runs[run.run_id]["draft_hash"]
    calls: list[str] = []
    _commit_then_crash(monkeypatch, action, calls)
    with pytest.raises(RuntimeError):
        _decide_saved(graph, run.run_id, action, draft_hash)
    assert graph.get_state(prep_graph._config(P)).next == ("apply_decision",)  # the hazard

    reads = []
    monkeypatch.setattr(
        svc, "history", lambda *a, _h=svc.history, **k: reads.append(1) or _h(*a, **k)
    )
    out = _decide_saved(graph, run.run_id, action, draft_hash)  # same click again
    expected = {"approve": "approved", "reject": "rejected", "cancel": "cancelled"}[action]
    # The saved outcome is reported as such, not as an error, and nothing is written again.
    assert (out.status, out.recovered, out.awaiting_review) == (expected, True, False)
    assert calls == [action]  # the interrupted node was not resumed: no second service call
    assert reads  # re-entered through ``enter``, which reads the saved run
    assert store.runs[run.run_id]["status"] == expected
    assert [r.decision for r in store.reviews] == [action]
    assert graph.get_state(prep_graph._config(P)).next == ()


def test_a_different_action_after_a_crash_is_still_refused(env, graph, monkeypatch) -> None:  # noqa: F811
    _, store, _ = env
    run = prep_graph.start(P, PrepRequest(), graph=graph)
    draft_hash = store.runs[run.run_id]["draft_hash"]
    _commit_then_crash(monkeypatch, "approve", [])
    with pytest.raises(RuntimeError):
        _decide_saved(graph, run.run_id, "approve", draft_hash)
    with pytest.raises(WorkflowError) as error:
        _decide_saved(graph, run.run_id, "cancel", draft_hash)  # not the decision in flight
    assert error.value.kind == "run_closed"
    assert store.runs[run.run_id]["status"] == "approved"
    assert [r.decision for r in store.reviews] == ["approve"]


def test_after_a_restart_a_saved_decision_cannot_be_claimed(env, graph, monkeypatch) -> None:  # noqa: F811
    _, store, gateway = env
    run = prep_graph.start(P, PrepRequest(), graph=graph)
    draft_hash = store.runs[run.run_id]["draft_hash"]
    _commit_then_crash(monkeypatch, "approve", [])
    with pytest.raises(RuntimeError):
        _decide_saved(graph, run.run_id, "approve", draft_hash)
    restarted = prep_graph.build_graph(store=store, gateway=gateway, checkpointer=InMemorySaver())
    with pytest.raises(WorkflowError) as error:  # no in-flight evidence survives a restart
        _decide_saved(restarted, run.run_id, "approve", draft_hash)
    assert error.value.kind == "run_closed"
    assert [r.decision for r in store.reviews] == ["approve"]


# --- a reload that fails ends the graph (M1) -----------------------------------------------------


def _raises(exc):
    def raising(*args, **kwargs):
        raise exc

    return raising


def _patched(monkeypatch, **replacements):
    """Patch service functions; return a callable that restores exactly those (``undo`` would
    also revert the ``env`` fixture's own patches)."""
    originals = {name: getattr(svc, name) for name in replacements}
    for name, replacement in replacements.items():
        monkeypatch.setattr(svc, name, replacement)
    return lambda: [monkeypatch.setattr(svc, n, f) for n, f in originals.items()]


@pytest.mark.parametrize("kind", ["run_not_found", "records_busy"])
def test_a_failed_reload_after_a_mismatched_decision_ends_the_graph(
    env,  # noqa: F811
    graph,
    monkeypatch,
    kind,
) -> None:
    _, store, _ = env
    run = prep_graph.start(P, PrepRequest(), graph=graph)
    draft_hash = _hash(graph)
    restore = _patched(
        monkeypatch,
        history=_raises(WorkflowError("refused", kind=kind)),
        approve=lambda *a, **k: pytest.fail("service reached"),
    )
    with pytest.raises(WorkflowError) as error:  # round 1 does not exist: validate -> enter
        prep_graph.decide(
            P, run.run_id, action="approve", review_round=1, draft_hash=draft_hash, graph=graph
        )
    assert error.value.kind == kind
    state = graph.get_state(prep_graph._config(P))
    assert state.next == () and state.values["status"] is None  # not paused on an unread run

    restore()  # the real service again
    out = prep_graph.decide(
        P, run.run_id, action="approve", review_round=0, draft_hash=draft_hash, graph=graph
    )
    assert out.status == "approved"  # re-entered from the database in the same click
    assert [r.decision for r in store.reviews] == ["approve"]


@pytest.mark.parametrize("kind", ["run_not_found", "records_busy"])
def test_a_refused_decision_whose_reload_fails_ends_the_graph(
    env,  # noqa: F811
    graph,
    monkeypatch,
    kind,
) -> None:
    _, store, _ = env
    run = prep_graph.start(P, PrepRequest(), graph=graph)
    draft_hash = _hash(graph)
    restore = _patched(
        monkeypatch,
        approve=_raises(WorkflowError("refused", kind=kind)),
        history=_raises(WorkflowError("refused", kind=kind)),
    )
    with pytest.raises(WorkflowError) as error:
        _decide_saved(graph, run.run_id, "approve", draft_hash)
    assert error.value.kind == kind  # the service's refusal
    state = graph.get_state(prep_graph._config(P))
    assert state.next == () and state.values["status"] is None  # not paused on an unread run

    restore()
    assert _decide_saved(graph, run.run_id, "approve", draft_hash).status == "approved"
    assert [r.decision for r in store.reviews] == ["approve"]


@pytest.mark.parametrize("where", ["enter", "apply_decision"])
def test_a_database_exception_during_a_reload_never_pauses_the_graph(
    env,  # noqa: F811
    graph,
    monkeypatch,
    where,
) -> None:
    """A database outage reaches the graph as a raw SQLAlchemy exception, not a WorkflowError: it
    propagates, the checkpoint stays mid-node, and the next decision re-enters from the db."""
    _, store, _ = env
    run = prep_graph.start(P, PrepRequest(), graph=graph)
    draft_hash = _hash(graph)
    unavailable = _raises(OperationalError("SELECT 1", {}, ConnectionError("database unavailable")))
    if where == "enter":  # a mismatched round goes validate -> enter, which reloads
        bad_round = 1
        restore = _patched(monkeypatch, history=unavailable)
    else:  # the service refuses, then apply_decision reloads
        bad_round = 0
        restore = _patched(
            monkeypatch,
            history=unavailable,
            approve=_raises(WorkflowError("busy", kind="records_busy")),
        )
    with pytest.raises(OperationalError):
        prep_graph.decide(
            P, run.run_id, action="approve", review_round=bad_round, draft_hash=draft_hash,
            graph=graph,
        )  # fmt: skip
    assert graph.get_state(prep_graph._config(P)).next == (where,)  # mid-node, never paused
    assert prep_graph._paused(graph, P) is None

    restore()
    assert _decide_saved(graph, run.run_id, "approve", draft_hash).status == "approved"
    assert [r.decision for r in store.reviews] == ["approve"]


def test_a_mismatched_decision_on_a_closed_run_reports_run_closed(env, graph) -> None:  # noqa: F811
    _, store, _ = env
    run = prep_graph.start(P, PrepRequest(), graph=graph)
    draft_hash = _hash(graph)
    svc.cancel(P, run.run_id, 0, store=store)  # closed outside the graph; the checkpoint lags
    with pytest.raises(WorkflowError) as error:
        prep_graph.decide(
            P, run.run_id, action="approve", review_round=1, draft_hash=draft_hash, graph=graph
        )
    assert error.value.kind == "run_closed"  # not "run_changed": the run is closed
    assert graph.get_state(prep_graph._config(P)).next == ()


def test_a_crash_before_any_write_is_recovered_with_one_decision(env, graph, monkeypatch) -> None:  # noqa: F811
    _, store, _ = env
    run = prep_graph.start(P, PrepRequest(), graph=graph)
    draft_hash = store.runs[run.run_id]["draft_hash"]
    real, calls = svc.approve, []

    def crash(*args, **kwargs):
        calls.append("crash")
        raise RuntimeError("database unavailable")

    monkeypatch.setattr(svc, "approve", crash)
    decide = lambda: prep_graph.decide(  # noqa: E731
        P, run.run_id, action="approve", review_round=0, draft_hash=draft_hash, graph=graph
    )
    with pytest.raises(RuntimeError):
        decide()
    assert store.runs[run.run_id]["status"] == "awaiting_review" and store.reviews == []
    monkeypatch.setattr(svc, "approve", lambda *a, **k: calls.append("real") or real(*a, **k))
    assert decide().status == "approved"
    assert calls == ["crash", "real"]
    assert [r.decision for r in store.reviews] == ["approve"]
    assert graph.get_state(prep_graph._config(P)).next == ()


# --- UI checkpoint cleanup ---------------------------------------------------------------------


def test_checkpoint_cleanup_failure_is_swallowed_and_logged_by_class_only(
    monkeypatch, caplog
) -> None:
    from app.ui import workflow_views

    def broken(patient_id, **kwargs):
        raise RuntimeError(f"internal detail {patient_id}")

    monkeypatch.setattr(prep_graph, "forget", broken)
    with caplog.at_level(logging.WARNING):
        workflow_views.forget_checkpoints(P)  # must not raise: the deletion already succeeded
    assert "error_class=RuntimeError" in caplog.text
    assert "internal detail" not in caplog.text and str(P) not in caplog.text
