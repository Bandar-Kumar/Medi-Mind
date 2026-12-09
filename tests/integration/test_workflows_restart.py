"""Real process-restart and export-lifecycle tests on PostgreSQL 18 (R1-R11, L1-L4, L3b, L9, L10).

``medimind_test`` ONLY. A child Python process (``tests/integration/_workflow_support.py``) runs
one workflow step against the guarded test database and may be hard-killed (``os._exit``) at a
named point; a fresh process (this one, with fresh imports of the records layer) then continues.
All data is fictional. These tests are opt-in (``uv run pytest -m integration``) and were NOT run
when Phase 7 was written.
"""

import json
import subprocess
import sys
import uuid
from pathlib import Path

import pytest

from app.records import repositories as base
from app.records import workflows as wf
from app.services import appointment_prep as svc
from app.workflows.contracts import PrepRequest
from tests.integration._workflow_support import (
    KILL_EXIT_CODE,
    HookedStore,
    Sql,
    cleanup_workflows,
)
from tests.integration.test_facts_integration import (  # noqa: F401 (fixtures)
    DETECTOR,
    _extract,
    _obs,
    _ready_document,
    seeded,
)
from tests.integration.test_record_versions_integration import _verify

pytestmark = pytest.mark.integration

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture
def sql(test_engine, app_settings) -> Sql:
    return Sql(test_engine, app_settings.db_name)


@pytest.fixture(autouse=True)
def cleanup(sql, test_patient, second_patient):
    yield
    cleanup_workflows(sql, test_patient, second_patient)
    for patient in (test_patient, second_patient):
        sql("DELETE FROM conflicts WHERE patient_id = :p", p=patient)


def child(spec: dict) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "tests.integration._workflow_support", json.dumps(spec)],
        cwd=ROOT,
        capture_output=True,
        text=True,
        timeout=120,
        check=False,
    )


def _evidence(sql, patient):
    document = _ready_document(sql, patient)
    _extract(patient, document, [_obs()])
    fact = sql("SELECT id FROM extracted_facts WHERE document_id = :d", d=document)[0][0]
    return document, fact


def _run_of(patient) -> wf.RunRecord:
    (run,) = wf.list_runs(patient)
    return run


def _steps(run) -> list[tuple[int, int]]:
    return [(s.review_round, s.seq) for s in wf.list_steps(run.patient_id, run.id)]


def _expire(sql, run) -> None:
    """Make a dead child's run old enough for the stale-running detector (no waiting)."""
    sql("UPDATE workflow_runs SET updated_at = now() - interval '1 hour' WHERE id = :r", r=run.id)


# --- R1-R11 ---------------------------------------------------------------------------------------


def test_R1_child_prepares_and_a_fresh_process_approves(sql, test_patient):
    _evidence(sql, test_patient)
    out = child({"action": "prepare", "patient": str(test_patient)})
    assert out.returncode == 0, out.stderr[-2000:]
    run = _run_of(test_patient)
    assert run.status == "awaiting_review"
    view = svc.view_run(test_patient, run.id)
    assert view.state.state == "current" and view.lines
    assert svc.approve(test_patient, run.id, 0, run.draft_hash).status == "approved"


@pytest.mark.parametrize("kill_at", ["after_step_0", "after_step_1"])
def test_R2_R3_child_killed_mid_prepare_leaves_no_draft_and_fails_interrupted(
    sql, test_patient, kill_at
):
    _evidence(sql, test_patient)
    out = child({"action": "prepare", "patient": str(test_patient), "kill_at": [kill_at]})
    assert out.returncode == KILL_EXIT_CODE
    run = _run_of(test_patient)
    assert run.status == "running"
    assert wf.get_draft(test_patient, run.id, 0) is None  # no partial draft
    steps = _steps(run)
    assert steps == sorted(set(steps))  # no duplicate step rows
    _expire(sql, run)
    assert svc.runs(test_patient)[0].closed_reason == "interrupted"
    fresh = svc.start_preparation(test_patient, PrepRequest())  # the active-run slot is free
    assert fresh.status == "awaiting_review"


def test_R4_child_killed_inside_the_final_transaction(sql, test_patient):
    _evidence(sql, test_patient)
    out = child({"action": "prepare", "patient": str(test_patient), "kill_at": ["before_finalize"]})
    assert out.returncode == KILL_EXIT_CODE
    run = _run_of(test_patient)
    assert run.status == "running" and wf.get_draft(test_patient, run.id, 0) is None
    sql(
        "SELECT 1 FROM patient_record_versions WHERE patient_id = :p FOR UPDATE NOWAIT",
        p=test_patient,
    )  # fmt: skip  (the lock was released by the killed connection)
    _expire(sql, run)
    assert svc.runs(test_patient)[0].closed_reason == "interrupted"


def test_R5_child_killed_inside_approval_keeps_the_run_awaiting_review(sql, test_patient):
    _evidence(sql, test_patient)
    run = svc.start_preparation(test_patient, PrepRequest())
    out = child({"action": "approve", "patient": str(test_patient), "run": str(run.id),
                 "kill_at": ["before_approve"]})  # fmt: skip
    assert out.returncode == KILL_EXIT_CODE
    assert wf.get_run(test_patient, run.id).status == "awaiting_review"
    assert wf.list_reviews(test_patient, run.id) == ()
    assert svc.approve(test_patient, run.id, 0, run.draft_hash).status == "approved"


def test_R6_concurrent_decisions_one_wins(sql, test_patient):
    _evidence(sql, test_patient)
    run = svc.start_preparation(test_patient, PrepRequest())
    store = HookedStore()
    store.before["before_approve"] = lambda: svc.cancel(test_patient, run.id, 0)
    with pytest.raises(svc.WorkflowError) as error:
        svc.approve(test_patient, run.id, 0, run.draft_hash, store=store)
    assert error.value.kind == "run_changed"
    assert wf.get_run(test_patient, run.id).status == "cancelled"


def test_R7_R9_R10_R11_changes_while_awaiting_review(sql, test_patient):
    document, fact = _evidence(sql, test_patient)
    run = svc.start_preparation(test_patient, PrepRequest())
    sql("UPDATE documents SET original_filename = 'r9.pdf' WHERE id = :d", d=document)  # R9
    assert svc.view_run(test_patient, run.id).run.status == "awaiting_review"
    run = svc.revise_exclusions(test_patient, run.id, 0, run.draft_hash,
                                exclude={f"fact:{fact}"})  # fmt: skip
    _verify(test_patient, fact)  # R11: a change to an EXCLUDED fact
    view = svc.view_run(test_patient, run.id)
    assert view.run.status == "stale" and view.state.state == "changed"
    other = svc.start_preparation(test_patient, PrepRequest())
    base.delete_document(test_patient, document)  # R10
    assert svc.view_run(test_patient, other.id).run.closed_reason == "source_deleted"


def test_R8_writer_during_approval_waits_and_the_approval_stands(sql, test_patient):
    _, fact = _evidence(sql, test_patient)
    run = svc.start_preparation(test_patient, PrepRequest())
    assert svc.approve(test_patient, run.id, 0, run.draft_hash).status == "approved"
    _verify(test_patient, fact)  # after the commit: the approval is historical
    assert svc.evidence_state(test_patient, run.id).state == "changed"
    with pytest.raises(svc.ExportRefused):
        svc.authorize(test_patient, run.id, prepared_seq=0)


# --- export lifecycle (D28, D29) -----------------------------------------------------------------


def _approved(patient, request=None):
    run = svc.start_preparation(patient, request or PrepRequest())
    return svc.approve(patient, run.id, 0, run.draft_hash)


@pytest.mark.parametrize("kill_at", [[], ["after_authorize_commit"]])
def test_L1_L9_authorised_then_the_process_ends_before_any_offer(sql, test_patient, kill_at):
    _evidence(sql, test_patient)
    run = _approved(test_patient)
    out = child({"action": "export", "patient": str(test_patient), "run": str(run.id),
                 "kill_at": kill_at})  # fmt: skip
    assert out.returncode == (KILL_EXIT_CODE if kill_at else 0)
    (export,) = wf.list_exports(test_patient, run.id)  # the authorisation row persists
    assert export.record_version == sql.version(test_patient)
    # bytes existed only in the child: nothing in this process can offer them
    assert not svc.check_offer(test_patient, run.id, export.id, b"").ok


def test_L10_killed_inside_the_authorisation_transaction_leaves_no_row(sql, test_patient):
    _evidence(sql, test_patient)
    run = _approved(test_patient)
    out = child({"action": "export", "patient": str(test_patient), "run": str(run.id),
                 "kill_at": ["inside_authorize"]})  # fmt: skip
    assert out.returncode == KILL_EXIT_CODE
    assert wf.list_exports(test_patient, run.id) == ()
    assert svc.authorize(test_patient, run.id, prepared_seq=0).export_id


def test_L2_L3_L3b_L4_hash_semantics_on_postgres(sql, test_patient):
    document, fact = _evidence(sql, test_patient)
    run = _approved(test_patient, PrepRequest(sections=frozenset({"labs"})))
    e1 = svc.authorize(test_patient, run.id, prepared_seq=0)
    e2 = svc.authorize(test_patient, run.id, prepared_seq=1)  # L2: unchanged evidence
    # L3: an evidence write outside F. The pages trigger moves record_version, but F
    # hashes page text only, so F, draft_hash and body_hash stay unchanged. (A new
    # document is never out of scope: Documents is an always-included section.)
    sql("UPDATE pages SET has_tables = NOT has_tables WHERE document_id = :d", d=document)
    e3 = svc.authorize(test_patient, run.id, prepared_seq=2)
    sql("UPDATE documents SET original_filename = 'renamed.pdf' WHERE id = :d", d=document)
    e4 = svc.authorize(test_patient, run.id, prepared_seq=3)  # L3b: a cited document renamed
    r1, r2, r3, r4 = wf.list_exports(test_patient, run.id)
    assert {e.export_id for e in (e1, e2, e3, e4)} == {r.id for r in (r1, r2, r3, r4)}
    assert len({r.content_hash for r in (r1, r2, r3, r4)}) == 4
    assert r1.body_hash == r2.body_hash == r3.body_hash != r4.body_hash
    assert len({(r.evidence_fingerprint, r.draft_hash) for r in (r1, r2, r3, r4)}) == 1
    assert r3.record_version > r2.record_version
    _verify(test_patient, fact)  # L4: in scope -> refused, no row, old rows untouched
    with pytest.raises(svc.ExportRefused):
        svc.authorize(test_patient, run.id, prepared_seq=4)
    assert len(wf.list_exports(test_patient, run.id)) == 4
    assert svc.check_offer(test_patient, run.id, e1.export_id, e1.data).ok  # snapshot contract
    assert uuid.UUID(str(e1.export_id))
