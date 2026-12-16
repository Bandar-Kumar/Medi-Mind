"""Cross-patient isolation for the 12 records functions SEC-F3 listed (Phase 8 WS3, S1).

``tests/security/test_isolation_inventory.py`` listed 12 patient-scoped records functions that no
integration test named. Each is exercised here against PostgreSQL with two fictional patients:

- **reads** as patient B on patient A's ids return "not found" (the same error kind, or ``None``,
  or an empty result) exactly as a random id does, and never contain A's data;
- **mutations** (fail, decide, mark stale, record failure, delete) as B on A's ids change nothing
  of A's, which a before/after snapshot of A's rows proves;
- a positive control as A shows each call really works, so "nothing happened" is not a no-op.

Database safety: ``medimind_test`` ONLY. The records layer is redirected by
``test_db_session_factory`` (NullPool, ``current_database()`` checked on every new connection),
every raw statement goes through the name-guarded ``Sql`` helper, and cleanup deletes only the two
fixture patients' rows. This file deliberately does NOT use ``main_database_unchanged``: by owner
instruction (Phase 8 SEC-F3) these tests never connect to or probe the application database.

Opt-in (``uv run pytest -m integration``). Written in Phase 8 and NOT run yet (verification
deferred).
"""

import uuid

import pytest
from sqlalchemy.exc import IntegrityError

from app.core.errors import DocumentProcessingError, PatientError
from app.records import clinical
from app.records import longitudinal as longi
from app.records import repositories as base
from app.records import workflows as wf
from app.records.facts import count_current_decisions, record_extraction_failure
from app.records.facts import record_review_decision as _review
from app.services import appointment_prep as svc
from app.workflows.contracts import PrepRequest
from tests.integration._workflow_support import Sql, cleanup_workflows
from tests.integration.test_facts_integration import (  # noqa: F401 (fixtures)
    DETECTOR,
    VERSIONS,
    _extract,
    _obs,
    _ready_document,
    seeded,
)

pytestmark = pytest.mark.integration

CLINICAL_VERSIONS = dict.fromkeys(clinical.VERSION_KEYS, "v1")

_SNAPSHOT_QUERIES = (
    "SELECT id, display_name, date_of_birth FROM patients WHERE id = :p",
    "SELECT id, original_filename, processing_status, updated_at FROM documents"
    " WHERE patient_id = :p ORDER BY id",
    "SELECT id, document_id, stage, status, error_kind FROM pipeline_runs WHERE patient_id = :p"
    " ORDER BY id",
    "SELECT id, fact_id, decision FROM review_decisions WHERE patient_id = :p ORDER BY id",
    "SELECT id, status, review_round, closed_reason, draft_hash, updated_at FROM workflow_runs"
    " WHERE patient_id = :p ORDER BY id",
    "SELECT id, run_id, review_round, decision FROM workflow_reviews WHERE patient_id = :p"
    " ORDER BY id",
    "SELECT id, run_id, content_hash FROM workflow_exports WHERE patient_id = :p ORDER BY id",
)


@pytest.fixture
def sql(test_engine, app_settings) -> Sql:
    return Sql(test_engine, app_settings.db_name)


@pytest.fixture(autouse=True)
def cleanup(sql, test_patient, second_patient):
    yield
    cleanup_workflows(sql, test_patient, second_patient)  # workflow history RESTRICTs deletion
    for patient in (test_patient, second_patient):  # conflicts RESTRICT patient deletion
        sql("DELETE FROM conflicts WHERE patient_id = :p", p=patient)


def _snapshot(sql: Sql, patient: uuid.UUID) -> tuple:
    return tuple(tuple(sql(query, p=patient)) for query in _SNAPSHOT_QUERIES)


def _not_found_kind(operation, error_type: type[Exception]) -> tuple[str, str]:
    """Run ``operation`` expecting ``error_type``: (kind, message without ids), no chained cause."""
    with pytest.raises(error_type) as caught:
        operation()
    assert caught.value.__cause__ is None and caught.value.__context__ is None
    message = str(caught.value)
    for token in message.split():
        try:
            uuid.UUID(token.strip(".,"))
            message = message.replace(token.strip(".,"), "<id>")
        except ValueError:
            continue
    return caught.value.kind, message  # type: ignore[attr-defined]


def _fact_with_decision(sql: Sql, patient: uuid.UUID) -> tuple[uuid.UUID, uuid.UUID]:
    document = _ready_document(sql, patient)
    _extract(patient, document, [_obs()])
    fact = sql("SELECT id FROM extracted_facts WHERE document_id = :d", d=document)[0][0]
    _review(patient, fact, decision="verify", corrected_values=None, note=None, detector=DETECTOR)
    return document, fact


def _awaiting_review(sql: Sql, patient: uuid.UUID) -> wf.RunRecord:
    document = _ready_document(sql, patient)
    _extract(patient, document, [_obs()])
    run = svc.start_preparation(patient, PrepRequest())
    assert run.status == "awaiting_review"
    return run


# --- repositories.get_patient -------------------------------------------------------------------


def test_get_patient_returns_only_the_requested_patient(sql, test_patient, second_patient):
    base.update_patient(test_patient, display_name="Fictional Alpha", date_of_birth=None)
    base.update_patient(second_patient, display_name="Fictional Beta", date_of_birth=None)

    a, b = base.get_patient(test_patient), base.get_patient(second_patient)
    assert (a.id, a.display_name) == (test_patient, "Fictional Alpha")
    assert (b.id, b.display_name) == (second_patient, "Fictional Beta")
    assert "Fictional Alpha" not in repr(b) and str(test_patient) not in repr(b)

    kind, _ = _not_found_kind(lambda: base.get_patient(uuid.uuid4()), PatientError)
    assert kind == base.PATIENT_NOT_FOUND


# --- facts.record_extraction_failure / clinical.record_clinical_failure -------------------------


@pytest.mark.parametrize(
    "record_failure",
    [
        lambda p, d: record_extraction_failure(
            p, d, error_kind="intrusion", error_class=None, versions=VERSIONS, duration_ms=1
        ),
        lambda p, d: clinical.record_clinical_failure(
            p,
            d,
            error_kind="intrusion",
            error_class=None,
            versions=CLINICAL_VERSIONS,
            duration_ms=1,
        ),  # fmt: skip
    ],
    ids=["record_extraction_failure", "record_clinical_failure"],
)
def test_a_failure_run_cannot_be_recorded_on_another_patients_document(
    sql, test_patient, second_patient, record_failure
):
    document = _ready_document(sql, test_patient)
    before_a, before_b = _snapshot(sql, test_patient), _snapshot(sql, second_patient)

    foreign = _not_found_kind(
        lambda: record_failure(second_patient, document), DocumentProcessingError
    )
    absent = _not_found_kind(
        lambda: record_failure(test_patient, uuid.uuid4()), DocumentProcessingError
    )
    assert foreign == absent and foreign[0] == base.DOCUMENT_NOT_FOUND
    assert _snapshot(sql, test_patient) == before_a  # no failed run attached to A's document
    assert _snapshot(sql, second_patient) == before_b  # and none attached to B either

    run_id = record_failure(test_patient, document)  # positive control: A can record it
    assert sql("SELECT patient_id FROM pipeline_runs WHERE id = :r", r=run_id) == [(test_patient,)]


# --- facts.count_current_decisions --------------------------------------------------------------


def test_decision_count_of_another_patients_document_is_not_found(
    sql, test_patient, second_patient
):
    document, _fact = _fact_with_decision(sql, test_patient)
    assert count_current_decisions(test_patient, document) == 1  # positive control

    foreign = _not_found_kind(
        lambda: count_current_decisions(second_patient, document), DocumentProcessingError
    )
    absent = _not_found_kind(
        lambda: count_current_decisions(test_patient, uuid.uuid4()), DocumentProcessingError
    )
    assert foreign == absent and foreign[0] == base.DOCUMENT_NOT_FOUND


# --- longitudinal.count_facts_by_status ---------------------------------------------------------


def test_status_counts_contain_only_the_requested_patients_facts(sql, test_patient, second_patient):
    document = _ready_document(sql, test_patient)
    _extract(test_patient, document, [_obs(), _obs("88", locator="p1:t0:r2", analyte="MCV")])

    assert sum(c.count for c in longi.count_facts_by_status(test_patient)) == 2
    assert longi.count_facts_by_status(second_patient) == ()
    assert longi.count_facts_by_status(uuid.uuid4()) == ()


# --- workflows.create_run / fail_run / fail_stale_running ---------------------------------------


def test_runs_are_created_per_patient_and_never_fail_across_patients(
    sql, test_patient, second_patient
):
    run_a = wf.create_run(test_patient, {"sections": []}, {"workflow": "v-test"})
    # A's active run does not block B (the one-active index is per patient) ...
    run_b = wf.create_run(second_patient, {"sections": []}, {"workflow": "v-test"})
    assert (run_a.patient_id, run_b.patient_id) == (test_patient, second_patient)
    assert {r.id for r in wf.list_runs(second_patient)} == {run_b.id}  # ... and stays invisible
    with pytest.raises(wf.WorkflowRecordError) as caught:  # a second active run for A is refused
        wf.create_run(test_patient, {"sections": []}, {"workflow": "v-test"})
    assert caught.value.kind == "run_active"
    with pytest.raises(IntegrityError):  # the foreign key refuses a run for an unknown patient
        wf.create_run(uuid.uuid4(), {"sections": []}, {"workflow": "v-test"})

    before = _snapshot(sql, test_patient)
    assert wf.fail_run(second_patient, run_a.id, reason="db_error") is False
    assert _snapshot(sql, test_patient) == before

    # Both runs are old enough to be "stale", but B's sweep touches only B's run.
    for run in (run_a, run_b):
        sql("UPDATE workflow_runs SET updated_at = now() - interval '1 hour' WHERE id = :r",
            r=run.id)  # fmt: skip
    before = _snapshot(sql, test_patient)
    assert wf.fail_stale_running(second_patient, older_than_seconds=60) == 1
    assert _snapshot(sql, test_patient) == before
    assert wf.get_run(test_patient, run_a.id).status == "running"
    assert wf.get_run(second_patient, run_b.id).closed_reason == "interrupted"

    assert wf.fail_run(test_patient, run_a.id, reason="db_error") is True  # positive control


# --- workflows.decide_run / mark_stale ----------------------------------------------------------


@pytest.mark.parametrize("decision", ["reject", "cancel", "revise_exclusions"])
def test_another_patient_cannot_decide_a_run(sql, test_patient, second_patient, decision):
    run = _awaiting_review(sql, test_patient)
    revision = {"excluded": []} if decision == "revise_exclusions" else None
    before = _snapshot(sql, test_patient)

    result = wf.decide_run(
        second_patient, run.id, decision=decision, review_round=run.review_round,
        expected_status="awaiting_review", draft_hash=run.draft_hash, exclusion_revision=revision,
    )  # fmt: skip
    assert result == wf.RUN_CHANGED
    assert _snapshot(sql, test_patient) == before
    assert sql("SELECT count(*) FROM workflow_reviews WHERE patient_id = :p", p=second_patient) == [
        (0,)
    ]  # no review row written for the intruder either

    result = wf.decide_run(
        test_patient, run.id, decision=decision, review_round=run.review_round,
        expected_status="awaiting_review", draft_hash=run.draft_hash, exclusion_revision=revision,
    )  # fmt: skip
    assert result == wf.OK  # positive control


def test_another_patient_cannot_mark_a_run_stale(sql, test_patient, second_patient):
    run = _awaiting_review(sql, test_patient)
    before = _snapshot(sql, test_patient)

    assert (
        wf.mark_stale(
            second_patient, run.id, review_round=run.review_round, reason="evidence_changed"
        )
        is False
    )
    assert _snapshot(sql, test_patient) == before
    assert wf.get_run(test_patient, run.id).status == "awaiting_review"

    assert (
        wf.mark_stale(
            test_patient, run.id, review_round=run.review_round, reason="evidence_changed"
        )
        is True
    )


# --- workflows.get_export -----------------------------------------------------------------------


def test_another_patient_cannot_read_an_export_authorisation(sql, test_patient, second_patient):
    run = _awaiting_review(sql, test_patient)
    run = svc.approve(test_patient, run.id, run.review_round, run.draft_hash)
    prepared = svc.authorize(test_patient, run.id, prepared_seq=0)

    own = wf.get_export(test_patient, prepared.export_id)  # positive control
    assert own is not None and own.patient_id == test_patient
    assert wf.get_export(second_patient, prepared.export_id) is None  # same as a missing id
    assert wf.get_export(test_patient, uuid.uuid4()) is None
    assert wf.list_exports(second_patient, run.id) == ()


# --- workflows.delete_workflow_history ----------------------------------------------------------


def test_deleting_one_patients_history_never_touches_another(sql, test_patient, second_patient):
    run_a = _awaiting_review(sql, test_patient)  # A has an ACTIVE run
    run_b = wf.create_run(second_patient, {"sections": []}, {"workflow": "v-test"})
    assert wf.fail_run(second_patient, run_b.id, reason="db_error") is True  # B's run is finished
    before = _snapshot(sql, test_patient)

    assert wf.delete_workflow_history(second_patient) == 1  # A's active run does not block B
    assert _snapshot(sql, test_patient) == before
    assert wf.list_runs(second_patient) == ()
    assert wf.get_run(test_patient, run_a.id).status == "awaiting_review"

    with pytest.raises(wf.WorkflowRecordError) as caught:  # A's own delete is refused while active
        wf.delete_workflow_history(test_patient)
    assert caught.value.kind == "run_active"
    assert _snapshot(sql, test_patient) == before
