"""Service tests of the Phase 7 workflow with in-memory fakes (no database).

They pin the service's protocol: compute-then-lock with a shared 3-attempt budget, staleness,
rounds and exclusions, cancellation, export authorisation, ``check_offer`` scope and the hash
semantics of D29. The same scenarios run against PostgreSQL 18 in
``tests/integration/test_record_versions_integration.py`` and ``test_workflows_restart.py``.
"""

import dataclasses
import json
import uuid

import pytest

from app.services import appointment_prep as svc
from app.workflows.contracts import PrepRequest
from app.workflows.reasons import WorkflowError
from tests.test_workflows_domain import DOC_A, Pages, _fact, _med, replace_fact, snapshot
from tests.workflow_fakes import FakeGateway, FakeStore, World

P = uuid.UUID(int=1001)
OTHER = uuid.UUID(int=1002)


@pytest.fixture
def env(monkeypatch):
    world = World()
    world.write(P, snapshot())
    world.write(OTHER, snapshot(patient_id=str(OTHER)))
    store = FakeStore(world)
    gateway = FakeGateway(world, store)
    monkeypatch.setattr(svc, "current_versions", lambda: _versions())
    return world, store, gateway


def _versions():
    from app.workflows.versions import code_versions

    return code_versions("ref-test")


def _start(env, request=None):
    _, store, gateway = env
    return svc.start_preparation(P, request or PrepRequest(), store=store, gateway=gateway)


def _approve(env, run):
    _, store, gateway = env
    return svc.approve(P, run.id, run.review_round, run.draft_hash, store=store, gateway=gateway)


def _write(world, patient, snap):
    world.write(patient, snap)


# --- prepare ------------------------------------------------------------------------------------


def test_prepare_reaches_review_and_stores_no_medical_text(env) -> None:
    world, store, _ = env
    run = _start(env)
    assert run.status == "awaiting_review" and run.review_round == 0
    manifest = store.drafts[(run.id, 0)].manifest
    dumped = json.dumps(manifest)
    free_text = ("name_raw", "name_norm", "substance_raw", "description_raw", "analyte_name")
    for fact in world.snapshots[P].facts:  # hard gate: no medical text in workflow rows
        assert fact.excerpt not in dumped
        for name in free_text:
            value = fact.values.get(name)
            if isinstance(value, str):
                assert value not in dumped, name
    for document in world.snapshots[P].documents:
        assert document.name not in dumped
    assert [s.step for _, s in store.steps] == ["gather", "validate"]


def test_one_active_run_per_patient(env) -> None:
    _start(env)
    with pytest.raises(WorkflowError) as error:
        _start(env)
    assert error.value.kind == "run_active"


def test_T30_writer_between_queries_is_retried_never_mixed(env) -> None:
    world, store, gateway = env
    base = world.snapshots[P]
    changed = replace_fact(base, "m1", values=_med("Fictomol", "750"))
    fired = []

    def writer(patient):
        if not fired:
            fired.append(1)
            world.write(patient, changed)

    gateway.between_queries = writer
    run = _start(env)
    assert run.status == "awaiting_review"
    assert gateway.calls == 2  # attempt 1 discarded (v2 != v1), attempt 2 consistent
    assert run.record_version == world.versions[P]
    from app.workflows import fingerprint

    expected = fingerprint.evidence_hashes(changed, PrepRequest(), frozenset(), _versions())
    assert run.evidence_fingerprint == expected["evidence_fingerprint"]


def test_T30b_writer_on_every_attempt_exhausts_the_budget(env) -> None:
    world, store, gateway = env
    gateway.between_queries = lambda patient: world.write(patient, world.snapshots[patient])
    run = _start(env)
    assert (run.status, run.closed_reason) == ("failed", "records_busy")
    assert gateway.calls == 3


def test_T30d_writer_between_v2_and_the_lock_is_retried(env) -> None:
    world, store, gateway = env
    store.before_lock = lambda patient: world.write(patient, world.snapshots[patient])
    run = _start(env)
    assert run.status == "awaiting_review"
    assert run.record_version == world.versions[P]
    assert gateway.calls == 2


def test_an_invalid_citation_withholds_the_draft(env) -> None:
    world, _, _ = env
    snap = world.snapshots[P]
    pages = dict(snap.page_texts)
    pages[(DOC_A, 1)] = "tampered"
    world.write(P, dataclasses.replace(snap, page_texts=pages))
    run = _start(env)
    assert (run.status, run.closed_reason) == ("failed", "validation_failed")


# --- view, approval and staleness -----------------------------------------------------------------


def test_view_shows_lines_and_a_current_state(env) -> None:
    _, store, gateway = env
    run = _start(env)
    view = svc.view_run(P, run.id, store=store, gateway=gateway)
    assert view.state.state == "current" and view.lines
    assert any(key == "fact:m1" for key, _ in view.excludable)


def test_approval_records_the_version_fingerprint_and_draft(env) -> None:
    world, store, _ = env
    run = _start(env)
    approved = _approve(env, run)
    assert approved.status == "approved"
    (review,) = store.reviews
    assert review.decision == "approve" and review.record_version == world.versions[P]
    assert review.draft_hash == run.draft_hash


def test_T1_in_scope_change_before_approval_makes_the_run_stale(env) -> None:
    world, _, _ = env
    run = _start(env)
    _write(world, P, replace_fact(world.snapshots[P], "m1", review_status="verified"))
    result = _approve(env, run)
    assert (result.status, result.closed_reason) == ("stale", "evidence_changed")
    assert "medications" in result.changed_sections


def test_T1b_out_of_scope_change_still_approves_at_the_new_version(env) -> None:
    world, store, _ = env
    request = PrepRequest(sections=frozenset({"medications"}))
    run = _start(env, request)
    pages = Pages()
    lab = _fact(pages, "l9", DOC_A, "observation", "Na 140", {"analyte_name": "Sodium"})
    snap = world.snapshots[P]
    _write(world, P, dataclasses.replace(snap, facts=(*snap.facts, lab)))
    result = _approve(env, run)
    assert result.status == "approved"
    assert store.reviews[-1].record_version == world.versions[P] > run.record_version


def test_T1_concurrent_writer_at_the_lock_retries_and_then_decides(env) -> None:
    world, store, _ = env
    run = _start(env)
    changed = replace_fact(world.snapshots[P], "m1", review_status="verified")
    store.before_lock = lambda patient: world.write(patient, changed)
    result = _approve(env, run)
    assert (result.status, result.closed_reason) == ("stale", "evidence_changed")


def test_R11_a_change_to_an_excluded_item_makes_the_pending_review_stale(env) -> None:
    world, store, gateway = env
    run = _start(env)
    run = svc.revise_exclusions(P, run.id, 0, run.draft_hash, exclude={"fact:m1"},
                                store=store, gateway=gateway)  # fmt: skip
    assert run.status == "awaiting_review" and run.review_round == 1
    _write(world, P, replace_fact(world.snapshots[P], "m1", values=_med("Fictomol", "900")))
    view = svc.view_run(P, run.id, store=store, gateway=gateway)
    assert view.run.status == "stale" and view.state.state == "changed"


def test_source_deletion_is_source_deleted(env) -> None:
    world, _, _ = env
    run = _start(env)
    snap = world.snapshots[P]
    _write(world, P, dataclasses.replace(snap, facts=tuple(f for f in snap.facts if f.id != "m1")))
    result = _approve(env, run)
    assert (result.status, result.closed_reason) == ("stale", "source_deleted")


def test_a_code_version_change_is_version_changed(env, monkeypatch) -> None:
    run = _start(env)
    monkeypatch.setattr(svc, "current_versions", lambda: {**_versions(), "templates": "t-2"})
    result = _approve(env, run)
    assert (result.status, result.closed_reason) == ("stale", "version_changed")


def test_approval_needs_the_displayed_round_and_draft(env) -> None:
    run = _start(env)
    _, store, gateway = env
    with pytest.raises(WorkflowError) as error:
        svc.approve(P, run.id, 0, "0" * 64, store=store, gateway=gateway)
    assert error.value.kind == "run_changed"


def test_approval_retry_budget_is_shared_and_ends_in_records_busy(env) -> None:
    world, store, gateway = env
    run = _start(env)
    gateway.between_queries = lambda patient: world.write(patient, world.snapshots[patient])
    with pytest.raises(WorkflowError) as error:
        _approve(env, run)
    assert error.value.kind == "records_busy"
    assert store.get_run(P, run.id).status == "awaiting_review"  # no state change


# --- rounds, exclusions, cancellation ------------------------------------------------------------


def test_revise_exclusions_starts_a_new_round_and_the_old_round_cannot_be_approved(env) -> None:
    _, store, gateway = env
    run = _start(env)
    old_hash = run.draft_hash
    revised = svc.revise_exclusions(P, run.id, 0, old_hash, exclude={"fact:m1"},
                                    store=store, gateway=gateway)  # fmt: skip
    assert revised.review_round == 1 and revised.draft_hash != old_hash
    with pytest.raises(WorkflowError):
        svc.approve(P, run.id, 0, old_hash, store=store, gateway=gateway)
    restored = svc.revise_exclusions(P, run.id, 1, revised.draft_hash, restore={"fact:m1"},
                                     store=store, gateway=gateway)  # fmt: skip
    assert restored.review_round == 2 and restored.draft_hash == old_hash
    decisions = [(r.review_round, r.decision) for r in store.reviews]
    assert decisions == [(0, "revise_exclusions"), (1, "revise_exclusions")]
    assert store.reviews[0].exclusion_revision["added"] == ["fact:m1"]
    assert store.reviews[1].exclusion_revision["removed"] == ["fact:m1"]


def test_exclusions_must_be_valid_and_not_a_no_op(env) -> None:
    _, store, gateway = env
    run = _start(env)
    for kwargs in ({"exclude": {"notice:identity"}}, {"restore": {"fact:m1"}}, {}):
        with pytest.raises(WorkflowError) as error:
            svc.revise_exclusions(P, run.id, 0, run.draft_hash, store=store, gateway=gateway,
                                  **kwargs)  # fmt: skip
        assert error.value.kind == "invalid_exclusions"


def test_cancel_closes_the_run_for_good(env) -> None:
    _, store, gateway = env
    run = _start(env)
    cancelled = svc.cancel(P, run.id, 0, store=store)
    assert (cancelled.status, cancelled.closed_reason) == ("cancelled", "cancelled")
    with pytest.raises(WorkflowError) as error:
        svc.approve(P, run.id, 0, run.draft_hash, store=store, gateway=gateway)
    assert error.value.kind == "run_closed"
    with pytest.raises(WorkflowError):
        svc.cancel(P, run.id, 0, store=store)


def test_approve_against_cancel_race_one_wins(env) -> None:
    _, store, gateway = env
    run = _start(env)
    svc.cancel(P, run.id, 0, store=store)  # the other session won the compare-and-set
    with pytest.raises(WorkflowError) as error:
        svc.approve(P, run.id, 0, run.draft_hash, store=store, gateway=gateway)
    assert error.value.kind in ("run_closed", "run_changed")


def test_reject(env) -> None:
    _, store, _ = env
    run = _start(env)
    result = svc.reject(P, run.id, 0, run.draft_hash, store=store)
    assert (result.status, result.closed_reason) == ("rejected", "rejected")


def test_another_patient_cannot_see_or_decide_a_run(env) -> None:
    _, store, gateway = env
    run = _start(env)
    for call in (
        lambda: svc.view_run(OTHER, run.id, store=store, gateway=gateway),
        lambda: svc.approve(OTHER, run.id, 0, run.draft_hash, store=store, gateway=gateway),
        lambda: svc.cancel(OTHER, run.id, 0, store=store),
    ):
        with pytest.raises(WorkflowError) as error:
            call()
        assert error.value.kind == "run_not_found"


# --- cancellation bound to the displayed status ---------------------------------------------------


def _shown_running(env):
    """A run displayed while still ``running``: the fake store is set back to before the draft
    was finalised. The returned record keeps the hash the finalisation produces."""
    _, store, _ = env
    run = _start(env)
    store.runs[run.id].update(status="running", draft_hash=None)
    return run


def _finish(store, run) -> None:
    """What finalising the preparation does: ``running`` -> ``awaiting_review``, same round."""
    store.runs[run.id].update(status="awaiting_review", draft_hash=run.draft_hash)


class _FinishesAfterRead:
    """The store, with the preparation finishing between the service's read and its write."""

    def __init__(self, store, run) -> None:  # noqa: ANN001
        self._store, self._run = store, run

    def __getattr__(self, name: str):  # noqa: ANN204
        return getattr(self._store, name)

    def get_run(self, patient_id, run_id):  # noqa: ANN001, ANN201
        record = self._store.get_run(patient_id, run_id)
        _finish(self._store, self._run)
        return record


@pytest.mark.parametrize("shown", ["running", "awaiting_review"])
def test_cancel_with_the_displayed_status(env, shown) -> None:
    _, store, _ = env
    run = _shown_running(env) if shown == "running" else _start(env)
    result = svc.cancel(P, run.id, 0, expected_status=shown, store=store)
    assert (result.status, result.closed_reason) == ("cancelled", "cancelled")
    assert [(r.decision, r.review_round) for r in store.reviews] == [("cancel", 0)]


def test_a_cancel_shown_as_running_cannot_cancel_the_review_prepared_since(env) -> None:
    """The RUNNING -> AWAITING_REVIEW race: the preparation finished after the page was shown."""
    _, store, _ = env
    run = _shown_running(env)
    _finish(store, run)
    with pytest.raises(WorkflowError) as error:
        svc.cancel(P, run.id, 0, expected_status="running", store=store)
    assert error.value.kind == "run_changed"
    assert store.runs[run.id]["status"] == "awaiting_review"
    assert store.reviews == []  # no cancellation written


def test_a_cancel_shown_as_awaiting_review_is_refused_for_a_running_run(env) -> None:
    _, store, _ = env
    run = _shown_running(env)
    with pytest.raises(WorkflowError) as error:
        svc.cancel(P, run.id, 0, expected_status="awaiting_review", store=store)
    assert error.value.kind == "run_changed"
    assert store.runs[run.id]["status"] == "running" and store.reviews == []


@pytest.mark.parametrize("expected", [None, "running"])
def test_a_transition_between_the_read_and_the_write_is_refused(env, expected) -> None:
    """The compare-and-set, not the read, decides (the fake store applies the same condition as
    the repository's single ``UPDATE ... WHERE status = ...``; PostgreSQL: integration test)."""
    _, store, _ = env
    run = _shown_running(env)
    with pytest.raises(WorkflowError) as error:
        svc.cancel(P, run.id, 0, expected_status=expected, store=_FinishesAfterRead(store, run))
    assert error.value.kind == "run_changed"
    assert store.runs[run.id]["status"] == "awaiting_review" and store.reviews == []


def test_cancel_without_an_expected_status_behaves_as_before(env) -> None:
    """Omitted: the status read by the service is required, so a review prepared since is
    cancelled. Callers that display a status must pass it."""
    _, store, _ = env
    running = _shown_running(env)
    assert svc.cancel(P, running.id, 0, store=store).status == "cancelled"
    awaiting = _start(env)
    assert svc.cancel(P, awaiting.id, 0, store=store).status == "cancelled"
    shown_running = _shown_running(env)
    _finish(store, shown_running)
    assert svc.cancel(P, shown_running.id, 0, store=store).status == "cancelled"


def test_a_closed_run_is_refused_as_closed_whatever_status_was_shown(env) -> None:
    _, store, _ = env
    run = _shown_running(env)
    store.runs[run.id].update(status="failed", closed_reason="interrupted")
    with pytest.raises(WorkflowError) as error:
        svc.cancel(P, run.id, 0, expected_status="running", store=store)
    assert error.value.kind == "run_closed"
    assert store.runs[run.id]["status"] == "failed" and store.reviews == []


@pytest.mark.parametrize("expected", ["approved", "cancelled", "stale", "", "RUNNING"])
def test_an_expected_status_that_cannot_be_cancelled_is_a_programming_error(env, expected) -> None:
    _, store, _ = env
    run = _start(env)
    with pytest.raises(ValueError):
        svc.cancel(P, run.id, 0, expected_status=expected, store=store)
    assert store.runs[run.id]["status"] == "awaiting_review" and store.reviews == []


def test_an_expected_status_does_not_reach_another_patients_run(env) -> None:
    _, store, _ = env
    run = _shown_running(env)
    with pytest.raises(WorkflowError) as error:
        svc.cancel(OTHER, run.id, 0, expected_status="running", store=store)
    assert error.value.kind == "run_not_found"
    assert store.runs[run.id]["status"] == "running" and store.reviews == []


# --- exports (D26, D28, D29) ---------------------------------------------------------------------


def _approved(env, request=None):
    run = _start(env, request)
    return _approve(env, run)


def _export(env, run, seq=0):
    _, store, gateway = env
    return svc.authorize(P, run.id, prepared_seq=seq, store=store, gateway=gateway)


def test_L2_unchanged_evidence_new_export_has_new_id_and_content_hash_same_body(env) -> None:
    _, store, _ = env
    run = _approved(env)
    e1, e2 = _export(env, run, 0), _export(env, run, 1)
    r1, r2 = store.exports
    assert e1.export_id != e2.export_id and r1.verified_at <= r2.verified_at
    assert (r1.evidence_fingerprint, r1.draft_hash, r1.body_hash, r1.record_version) == (
        r2.evidence_fingerprint, r2.draft_hash, r2.body_hash, r2.record_version)  # fmt: skip
    assert r1.content_hash != r2.content_hash
    assert r1.content_hash == svc.content_hash(e1.data)


def test_L3_out_of_scope_insert_keeps_F_draft_and_body(env) -> None:
    world, store, _ = env
    run = _approved(env, PrepRequest(sections=frozenset({"medications"})))
    _export(env, run, 0)
    pages = Pages()
    lab = _fact(pages, "l9", DOC_A, "observation", "Na 140", {"analyte_name": "Sodium"})
    snap = world.snapshots[P]
    _write(world, P, dataclasses.replace(snap, facts=(*snap.facts, lab)))
    _export(env, run, 1)
    r1, r3 = store.exports
    assert (r1.evidence_fingerprint, r1.draft_hash, r1.body_hash) == (
        r3.evidence_fingerprint, r3.draft_hash, r3.body_hash)  # fmt: skip
    assert r3.record_version > r1.record_version and r3.content_hash != r1.content_hash


def test_L3b_rename_changes_body_and_content_but_not_F_or_draft(env) -> None:
    world, store, _ = env
    run = _approved(env)
    _export(env, run, 0)
    snap = world.snapshots[P]
    renamed = tuple(dataclasses.replace(d, name="renamed.pdf") if d.id == DOC_A else d
                    for d in snap.documents)  # fmt: skip
    _write(world, P, dataclasses.replace(snap, documents=renamed))
    _export(env, run, 1)
    r1, r2 = store.exports
    assert (r1.evidence_fingerprint, r1.draft_hash) == (r2.evidence_fingerprint, r2.draft_hash)
    assert r1.body_hash != r2.body_hash and r1.content_hash != r2.content_hash


def test_L4_in_scope_change_refuses_new_exports_and_keeps_old_rows(env) -> None:
    world, store, _ = env
    run = _approved(env)
    _export(env, run, 0)
    _write(world, P, replace_fact(world.snapshots[P], "m1", review_status="verified"))
    with pytest.raises(svc.ExportRefused) as error:
        _export(env, run, 1)
    assert error.value.state.state == "changed"
    assert len(store.exports) == 1  # gate (l): no row; the old authorisation is untouched


def test_L5_check_offer_is_independent_of_later_evidence_changes(env) -> None:
    world, store, gateway = env
    run = _approved(env)
    prepared = _export(env, run)
    _write(world, P, replace_fact(world.snapshots[P], "m1", review_status="verified"))
    calls = gateway.calls
    check = svc.check_offer(P, run.id, prepared.export_id, prepared.data, store=store)
    assert check.ok and gateway.calls == calls  # gate (q): no evidence read
    state = svc.evidence_state(P, run.id, store=store, gateway=gateway)
    assert state.state == "changed"  # shown separately; the snapshot stays offerable


def test_L6_check_offer_rejects_tampering_other_patients_and_other_runs(env) -> None:
    _, store, _ = env
    run = _approved(env)
    prepared = _export(env, run)
    assert svc.check_offer(P, run.id, prepared.export_id, prepared.data + b"x",
                           store=store).reason == "hash_mismatch"  # fmt: skip
    assert svc.check_offer(OTHER, run.id, prepared.export_id, prepared.data,
                           store=store).reason == "no_authorization"  # fmt: skip
    assert svc.check_offer(P, uuid.uuid4(), prepared.export_id, prepared.data,
                           store=store).reason == "wrong_patient_or_run"  # fmt: skip
    assert svc.check_offer(P, run.id, uuid.uuid4(), prepared.data,
                           store=store).reason == "no_authorization"  # fmt: skip


def test_export_bytes_are_snapshot_worded_and_never_stored(env) -> None:
    _, store, _ = env
    run = _approved(env)
    prepared = _export(env, run)
    text = prepared.data.decode("utf-8")
    assert "snapshot" in text.lower() and str(prepared.export_id) in text
    for record in store.exports:  # gate (j): rows hold hashes and ids only
        assert all(not isinstance(v, bytes) for v in dataclasses.astuple(record))


def test_T29_no_evidence_read_happens_under_a_version_lock(env) -> None:
    # FakeGateway asserts the store is not locked on every read; run every locked path.
    world, store, gateway = env
    store.before_lock = lambda patient: world.write(patient, world.snapshots[patient])
    run = _approved(env)
    _export(env, run)
    assert gateway.calls >= 4


def test_delete_history_refuses_an_active_run_and_removes_everything_otherwise(env) -> None:
    _, store, _ = env
    run = _start(env)
    with pytest.raises(WorkflowError) as error:
        svc.delete_history(P, store=store)
    assert error.value.kind == "run_active"
    svc.cancel(P, run.id, 0, store=store)
    assert svc.delete_history(P, store=store) == 1
    assert svc.runs(P, store=store) == ()
