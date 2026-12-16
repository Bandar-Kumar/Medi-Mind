"""AppTest tests of the Phase 7 pages, the export session lifecycle (D28) and the UI hardening of
untrusted strings (Task 7.14a). No database: the workflow service runs on the in-memory fakes.

Limits (stated in docs/PHASE_7_PLAN.md §7.5C): AppTest inspects the elements a script produces in
one simulated session; it does not run a browser, so it cannot show what a real refresh, new tab
or reconnect does, nor whether a browser saved a file. Those need the owner's manual browser pass.
"""

import dataclasses
import functools
import logging
import re
import uuid
from pathlib import Path

import pytest
from langgraph.checkpoint.memory import InMemorySaver
from markdown_it import MarkdownIt
from sqlalchemy.exc import OperationalError
from streamlit.testing.v1 import AppTest

from app.services import appointment_prep as svc
from app.services import prep_graph, record_overview
from app.ui import workflow_views
from app.ui.safe_text import escape_label
from app.workflows.contracts import PrepRequest
from tests.test_ui import SCRIPT, _texts
from tests.test_ui import backend as ui_backend  # noqa: F401 (fixture)
from tests.test_workflows_domain import DOC_A, replace_fact, snapshot
from tests.workflow_fakes import FakeGateway, FakeStore, World

HOSTILE_NAME = (
    "[x](https://example.invalid) ![p](https://example.invalid/p.png) <b>b</b> :red[r] $m$"
)
ROOT = Path(__file__).resolve().parents[1]
DELIVERY_WORDS = ("downloaded", "delivered", "saved", "recovered", "restored", "up to date")


@pytest.fixture
def wf(ui_backend, monkeypatch):  # noqa: F811
    backend = ui_backend()
    world = World()
    for patient in backend.patients:
        world.write(patient.id, snapshot(patient_id=str(patient.id)))
    store = FakeStore(world)
    gateway = FakeGateway(world, store)
    from app.workflows.versions import code_versions

    monkeypatch.setattr(svc, "current_versions", lambda: code_versions("ref-test"))
    with_gateway = ("start_preparation", "view_run", "approve", "revise_exclusions", "authorize",
                    "evidence_state")  # fmt: skip
    store_only = ("reject", "cancel", "check_offer", "history", "runs", "delete_history")
    for name in with_gateway:
        original = getattr(svc, name)
        monkeypatch.setattr(svc, name, functools.partial(original, store=store, gateway=gateway))
    for name in store_only:
        original = getattr(svc, name)
        monkeypatch.setattr(svc, name, functools.partial(original, store=store))
    monkeypatch.setattr(
        record_overview, "overview",
        functools.partial(record_overview.overview, gateway=gateway),
    )  # fmt: skip
    return backend, world, store


def _page(page: str) -> AppTest:
    at = AppTest.from_file(SCRIPT, default_timeout=30)
    at.run()
    at.sidebar.radio[0].set_value(page).run()
    return at


def _click(at: AppTest, label: str) -> AppTest:
    (button,) = [b for b in at.button if b.label == label]
    button.click().run()
    return at


def _approved_run(at: AppTest) -> AppTest:
    _click(at, "Prepare")
    assert "Awaiting your review" in [s.value for s in at.subheader]
    _click(at, "Approve this summary")
    assert "Approved" in [s.value for s in at.subheader]
    return at


def _prepared(at: AppTest) -> dict:
    return (
        dict(at.session_state["prepared_exports"]) if "prepared_exports" in at.session_state else {}
    )


def _downloads(at: AppTest) -> list:
    return list(at.get("download_button"))


def _all_session_values(at: AppTest) -> list:
    """Every session-state value, one level of containers unpacked (the export store included)."""
    values = []
    for value in at.session_state.to_dict().values():
        values.append(value)
        if isinstance(value, dict):
            values.extend(value.values())
        elif isinstance(value, (list, tuple)):
            values.extend(value)
    return values


# --- pages ----------------------------------------------------------------------------------------


def test_record_overview_renders_lines_as_plain_text(wf) -> None:
    backend, _, _ = wf
    at = _page("Record overview")
    assert not at.exception
    lines = [t.value for t in at.text]
    assert any("Fictomol" in line for line in lines)
    assert any("Allergy status is not documented" in line for line in lines)


def test_prepare_review_approve_and_export_flow(wf) -> None:
    _, _, store = wf
    at = _approved_run(_page("Visit preparation"))
    _click(at, "Prepare a new export")
    assert not at.exception
    assert len(store.exports) == 1 and len(_prepared(at)) == 1
    assert len(_downloads(at)) == 1
    texts = _texts(at).lower()
    assert "snapshot as of" in texts and "file available in this session" in texts
    assert "does not record whether the file was downloaded" in texts


def test_exclusions_start_a_new_round(wf) -> None:
    _, _, store = wf
    at = _page("Visit preparation")
    _click(at, "Prepare")
    (picker,) = at.multiselect[1:]  # [0] is the sections picker of the start form
    picker.set_value(["fact:m1"]).run()
    _click(at, "Apply exclusions")
    assert not at.exception
    run = next(iter(store.runs.values()))
    assert run["review_round"] == 1 and run["status"] == "awaiting_review"


# --- reload after a refused or recovered decision (M2) -------------------------------------------


@pytest.fixture
def ui_graph(wf, monkeypatch):
    """A fresh graph for the page: the cached production graph would share checkpoints between
    tests. It calls the service functions ``wf`` patched onto the fakes."""
    graph = prep_graph.build_graph(checkpointer=InMemorySaver())
    monkeypatch.setattr(prep_graph, "default_graph", lambda: graph)
    return graph


def _infos(at: AppTest) -> list[str]:
    return [i.value for i in at.info]


# AppTest simulates the browser: it sends the widget event the frontend would send and runs the
# page in this process. Two AppTest instances are two sessions (tabs) sharing the process-level
# graph and the store, as real tabs do. Not covered: real browser timing, a click while a script is
# still running, real tabs. Those need the owner's manual browser check.


def _semantics_page() -> None:  # a standalone page for the Streamlit regression test below
    import streamlit as st

    shown = st.session_state.setdefault("round", 0)
    fired = st.session_state.setdefault("fired", [])

    def on_click(bound: int) -> None:
        fired.append(("callback", bound))

    if st.button("Decide", key=f"decide:{shown}", on_click=on_click, args=(shown,)):
        fired.append(("handler", shown))


def test_streamlit_runs_the_clicked_buttons_callback_with_its_rendered_arguments() -> None:
    """Pins the Streamlit behaviour the decision buttons rely on (``streamlit>=1.67`` has no upper
    bound): a click on a button rendered for round 0 runs its callback with round 0 even when the
    re-run renders round 1, and no round-1 widget inherits the click."""
    at = AppTest.from_function(_semantics_page, default_timeout=30)
    at.run()
    at.session_state["round"] = 1  # the run changed after the page was rendered
    at.button[0].click().run()
    assert at.session_state["fired"] == [("callback", 0)]


def _run_id(store) -> uuid.UUID:
    (run_id,) = store.runs
    return run_id


def _revise_in_another_session(store) -> AppTest:
    """Tab B applies an exclusion to the same run: round 0 -> round 1."""
    other = _page("Visit preparation")
    (picker,) = other.multiselect[1:]
    picker.set_value(["fact:m1"]).run()
    _click(other, "Apply exclusions")
    assert store.runs[_run_id(store)]["review_round"] == 1
    return other


@pytest.mark.parametrize(
    ("label", "decision", "status"),
    [("Approve this summary", "approve", "approved"), ("Reject", "reject", "rejected")],
)
def test_an_old_click_cannot_decide_a_newer_round(wf, ui_graph, label, decision, status) -> None:
    _, _, store = wf
    at = _page("Visit preparation")  # tab A
    _click(at, "Prepare")
    run_id = _run_id(store)
    _revise_in_another_session(store)  # tab B: round 1, never shown in tab A
    _click(at, label)  # tab A clicks the button it rendered for round 0
    assert not at.exception and not at.error
    assert [r.decision for r in store.reviews] == ["revise_exclusions"]  # nothing decided
    assert store.runs[run_id]["status"] == "awaiting_review"
    assert workflow_views.MESSAGES["stale_draft"] in _infos(at)
    assert at.multiselect(key=f"exclusions_{run_id}_1")  # tab A now shows round 1
    _click(at, label)  # an explicit decision on the draft now displayed
    assert store.runs[run_id]["status"] == status
    (review,) = [r for r in store.reviews if r.decision == decision]
    assert (review.review_round, review.draft_hash) == (1, store.runs[run_id]["draft_hash"])


def test_an_old_exclusion_change_is_refused(wf, ui_graph) -> None:
    _, _, store = wf
    at = _page("Visit preparation")
    _click(at, "Prepare")
    (picker,) = at.multiselect[1:]  # tab A picks on round 0 (itself a re-run: still round 0)
    picker.set_value(["fact:m1"]).run()
    _revise_in_another_session(store)  # then tab B creates round 1
    _click(at, "Apply exclusions")  # tab A applies the selection it made on round 0
    assert [r.decision for r in store.reviews] == ["revise_exclusions"]  # only tab B's
    assert store.runs[_run_id(store)]["review_round"] == 1
    assert workflow_views.MESSAGES["stale_draft"] in _infos(at)


def test_a_current_click_decides_exactly_the_displayed_draft(wf, ui_graph) -> None:
    _, _, store = wf
    at = _page("Visit preparation")
    _click(at, "Prepare")
    run_id = _run_id(store)
    shown_hash = store.runs[run_id]["draft_hash"]
    keys = {b.label: b.key for b in at.button}
    assert keys["Approve this summary"] == f"approve:{run_id}:awaiting_review:0:{shown_hash}"
    _click(at, "Approve this summary")
    assert not at.error and "Approved" in [s.value for s in at.subheader]
    (review,) = store.reviews
    assert (review.decision, review.review_round, review.draft_hash) == ("approve", 0, shown_hash)


def test_a_changed_draft_hash_in_the_same_round_refuses_the_old_click(wf, ui_graph) -> None:
    """SIMULATED: the service never changes a round's hash; the fake store is edited directly to
    prove the hash, not only the round, binds the decision."""
    _, _, store = wf
    at = _page("Visit preparation")
    _click(at, "Prepare")
    run_id = _run_id(store)
    store.runs[run_id]["draft_hash"] = "f" * 64
    _click(at, "Approve this summary")
    assert not at.exception and not at.error
    assert store.reviews == [] and store.runs[run_id]["status"] == "awaiting_review"
    assert workflow_views.MESSAGES["stale_draft"] in _infos(at)


def test_a_decision_is_bound_to_its_patient_and_run(wf, ui_graph) -> None:
    backend, _, store = wf
    at = _page("Visit preparation")
    _click(at, "Prepare")
    run_id = _run_id(store)
    foreign = workflow_views.Displayed(
        patient_id=backend.real.id, run_id=run_id, status="awaiting_review", review_round=0,
        draft_hash=store.runs[run_id]["draft_hash"],
    )  # fmt: skip
    for action in ("approve", "reject", "cancel"):
        with pytest.raises(svc.WorkflowError) as error:
            workflow_views._apply(foreign, action)
        assert error.value.kind == "run_not_found"
    with pytest.raises(svc.WorkflowError) as error:  # the running-cancel path reads first
        workflow_views._apply(dataclasses.replace(foreign, status="running"), "cancel")
    assert error.value.kind == "run_not_found"
    assert store.reviews == [] and store.runs[run_id]["status"] == "awaiting_review"
    assert workflow_views._decision_key("approve", foreign) != workflow_views._decision_key(
        "approve", dataclasses.replace(foreign, run_id=uuid.uuid4())
    )


def _shown_as_running(store, patient_id) -> tuple[uuid.UUID, str]:
    """A run whose preparation has not finished yet (the fake store is set back to ``running``)."""
    run = svc.start_preparation(patient_id, PrepRequest())
    draft_hash = store.runs[run.id]["draft_hash"]
    store.runs[run.id].update(status="running", draft_hash=None)
    return run.id, draft_hash


def test_an_old_cancel_of_a_running_run_cannot_cancel_the_review_prepared_since(wf) -> None:
    backend, _, store = wf
    run_id, draft_hash = _shown_as_running(store, backend.synthetic.id)
    at = _page("Visit preparation")
    assert "Being prepared" in [s.value for s in at.subheader]
    store.runs[run_id].update(status="awaiting_review", draft_hash=draft_hash)  # it finished
    _click(at, "Cancel this preparation")
    assert not at.exception and not at.error
    assert store.runs[run_id]["status"] == "awaiting_review" and store.reviews == []
    assert workflow_views.MESSAGES["stale_draft"] in _infos(at)
    assert "Awaiting your review" in [s.value for s in at.subheader]


def test_a_running_run_can_still_be_cancelled(wf) -> None:
    backend, _, store = wf
    run_id, _ = _shown_as_running(store, backend.synthetic.id)
    at = _page("Visit preparation")
    _click(at, "Cancel this preparation")
    assert not at.exception and not at.error
    assert store.runs[run_id]["status"] == "cancelled"


def test_the_displayed_status_reaches_the_cancellation_service(wf, monkeypatch) -> None:
    backend, _, store = wf
    run_id, _ = _shown_as_running(store, backend.synthetic.id)
    calls: list[dict] = []
    real_cancel = svc.cancel

    def spy(*args, **kwargs):
        calls.append(kwargs)
        return real_cancel(*args, **kwargs)

    monkeypatch.setattr(svc, "cancel", spy)
    at = _page("Visit preparation")
    _click(at, "Cancel this preparation")
    assert calls == [{"expected_status": "running"}]
    assert store.runs[run_id]["status"] == "cancelled"


def test_a_running_run_closed_meanwhile_is_shown_as_closed(wf) -> None:
    """L1: the notice says the run is closed, not that a draft changed."""
    backend, _, store = wf
    run_id, _ = _shown_as_running(store, backend.synthetic.id)
    at = _page("Visit preparation")
    store.runs[run_id].update(status="failed", closed_reason="interrupted")  # failed meanwhile
    _click(at, "Cancel this preparation")
    assert not at.exception and not at.error
    assert store.runs[run_id]["status"] == "failed" and store.reviews == []
    assert workflow_views.MESSAGES["run_closed"] in _infos(at)
    assert workflow_views.MESSAGES["stale_draft"] not in _infos(at)
    assert "Could not be prepared" in [s.value for s in at.subheader]


def test_an_old_cancel_cannot_cancel_a_newer_round(wf, ui_graph) -> None:
    """L2: the awaiting-review Cancel is bound to its round like Approve and Reject."""
    _, _, store = wf
    at = _page("Visit preparation")  # tab A
    _click(at, "Prepare")
    run_id = _run_id(store)
    _revise_in_another_session(store)  # tab B: round 1, never shown in tab A
    _click(at, "Cancel this preparation")  # tab A clicks the button it rendered for round 0
    assert not at.exception and not at.error
    assert [r.decision for r in store.reviews] == ["revise_exclusions"]  # nothing cancelled
    assert store.runs[run_id]["status"] == "awaiting_review"
    assert workflow_views.MESSAGES["stale_draft"] in _infos(at)
    _click(at, "Cancel this preparation")  # an explicit decision on round 1, now displayed
    assert store.runs[run_id]["status"] == "cancelled"
    assert [(r.decision, r.review_round) for r in store.reviews][-1] == ("cancel", 1)


# --- notices after a decision ---------------------------------------------------------------------


def test_a_notice_is_shown_once(wf, ui_graph, monkeypatch) -> None:
    at = _page("Visit preparation")
    _click(at, "Prepare")

    def refused(*args, **kwargs):
        raise svc.WorkflowError("refused", kind="records_busy")

    monkeypatch.setattr(prep_graph, "decide", refused)
    _click(at, "Approve this summary")
    assert workflow_views.MESSAGES["records_busy"] in [e.value for e in at.error]
    at.run()
    assert not at.error and "workflow_notice" not in at.session_state


def test_a_recovered_decision_is_reported_as_done_with_the_current_state(
    wf, ui_graph, monkeypatch
) -> None:
    _, _, store = wf
    at = _page("Visit preparation")
    _click(at, "Prepare")

    def saved_before_a_crash(patient_id, run_id, *, review_round, draft_hash, **kwargs):
        svc.approve(patient_id, run_id, review_round, draft_hash)
        return prep_graph.GraphOutcome(run_id, "approved", review_round, False, recovered=True)

    monkeypatch.setattr(prep_graph, "decide", saved_before_a_crash)
    _click(at, "Approve this summary")
    assert not at.exception and not at.error
    assert workflow_views.MESSAGES["already_decided"] in _infos(at)
    assert "Approved" in [s.value for s in at.subheader]
    assert [r.decision for r in store.reviews] == ["approve"]


def test_after_a_crash_following_the_save_the_next_interaction_shows_the_saved_state(
    wf, ui_graph, monkeypatch
) -> None:
    _, _, store = wf
    at = _page("Visit preparation")
    _click(at, "Prepare")
    real, calls = svc.approve, []

    def commit_then_crash(*args, **kwargs):
        calls.append(1)
        real(*args, **kwargs)
        raise RuntimeError("connection lost")

    monkeypatch.setattr(svc, "approve", commit_then_crash)
    _click(at, "Approve this summary")
    # The callback ran before the page: the failure is reported AND the saved state is shown.
    assert "This action could not be completed. Try again." in [e.value for e in at.error]
    assert "Approved" in [s.value for s in at.subheader]
    at.run()
    assert not at.exception and not at.error
    assert "Approved" in [s.value for s in at.subheader]
    assert calls == [1] and [r.decision for r in store.reviews] == ["approve"]


def test_a_run_closed_elsewhere_is_shown_as_closed_and_nothing_is_decided(wf, ui_graph) -> None:
    backend, _, store = wf
    at = _page("Visit preparation")
    _click(at, "Prepare")
    run_id = _run_id(store)
    svc.cancel(backend.synthetic.id, run_id, 0)  # closed outside this page
    _click(at, "Approve this summary")  # the click this page rendered
    assert not at.exception and not at.error
    assert workflow_views.MESSAGES["run_closed"] in _infos(at)
    assert "Cancelled" in [s.value for s in at.subheader]
    assert [r.decision for r in store.reviews] == ["cancel"]
    assert "Start a new one" not in _texts(at)


def test_every_refusal_kind_has_a_fixed_message() -> None:
    """Every ``kind=`` the graph, the service or the repository can raise has a UI message."""
    sources = (
        ROOT / "app" / "services" / "prep_graph.py",
        ROOT / "app" / "services" / "appointment_prep.py",
        ROOT / "app" / "records" / "workflows.py",
    )
    kinds = {
        k for path in sources for k in re.findall(r'kind="([a-z_]+)"', path.read_text("utf-8"))
    }
    assert kinds and kinds <= set(workflow_views.MESSAGES), kinds - set(workflow_views.MESSAGES)


# --- export lifecycle (D28) --------------------------------------------------------------------


def test_L12_fourth_export_evicts_the_oldest_and_keeps_its_audit_row(wf) -> None:
    _, _, store = wf
    at = _approved_run(_page("Visit preparation"))
    for _ in range(4):
        _click(at, "Prepare a new export")
    first = store.exports[0].id
    prepared = _prepared(at)
    assert len(store.exports) == 4  # every authorisation row remains
    assert set(prepared) == {str(e.id) for e in store.exports[1:]}
    assert str(first) not in prepared
    assert all(getattr(v, "export_id", None) != first for v in _all_session_values(at))
    assert len(_downloads(at)) == 3
    assert f"Export ref {str(first)[:8]}: authorised snapshot" in _texts(at)
    assert "file not available in this session" in _texts(at)
    for entry in prepared.values():
        assert svc.check_offer(entry.patient_id, entry.run_id, entry.export_id, entry.data).ok


def test_L12b_a_failed_fourth_authorisation_evicts_nothing(wf, monkeypatch) -> None:
    at = _approved_run(_page("Visit preparation"))
    for _ in range(3):
        _click(at, "Prepare a new export")
    before = set(_prepared(at))

    def busy(*args, **kwargs):
        raise svc.WorkflowError("busy", kind="records_busy")

    monkeypatch.setattr(svc, "authorize", busy)
    _click(at, "Prepare a new export")
    assert set(_prepared(at)) == before
    assert "Your records are being updated" in _texts(at)


def test_L13_patient_switch_deletes_other_patients_bytes(wf) -> None:
    backend, _, store = wf
    at = _approved_run(_page("Visit preparation"))
    _click(at, "Prepare a new export")
    _click(at, "Prepare a new export")
    data = [e.data for e in _prepared(at).values()]
    assert len(data) == 2
    at.sidebar.selectbox[0].set_value(str(backend.real.id)).run()
    assert _prepared(at) == {}
    for value in _all_session_values(at):  # nothing reachable holds the other patient's bytes
        assert not isinstance(value, bytes) or value not in data
        assert getattr(value, "patient_id", None) != backend.synthetic.id
    at.sidebar.selectbox[0].set_value(str(backend.synthetic.id)).run()
    assert _prepared(at) == {} and _downloads(at) == []
    assert _texts(at).count("file not available in this session") == 2
    run = next(r for r in store.runs.values() if r["patient_id"] == backend.synthetic.id)
    export_id = store.exports[0].id
    assert not svc.check_offer(backend.real.id, run["id"], export_id, data[0]).ok


def test_L5_bytes_stay_offerable_after_evidence_changes_and_state_is_shown_separately(wf) -> None:
    backend, world, _ = wf
    at = _approved_run(_page("Visit preparation"))
    _click(at, "Prepare a new export")
    patient = backend.synthetic.id
    world.write(patient, replace_fact(world.snapshots[patient], "m1", review_status="verified"))
    at.run()
    assert len(_downloads(at)) == 1  # authorised snapshot, check_offer passes
    texts = _texts(at)
    assert "records have changed since approval" in texts
    assert "a new export can't be made from this approval" in texts
    assert [b for b in at.button if b.label == "Prepare a new export"] == []


def test_L6_tampered_session_bytes_are_deleted_not_offered(wf) -> None:
    at = _approved_run(_page("Visit preparation"))
    _click(at, "Prepare a new export")
    (key,) = _prepared(at)
    store = at.session_state["prepared_exports"]
    store[key] = store[key].model_copy(update={"data": store[key].data + b"tampered"})
    at.run()
    assert _prepared(at) == {} and _downloads(at) == []


# --- review finding L6 (Phase 7 LangGraph review): a database error in the export check ----------
# Not the export-lifecycle "L6" above: that series is PHASE_7_PLAN's test ids.

SENTINEL_SECRET = "host=db.invalid password=REVIEW-L6-SENTINEL"


class _Captured(logging.Handler):
    """Records of the workflow-views logger, kept as LogRecords (nothing is printed)."""

    def __init__(self) -> None:
        super().__init__(level=logging.DEBUG)
        self.records: list[logging.LogRecord] = []

    def emit(self, record: logging.LogRecord) -> None:
        self.records.append(record)


@pytest.fixture
def captured_log():
    handler = _Captured()
    logger = workflow_views.logger
    previous = logger.level
    logger.addHandler(handler)
    logger.setLevel(logging.DEBUG)
    try:
        yield handler
    finally:
        logger.removeHandler(handler)
        logger.setLevel(previous)


def _failing_get_export(monkeypatch, store, error: Exception) -> dict:
    """Make the fake store's ``get_export`` (reached only through ``check_offer``) raise."""
    real = store.get_export
    switch = {"fail": True}

    def get_export(patient_id, export_id):  # noqa: ANN001, ANN202
        if switch["fail"]:
            raise error
        return real(patient_id, export_id)

    monkeypatch.setattr(store, "get_export", get_export)
    return switch


def _db_error() -> OperationalError:
    return OperationalError("SELECT export", {"id": "x"}, Exception(SENTINEL_SECRET))


def test_review_l6_db_error_in_export_check_keeps_the_page_and_the_file(
    wf, monkeypatch, captured_log
) -> None:
    _, _, store = wf
    at = _approved_run(_page("Visit preparation"))
    _click(at, "Prepare a new export")
    (key,) = _prepared(at)
    _failing_get_export(monkeypatch, store, _db_error())
    at.run()
    assert not at.exception
    assert workflow_views.NOT_AVAILABLE in _texts(at)
    assert _downloads(at) == []
    assert list(_prepared(at)) == [key]  # kept: a transient error says nothing about the file
    assert [b for b in at.button if b.label == "Delete workflow history"]  # rendered after it
    failures = [r for r in captured_log.records if "Prepared export check failed" in r.msg]
    assert failures, "the database error was not logged"
    for record in captured_log.records:
        message = record.getMessage()
        assert "REVIEW-L6-SENTINEL" not in message and "SELECT export" not in message
        assert record.exc_info is None
        assert not any(isinstance(arg, BaseException) for arg in record.args or ())
    assert "error_class=OperationalError" in failures[0].getMessage()
    assert "REVIEW-L6-SENTINEL" not in _texts(at)


def test_review_l6_file_is_offered_again_after_the_db_error_clears(wf, monkeypatch) -> None:
    _, _, store = wf
    at = _approved_run(_page("Visit preparation"))
    _click(at, "Prepare a new export")
    switch = _failing_get_export(monkeypatch, store, _db_error())
    at.run()
    assert _downloads(at) == []
    switch["fail"] = False
    at.run()
    assert not at.exception
    assert len(_downloads(at)) == 1


def test_review_l6_non_database_errors_still_propagate(wf, monkeypatch) -> None:
    _, _, store = wf
    at = _approved_run(_page("Visit preparation"))
    _click(at, "Prepare a new export")
    _failing_get_export(monkeypatch, store, RuntimeError("not a database error"))
    at.run()
    assert at.exception  # not swallowed by the database-error handling


def test_L7_and_L8_wording_and_a_new_session(wf) -> None:
    at = _approved_run(_page("Visit preparation"))
    _click(at, "Prepare a new export")
    first = _texts(at).lower()
    fresh = _page("Visit preparation")  # a new AppTest = a new session (refresh simulation)
    assert _prepared(fresh) == {} and _downloads(fresh) == []
    assert "file not available in this session" in _texts(fresh)
    for text in (first, _texts(fresh).lower()):
        for word in DELIVERY_WORDS:
            assert word not in text.replace("whether the file was downloaded", ""), word


def test_L11_deleting_history_removes_rows_and_session_bytes(wf) -> None:
    _, _, store = wf
    at = _approved_run(_page("Visit preparation"))
    _click(at, "Prepare a new export")
    at.checkbox(key="confirm_delete_history").check().run()
    _click(at, "Delete workflow history")
    assert store.exports == [] and _prepared(at) == {}


# --- Task 7.14a: untrusted strings --------------------------------------------------------------

CORPUS = [
    "[x](https://example.invalid)",
    "![pixel](https://example.invalid/p.png)",
    "<img src=x onerror=alert(1)>",
    "<script>alert(1)</script>",
    "**bold** _it_ ~~s~~ `code`",
    ":red[red] :material/home: :smile: $x^2$",
    "# heading\n- list\n> quote",
    "<https://example.invalid/auto>",
    "zero​width‮bidi\x00nul",
]


@pytest.mark.parametrize("value", CORPUS)
def test_escape_label_makes_untrusted_text_inert(value) -> None:
    escaped = escape_label(value)
    assert "\n" not in escaped and "‮" not in escaped and "\x00" not in escaped
    tokens = list(MarkdownIt("commonmark").parse(escaped))
    kinds = {t.type for t in tokens} | {c.type for t in tokens for c in (t.children or [])}
    assert not kinds & {"link_open", "image", "html_inline", "html_block", "heading_open",
                        "bullet_list_open", "blockquote_open", "strong_open", "em_open",
                        "code_inline"}  # fmt: skip
    for directive in (":red[", ":material/", ":smile:"):
        assert directive not in escaped
    assert not re.search(r"(?<!\\)\$", escaped)  # every $ (Streamlit maths) is escaped


def test_hostile_patient_name_is_escaped_on_the_copilot_page(wf) -> None:
    backend, _, _ = wf
    hostile = dataclasses.replace(backend.synthetic, display_name=HOSTILE_NAME)
    backend.patients[0] = backend.synthetic = hostile
    at = _page("Copilot")
    markdown = "\n".join(m.value for m in at.markdown)
    assert HOSTILE_NAME not in markdown
    assert escape_label(HOSTILE_NAME) in markdown


def test_hostile_document_names_never_reach_markdown_on_workflow_pages(wf) -> None:
    backend, world, _ = wf
    patient = backend.synthetic.id
    snap = world.snapshots[patient]
    renamed = tuple(dataclasses.replace(d, name=HOSTILE_NAME) if d.id == DOC_A else d
                    for d in snap.documents)  # fmt: skip
    world.write(patient, dataclasses.replace(snap, documents=renamed))
    for page in ("Record overview", "Visit preparation"):
        at = _page(page)
        if page == "Visit preparation":
            _click(at, "Prepare")
        markdown = [m.value for m in at.markdown] + [c.value for c in at.caption]
        assert all(HOSTILE_NAME not in m for m in markdown), page
        assert all(HOSTILE_NAME not in e.label for e in at.expander), page
        assert any(HOSTILE_NAME in t.value for t in at.text), page  # shown, as plain text


def test_the_overview_never_offers_an_unchecked_patient(wf) -> None:
    at = _page("Record overview")
    assert not at.exception
    assert uuid.UUID(str(at.session_state["patient_id"]))
