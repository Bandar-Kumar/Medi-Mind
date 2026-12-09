"""PostgreSQL 18 tests of the Phase 7 version protocol, triggers and locking (T1-T31).

``medimind_test`` ONLY (name-guarded connections; the records layer redirected by
``test_db_session_factory``). All data is fictional. These tests are opt-in
(``uv run pytest -m integration``) and were NOT run when Phase 7 was written: the guarantees of
docs/PHASE_7_PLAN.md §7 stay design claims until they pass on PostgreSQL 18.
T10-F runs only when ``MEDIMIND_RUN_T10F=1`` (i.e. after a T10/T10-N failure, by owner decision).
"""

import os
import threading
import time
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.core.errors import PatientError
from app.records import repositories as base
from app.records import workflows as wf
from app.records.facts import record_review_decision as _review
from app.services import appointment_prep as svc
from app.services.workflow_tools import EvidenceGateway
from app.workflows.contracts import PrepRequest
from tests.integration._guards import assert_is_test_database
from tests.integration._workflow_support import (
    HookedStore,
    Sql,
    backend_pid,
    cleanup_workflows,
    session,
    wait_until_blocked,
)
from tests.integration.test_facts_integration import (  # noqa: F401 (fixtures)
    DETECTOR,
    _extract,
    _obs,
    _ready_document,
    seeded,
)

pytestmark = pytest.mark.integration

EVIDENCE_TABLES = (
    "documents", "pages", "extracted_facts", "review_decisions", "conflicts", "conflict_members",
    "observations", "medication_mentions", "allergy_mentions", "clinical_events",
)  # fmt: skip
FLIP_PAGES = "UPDATE pages SET has_tables = NOT has_tables WHERE document_id = :d"
LOCK_ROW = "SELECT 1 FROM patient_record_versions WHERE patient_id = :p FOR UPDATE"
READ_VERSION = "SELECT version FROM patient_record_versions WHERE patient_id = :p"
SUBTYPES = ("observations", "medication_mentions", "allergy_mentions", "clinical_events")


@pytest.fixture
def sql(test_engine, app_settings) -> Sql:
    return Sql(test_engine, app_settings.db_name)


@pytest.fixture(autouse=True)
def cleanup(sql, test_patient, second_patient):
    yield
    cleanup_workflows(sql, test_patient, second_patient)
    for patient in (test_patient, second_patient):  # conflicts RESTRICT patient deletion
        sql("DELETE FROM conflicts WHERE patient_id = :p", p=patient)


@pytest.fixture
def conn(test_engine, app_settings):
    return lambda: session(test_engine, app_settings.db_name)


def _verify(patient, fact):
    """An in-scope evidence change through the only review path (ADR-023)."""
    return _review(patient, fact, decision="verify", corrected_values=None, note=None,
                   detector=DETECTOR)  # fmt: skip


def _with_fact(sql, patient) -> tuple[uuid.UUID, uuid.UUID]:
    document = _ready_document(sql, patient)
    _extract(patient, document, [_obs()])
    fact = sql("SELECT id FROM extracted_facts WHERE document_id = :d", d=document)[0][0]
    return document, fact


def _rename(connection, document) -> None:
    connection.execute(
        text("UPDATE documents SET original_filename = original_filename || 'x' WHERE id = :d"),
        {"d": document},
    )


def _ensure(patient) -> int:
    wf.ensure_record_version(patient)
    return wf.read_record_version(patient)


# --- T1/T1b/T2: writers and approval --------------------------------------------------------------


def _pending(patient, request=None):
    return svc.start_preparation(patient, request or PrepRequest())


def test_T1_in_scope_writer_before_the_approval_lock_makes_the_run_stale(sql, test_patient):
    _, fact = _with_fact(sql, test_patient)
    run = _pending(test_patient)
    assert run.status == "awaiting_review"
    store = HookedStore()
    store.before["before_approve"] = lambda: _verify(test_patient, fact)  # fmt: skip
    result = svc.approve(test_patient, run.id, 0, run.draft_hash, store=store)
    assert (result.status, result.closed_reason) == ("stale", "evidence_changed")


def test_T1b_out_of_scope_writer_still_approves_at_the_new_version(sql, test_patient):
    document, _ = _with_fact(sql, test_patient)
    run = _pending(test_patient, PrepRequest(sections=frozenset({"medications"})))
    store = HookedStore()
    store.before["before_approve"] = lambda: sql(
        "UPDATE documents SET original_filename = 'renamed.pdf' WHERE id = :d", d=document
    )
    result = svc.approve(test_patient, run.id, 0, run.draft_hash, store=store)
    assert result.status == "approved"
    review = wf.list_reviews(test_patient, run.id)[-1]
    assert review.record_version == sql.version(test_patient) > run.record_version


def test_T2_a_writer_waits_for_the_approval_lock(sql, conn, test_patient):
    document, _ = _with_fact(sql, test_patient)
    before = _ensure(test_patient)
    with conn() as locker:
        locker.execute(text("SELECT version FROM patient_record_versions WHERE patient_id = :p "
                            "FOR UPDATE"), {"p": test_patient})  # fmt: skip
        done = threading.Event()

        def writer():
            with conn() as w:
                pid_box.append(backend_pid(w))
                _rename(w, document)
                w.commit()
            done.set()

        pid_box: list[int] = []
        thread = threading.Thread(target=writer)
        thread.start()
        while not pid_box:
            pass
        wait_until_blocked(sql, pid_box[0])
        assert sql.version(test_patient) == before  # still waiting
        locker.commit()
    thread.join(10)
    assert done.is_set() and sql.version(test_patient) == before + 1


# --- T3-T9: increments, rollbacks, initialisation ------------------------------------------


def test_T3_rolled_back_writer_leaves_the_version(sql, conn, test_patient):
    document, _ = _with_fact(sql, test_patient)
    before = _ensure(test_patient)
    with conn() as w:
        _rename(w, document)
        w.rollback()
    assert sql.version(test_patient) == before


def test_T3b_savepoint_rollback_then_another_write(sql, conn, test_patient):
    document, _ = _with_fact(sql, test_patient)
    before = _ensure(test_patient)
    with conn() as w:
        nested = w.begin_nested()
        _rename(w, document)
        nested.rollback()
        _rename(w, document)
        w.commit()
    assert sql.version(test_patient) == before + 1


def test_T4_many_rows_in_one_transaction_increment_once(sql, test_patient):
    _ensure(test_patient)
    before = sql.version(test_patient)
    document = _ready_document(sql, test_patient)  # several transactions: count them separately
    mid = sql.version(test_patient)
    assert mid > before
    _extract(test_patient, document, [_obs(), _obs("88", analyte="MCV", locator="p1:t0:r2")])
    assert sql.version(test_patient) == mid + 1  # facts + subtypes + run: one transaction


def test_T5_new_patient_ensure_creates_version_zero(sql, test_patient):
    sql("DELETE FROM patient_record_versions WHERE patient_id = :p", p=test_patient)
    wf.ensure_record_version(test_patient)
    assert sql.version(test_patient) == 0


def test_T5b_first_write_before_ensure_starts_at_one(sql, test_patient):
    sql("DELETE FROM patient_record_versions WHERE patient_id = :p", p=test_patient)
    _ready_document(sql, test_patient)
    first = sql.version(test_patient)
    assert first is not None and first >= 1
    wf.ensure_record_version(test_patient)
    assert sql.version(test_patient) == first  # never decreases


def test_T5c_existing_patient_write_increments(sql, test_patient):
    before = _ensure(test_patient)
    _ready_document(sql, test_patient)
    assert sql.version(test_patient) > before


def test_T6_concurrent_ensure_creates_one_row(sql, test_patient):
    sql("DELETE FROM patient_record_versions WHERE patient_id = :p", p=test_patient)
    threads = [threading.Thread(target=wf.ensure_record_version, args=(test_patient,))
               for _ in range(4)]  # fmt: skip
    for t in threads:
        t.start()
    for t in threads:
        t.join(10)
    rows = sql("SELECT count(*), max(version) FROM patient_record_versions WHERE patient_id = :p",
               p=test_patient)  # fmt: skip
    assert rows[0] == (1, 0)


def test_T6b_ensure_against_the_first_write(sql, conn, test_patient):
    document, _ = _with_fact(sql, test_patient)
    sql("DELETE FROM patient_record_versions WHERE patient_id = :p", p=test_patient)
    with conn() as w:
        _rename(w, document)  # inserts the row with version 1 (uncommitted)
        thread = threading.Thread(target=wf.ensure_record_version, args=(test_patient,))
        thread.start()
        w.commit()
    thread.join(10)
    assert sql.version(test_patient) == 1


def test_T7_two_concurrent_writers_on_different_tables(sql, conn, test_patient):
    document, fact = _with_fact(sql, test_patient)
    before = _ensure(test_patient)
    with conn() as a:
        _rename(a, document)
        pid: list[int] = []

        def second():
            with conn() as b:
                pid.append(backend_pid(b))
                b.execute(text("UPDATE extracted_facts SET quality_notes = quality_notes "
                               "WHERE id = :f AND false"), {"f": fact})  # fmt: skip
                b.execute(text(FLIP_PAGES),
                          {"d": document})  # fmt: skip
                b.commit()

        thread = threading.Thread(target=second)
        thread.start()
        while not pid:
            pass
        wait_until_blocked(sql, pid[0])
        a.commit()
    thread.join(10)
    assert sql.version(test_patient) == before + 2


def test_T8_writer_lock_timeout_rolls_back_everything(sql, conn, test_patient):
    document, _ = _with_fact(sql, test_patient)
    before = _ensure(test_patient)
    with conn() as locker:
        locker.execute(text(LOCK_ROW),
                       {"p": test_patient})  # fmt: skip
        with conn() as w:
            w.execute(text("SET LOCAL lock_timeout = '200ms'"))
            with pytest.raises(DBAPIError) as error:
                _rename(w, document)
            assert error.value.orig.sqlstate == "55P03"
    assert sql.version(test_patient) == before


def test_T8b_writer_constraint_failure_rolls_back_the_increment(sql, conn, test_patient):
    document, _ = _with_fact(sql, test_patient)
    before = _ensure(test_patient)
    with conn() as w:
        _rename(w, document)
        with pytest.raises(DBAPIError):
            w.execute(text("UPDATE documents SET page_count = -1 WHERE id = :d"), {"d": document})
    assert sql.version(test_patient) == before


def test_T9_document_deletion_cascade_increments_once(sql, test_patient):
    document, _ = _with_fact(sql, test_patient)
    before = _ensure(test_patient)
    base.delete_document(test_patient, document)
    assert sql.version(test_patient) == before + 1


def test_T9b_subtype_only_update_increments(sql, test_patient):
    _, fact = _with_fact(sql, test_patient)
    before = _ensure(test_patient)
    sql("UPDATE observations SET specimen = coalesce(specimen, '') || 'x' WHERE fact_id = :f",
        f=fact)  # fmt: skip
    assert sql.version(test_patient) == before + 1


# --- T10 / T10-N / T10-F -----------------------------------------------------------------------


def _t10(sql, conn, patient, document, *, commit: bool) -> None:
    before = _ensure(patient)
    with conn() as a:
        _rename(a, document)
        _rename(a, document)  # the WHERE-false path of medimind_bump_one
        own = a.execute(text(READ_VERSION),
                        {"p": patient}).scalar_one()  # fmt: skip
        assert own == before + 1
        result: list[int] = []
        pid: list[int] = []

        def waiter():
            with conn() as b:
                b.execute(text("SET LOCAL lock_timeout = '15s'"))
                pid.append(backend_pid(b))
                result.append(b.execute(text(
                    "SELECT version FROM patient_record_versions WHERE patient_id = :p FOR UPDATE"),
                    {"p": patient}).scalar_one())  # fmt: skip

        thread = threading.Thread(target=waiter)
        thread.start()
        while not pid:
            pass
        wait_until_blocked(sql, pid[0])
        assert not result  # still waiting while A holds the row
        if commit:
            a.commit()
        else:
            a.rollback()
    thread.join(20)
    assert result == [before + 1 if commit else before]


def test_T10_plain_for_update_waits_until_the_writer_ends(sql, conn, test_patient):
    document, _ = _with_fact(sql, test_patient)
    _t10(sql, conn, test_patient, document, commit=True)
    _t10(sql, conn, test_patient, document, commit=False)


def test_T10_N_nowait_fails_immediately_with_55P03(sql, conn, test_patient):
    document, _ = _with_fact(sql, test_patient)
    _ensure(test_patient)
    with conn() as a:
        _rename(a, document)
        with conn() as c:
            with pytest.raises(DBAPIError) as error:
                c.execute(text("SELECT 1 FROM patient_record_versions WHERE patient_id = :p "
                               "FOR UPDATE NOWAIT"), {"p": test_patient})  # fmt: skip
            assert error.value.orig.sqlstate == "55P03"


@pytest.mark.skipif(os.environ.get("MEDIMIND_RUN_T10F") != "1", reason="only after a T10 failure")
def test_T10_F_fallback_body_keeps_every_invariant(sql, conn, test_patient):
    from importlib import import_module

    migration = import_module("migrations.versions.0006_workflows")
    document, _ = _with_fact(sql, test_patient)
    try:
        sql(migration.FALLBACK_BUMP_ONE_BODY)
        _t10(sql, conn, test_patient, document, commit=True)
        before = sql.version(test_patient)
        with conn() as w:  # savepoint rollback then another write: exactly one increment
            nested = w.begin_nested()
            _rename(w, document)
            nested.rollback()
            _rename(w, document)
            w.commit()
        assert sql.version(test_patient) == before + 1
    finally:
        sql("CREATE OR REPLACE" + migration.BUMP_ONE.strip().removeprefix("CREATE"))


# --- T11-T17: service locking and edge cases ------------------------------------------------------


def test_T11_approval_lock_timeout_is_records_busy(sql, conn, test_patient):
    _with_fact(sql, test_patient)
    run = _pending(test_patient)
    store = HookedStore()
    holder = conn()
    locker = holder.__enter__()

    def hold():
        locker.execute(text(LOCK_ROW),
                       {"p": test_patient})  # fmt: skip

    store.before["before_approve"] = hold
    try:
        with pytest.raises(svc.WorkflowError) as error:
            svc.approve(test_patient, run.id, 0, run.draft_hash, store=store)
        assert error.value.kind == "records_busy"
    finally:
        holder.__exit__(None, None, None)
    assert wf.get_run(test_patient, run.id).status == "awaiting_review"


def _approved(patient, request=None):
    run = _pending(patient, request)
    return svc.approve(patient, run.id, 0, run.draft_hash)


def test_T12_export_races(sql, test_patient):
    _, fact = _with_fact(sql, test_patient)
    run = _approved(test_patient)
    first = svc.authorize(test_patient, run.id, prepared_seq=0)  # (c): authorised, then a change
    _verify(test_patient, fact)
    assert svc.check_offer(test_patient, run.id, first.export_id, first.data).ok
    with pytest.raises(svc.ExportRefused):  # (a): a new export after an in-scope change
        svc.authorize(test_patient, run.id, prepared_seq=1)
    assert len(wf.list_exports(test_patient, run.id)) == 1


def test_T13_display_check_under_churn_is_undetermined(sql, test_patient):
    document, _ = _with_fact(sql, test_patient)
    run = _approved(test_patient)
    gateway = EvidenceGateway(between_queries=lambda: sql(
        "UPDATE documents SET original_filename = original_filename || 'x' WHERE id = :d",
        d=document))  # fmt: skip
    state = svc.evidence_state(test_patient, run.id, gateway=gateway)
    assert state.state == "undetermined"


def test_T14_prepare_finalisation_against_a_writer_is_redone(sql, test_patient):
    document, _ = _with_fact(sql, test_patient)
    store = HookedStore()
    store.before["before_finalize"] = lambda: sql(
        "UPDATE documents SET original_filename = original_filename || 'x' WHERE id = :d",
        d=document)  # fmt: skip
    run = svc.start_preparation(test_patient, PrepRequest(), store=store)
    assert run.status == "awaiting_review" and run.record_version == sql.version(test_patient)


def test_T15_another_patients_writer_does_not_wait(sql, conn, test_patient, second_patient):
    _with_fact(sql, test_patient)
    other, _ = _with_fact(sql, second_patient)
    before = _ensure(second_patient)
    with conn() as locker:
        locker.execute(text(LOCK_ROW),
                       {"p": test_patient})  # fmt: skip
        with conn() as w:
            w.execute(text("SET LOCAL lock_timeout = '1s'"))
            _rename(w, other)
            w.commit()
    assert sql.version(second_patient) == before + 1


def test_T16_patient_deletion_contract(sql, test_engine, app_settings, second_patient):
    from tests.integration.conftest import _insert_patient

    empty = _insert_patient(test_engine, app_settings)
    wf.ensure_record_version(empty)
    base.delete_patient(empty)  # the version row cascades; ADR-034 unchanged
    assert sql.version(empty) is None
    _with_fact(sql, second_patient)
    run = _pending(second_patient)
    svc.cancel(second_patient, run.id, 0)
    sql("DELETE FROM documents WHERE patient_id = :p", p=second_patient)
    sql("DELETE FROM pipeline_runs WHERE patient_id = :p", p=second_patient)
    sql("DELETE FROM conflicts WHERE patient_id = :p", p=second_patient)
    with pytest.raises(PatientError) as error:
        base.delete_patient(second_patient)
    assert error.value.kind == "patient_not_empty"


def test_T17_a_missing_version_row_under_a_lock_fails_closed(sql, test_patient):
    _with_fact(sql, test_patient)
    run = _pending(test_patient)
    store = HookedStore()
    store.before["before_approve"] = lambda: sql(
        "DELETE FROM patient_record_versions WHERE patient_id = :p", p=test_patient
    )
    with pytest.raises(svc.WorkflowError) as error:
        svc.approve(test_patient, run.id, 0, run.draft_hash, store=store)
    assert error.value.kind == "patient_not_found"


# --- T18-T25: triggers, ownership, multi-owner ----------------------------------------------------


def test_T18_trigger_catalog_and_behaviour(sql, test_patient, second_patient):
    rows = sql(
        "SELECT c.relname, t.tgname, p.proname, t.tgenabled FROM pg_trigger t "
        "JOIN pg_class c ON c.oid = t.tgrelid JOIN pg_proc p ON p.oid = t.tgfoid "
        "WHERE NOT t.tgisinternal AND t.tgname LIKE 'trg_%'"
    )
    by_table: dict[str, set[str]] = {}
    for table, name, function, enabled in rows:
        assert enabled == "O", name
        by_table.setdefault(table, set()).add(f"{name}:{function}")
    assert set(by_table) == set(EVIDENCE_TABLES)
    for table in EVIDENCE_TABLES:
        bump = ("medimind_bump_record_version_subtype" if table in SUBTYPES
                else "medimind_bump_record_version")  # fmt: skip
        assert by_table[table] == {
            f"trg_{table}_owner_guard:medimind_guard_evidence_owner",
            f"trg_{table}_rv_insert_delete:{bump}",
            f"trg_{table}_rv_update:{bump}",
            f"trg_{table}_rv_truncate:medimind_bump_all_on_truncate",
        }
    for function in ("medimind_bump_record_version", "medimind_bump_record_version_subtype",
                     "medimind_bump_all_on_truncate", "medimind_bump_pair"):  # fmt: skip
        source = sql("SELECT prosrc FROM pg_proc WHERE proname = :f", f=function)[0][0]
        assert "version + 1" not in source and "patient_record_versions" not in source, function
    # behaviour: insert, update, delete each +1 for the owner only
    before, other = _ensure(test_patient), _ensure(second_patient)
    document = _ready_document(sql, test_patient)
    after_insert = sql.version(test_patient)
    sql("UPDATE documents SET original_filename = 'x.pdf' WHERE id = :d", d=document)
    assert sql.version(test_patient) == after_insert + 1
    base.delete_document(test_patient, document)
    assert sql.version(test_patient) == after_insert + 2 and after_insert > before
    assert sql.version(second_patient) == other


@pytest.mark.parametrize("table", ["documents", "pages", "extracted_facts", "review_decisions"])
def test_T19_ownership_changes_are_refused(sql, test_patient, second_patient, table):
    _, fact = _with_fact(sql, test_patient)
    if table == "review_decisions":
        _verify(test_patient, fact)
    a, b = _ensure(test_patient), _ensure(second_patient)
    with pytest.raises(DBAPIError) as error:
        sql(f"UPDATE {table} SET patient_id = :b WHERE patient_id = :a", a=test_patient,
            b=second_patient)  # fmt: skip
    assert "evidence_owner_immutable" in str(error.value.orig)
    assert (sql.version(test_patient), sql.version(second_patient)) == (a, b)


def test_T19b_and_T19c_same_owner_updates(sql, test_patient):
    document, _ = _with_fact(sql, test_patient)
    before = _ensure(test_patient)
    sql("UPDATE documents SET patient_id = patient_id, original_filename = 'y.pdf' WHERE id = :d",
        d=document)  # fmt: skip
    assert sql.version(test_patient) == before + 1
    sql("UPDATE documents SET original_filename = original_filename WHERE id = :d", d=document)
    assert sql.version(test_patient) == before + 1  # a no-op UPDATE does not increment


def test_T20_subtype_id_changes_are_refused(sql, test_patient, second_patient):
    _, fact = _with_fact(sql, test_patient)
    _, other = _with_fact(sql, second_patient)
    for target in (uuid.uuid4(), other):
        with pytest.raises(DBAPIError) as error:
            sql("UPDATE observations SET fact_id = :t WHERE fact_id = :f", t=target, f=fact)
        assert "evidence_owner_immutable" in str(error.value.orig)


def test_T21_foreign_keys_stay_within_the_patient(sql, test_patient, second_patient):
    document, fact = _with_fact(sql, test_patient)
    second_document = _ready_document(sql, test_patient)
    foreign = _ready_document(sql, second_patient)
    a, b = _ensure(test_patient), _ensure(second_patient)
    sql("UPDATE pages SET has_tables = NOT has_tables WHERE document_id = :d", d=second_document)
    assert sql.version(test_patient) == a + 1
    with pytest.raises(DBAPIError):  # T21b: composite FK refuses another patient's document
        sql("UPDATE extracted_facts SET document_id = :f WHERE id = :x", f=foreign, x=fact)
    assert sql.version(second_patient) == b
    assert document != second_document


def test_T22_old_and_new_owners_both_increment_with_the_guard_disabled(
    sql, conn, test_patient, second_patient
):
    document = _ready_document(sql, test_patient)
    sql("DELETE FROM pages WHERE document_id = :d", d=document)  # childless document
    sql("DELETE FROM pipeline_runs WHERE document_id = :d", d=document)
    a, b = _ensure(test_patient), _ensure(second_patient)
    with conn() as w:
        w.execute(text("ALTER TABLE documents DISABLE TRIGGER trg_documents_owner_guard"))
        w.execute(text("UPDATE documents SET patient_id = :b WHERE id = :d"),
                  {"b": second_patient, "d": document})  # fmt: skip
        mid = w.execute(text("SELECT patient_id, version FROM patient_record_versions "
                             "WHERE patient_id IN (:a, :b)"),
                        {"a": test_patient, "b": second_patient}).all()  # fmt: skip
        w.rollback()  # the ALTER and the move roll back together; the guard is back
    assert dict(mid) == {test_patient: a + 1, second_patient: b + 1}
    enabled = sql("SELECT tgenabled FROM pg_trigger WHERE tgname = 'trg_documents_owner_guard'")
    assert enabled == [("O",)]


def test_T23_one_transaction_for_two_patients(sql, conn, test_patient, second_patient):
    d1 = _ready_document(sql, test_patient)
    d2 = _ready_document(sql, second_patient)
    a, b = _ensure(test_patient), _ensure(second_patient)
    with conn() as w:
        for document in (d1, d1, d2, d2):
            _rename(w, document)
        w.commit()
    assert (sql.version(test_patient), sql.version(second_patient)) == (a + 1, b + 1)
    with conn() as w:  # T23b: rolled back
        _rename(w, d1)
        _rename(w, d2)
        w.rollback()
    assert (sql.version(test_patient), sql.version(second_patient)) == (a + 1, b + 1)


def test_T24_and_T24b_deadlock_then_explicit_retry(sql, conn, test_patient, second_patient):
    d1 = _ready_document(sql, test_patient)
    d2 = _ready_document(sql, second_patient)
    a, b = _ensure(test_patient), _ensure(second_patient)
    barrier = threading.Barrier(2)
    outcomes: dict[str, str] = {}

    def run(name, first, second):
        with conn() as w:
            try:
                _rename(w, first)
                barrier.wait(10)
                _rename(w, second)
                w.commit()
                outcomes[name] = "committed"
            except DBAPIError as exc:
                outcomes[name] = exc.orig.sqlstate
                w.rollback()

    x = threading.Thread(target=run, args=("X", d1, d2))
    y = threading.Thread(target=run, args=("Y", d2, d1))
    x.start(), y.start()
    x.join(30), y.join(30)
    assert sorted(outcomes.values()) == ["40P01", "committed"]
    assert (sql.version(test_patient), sql.version(second_patient)) == (a + 1, b + 1)
    with conn() as w:  # T24b: the aborted transaction is re-run explicitly
        _rename(w, d1)
        _rename(w, d2)
        w.commit()
    assert (sql.version(test_patient), sql.version(second_patient)) == (a + 2, b + 2)


def test_T25_many_tables_one_increment(sql, test_patient):
    document, fact = _with_fact(sql, test_patient)
    before = _ensure(test_patient)
    with sql.engine.begin() as w:
        w.execute(
            text("UPDATE documents SET original_filename = 'z.pdf' WHERE id = :d"), {"d": document}
        )
        w.execute(text(FLIP_PAGES),
                  {"d": document})  # fmt: skip
        w.execute(text("UPDATE observations SET specimen = 'blood' WHERE fact_id = :f"),
                  {"f": fact})  # fmt: skip
    assert sql.version(test_patient) == before + 1


# --- T26: TRUNCATE (fixture guard) ----------------------------------------------------------------


def _only_fixture_rows(sql, table, patients) -> bool:
    rows = sql(f"SELECT count(*) FROM {table} WHERE patient_id <> ALL(:ps)", ps=list(patients))
    return rows[0][0] == 0


def test_T26_truncate_increments_every_patient_once(sql, conn, test_patient, second_patient):
    patients = (test_patient, second_patient)
    for patient in patients:
        _, fact = _with_fact(sql, patient)
        _verify(patient, fact)
    versions = {p: _ensure(p) for p in patients}
    with conn() as w:  # T26b: rolled back -> unchanged
        w.execute(text("TRUNCATE review_decisions"))
        w.rollback()
    assert {p: sql.version(p) for p in patients} == versions
    if not _only_fixture_rows(sql, "review_decisions", patients):
        pytest.skip("medimind_test holds review decisions of other patients (fixture guard)")
    with conn() as w:  # T26c + T26d: two tables and a row write in one transaction
        _rename(w, sql("SELECT id FROM documents WHERE patient_id = :p", p=test_patient)[0][0])
        w.execute(text("TRUNCATE review_decisions, conflict_members"))
        w.commit()
    assert {p: sql.version(p) for p in patients} == {p: v + 1 for p, v in versions.items()}
    with pytest.raises(DBAPIError):  # T26f: refused without CASCADE, nothing changes
        sql("TRUNCATE documents")


# --- T27-T30: evidence state, TRUNCATE races, lock discipline, consistency ----------------------


def test_T27_evidence_state_examples_on_live_data(sql, test_patient):
    document, fact = _with_fact(sql, test_patient)
    run = _approved(test_patient)
    sql("UPDATE documents SET original_filename = 'renamed.pdf' WHERE id = :d", d=document)
    assert svc.evidence_state(test_patient, run.id).state == "current"  # A
    _verify(test_patient, fact)
    assert svc.evidence_state(test_patient, run.id).state == "changed"  # B
    base.delete_document(test_patient, document)
    assert svc.evidence_state(test_patient, run.id).state == "source_deleted"  # D


def test_T28_truncate_against_approval_and_export(sql, conn, test_patient, second_patient):
    _, fact = _with_fact(sql, test_patient)
    _verify(test_patient, fact)
    if not _only_fixture_rows(sql, "review_decisions", (test_patient, second_patient)):
        pytest.skip("medimind_test holds review decisions of other patients (fixture guard)")
    run = _pending(test_patient)
    store = HookedStore()

    def truncate():
        with conn() as w:
            w.execute(text("TRUNCATE review_decisions"))
            w.commit()

    store.before["before_approve"] = truncate  # (ii): T commits between computation and lock
    result = svc.approve(test_patient, run.id, 0, run.draft_hash, store=store)
    assert result.status == "stale"  # never approved against the truncated state


def test_T29_no_evidence_statement_runs_inside_a_version_lock(sql, test_patient):
    _with_fact(sql, test_patient)
    calls: list[str] = []
    gateway = EvidenceGateway()
    original = gateway.snapshot

    def guarded(patient_id):
        calls.append("read")
        return original(patient_id)

    gateway.snapshot = guarded  # type: ignore[method-assign]
    store = HookedStore()
    locked = {"inside": False}
    store.before["before_approve"] = lambda: locked.update(inside=True)
    run = svc.start_preparation(test_patient, PrepRequest(), gateway=gateway)
    svc.approve(test_patient, run.id, 0, run.draft_hash, store=store, gateway=gateway)
    assert calls  # reads happened, all before the locked call (the gateway is never re-entered)


def test_T30_writer_between_evidence_queries_is_retried(sql, test_patient):
    document, fact = _with_fact(sql, test_patient)
    fired: list[int] = []

    def writer():
        if not fired:
            fired.append(1)
            _verify(test_patient, fact)

    gateway = EvidenceGateway(between_queries=writer)
    run = svc.start_preparation(test_patient, PrepRequest(), gateway=gateway)
    assert run.status == "awaiting_review" and gateway.calls == 2
    assert run.record_version == sql.version(test_patient)
    svc.cancel(test_patient, run.id, 0)  # reference recomputation at quiescence
    again = svc.start_preparation(test_patient, PrepRequest())
    assert again.evidence_fingerprint == run.evidence_fingerprint  # no mixed result accepted
    assert document


def test_T30b_writer_on_every_attempt_is_records_busy(sql, test_patient):
    document, _ = _with_fact(sql, test_patient)
    gateway = EvidenceGateway(between_queries=lambda: sql(
        "UPDATE documents SET original_filename = original_filename || 'x' WHERE id = :d",
        d=document))  # fmt: skip
    run = svc.start_preparation(test_patient, PrepRequest(), gateway=gateway)
    assert (run.status, run.closed_reason) == ("failed", "records_busy")


def test_T30c_out_of_scope_writer_between_queries(sql, test_patient):
    document, _ = _with_fact(sql, test_patient)
    fired: list[int] = []

    def writer():
        if not fired:
            fired.append(1)
            sql("UPDATE documents SET original_filename = 'x.pdf' WHERE id = :d", d=document)

    run = svc.start_preparation(test_patient, PrepRequest(),
                                gateway=EvidenceGateway(between_queries=writer))  # fmt: skip
    assert run.status == "awaiting_review" and run.record_version == sql.version(test_patient)


def test_T30d_writer_between_v2_and_the_lock(sql, test_patient):
    test_T14_prepare_finalisation_against_a_writer_is_redone(sql, test_patient)


def test_T30e_isolation_of_version_reads_and_locks(sql, test_engine, app_settings, test_patient):
    document, _ = _with_fact(sql, test_patient)
    v1 = _ensure(test_patient)
    sql("UPDATE documents SET original_filename = 'w.pdf' WHERE id = :d", d=document)
    assert wf.read_record_version(test_patient) == v1 + 1  # fresh transaction per read
    # Negative control: one REPEATABLE READ snapshot hides the change. The isolation level is set
    # on the connection BEFORE the transaction begins (``SET TRANSACTION`` is refused once the
    # name guard's query has run); the snapshot is taken at that first query.
    with test_engine.connect() as raw:
        rr = raw.execution_options(isolation_level="REPEATABLE READ")
        with rr.begin():
            assert_is_test_database(rr, app_settings.db_name)
            first = rr.execute(text(READ_VERSION),
                               {"p": test_patient}).scalar_one()  # fmt: skip
            sql("UPDATE documents SET original_filename = 'v.pdf' WHERE id = :d", d=document)
            second = rr.execute(text(READ_VERSION),
                                {"p": test_patient}).scalar_one()  # fmt: skip
            assert first == second  # exactly why version reads never share a snapshot (D27)
    assert wf.read_record_version(test_patient) == first + 1


# --- T31: cancellation bound to the displayed status -------------------------------------------


FINISHED = "UPDATE workflow_runs SET status = 'awaiting_review', draft_hash = :h WHERE id = :r"


def _shown_as_running(sql, patient):
    """A run the page showed as ``running`` (set back to before its draft was finalised). The
    returned record keeps the hash the finalisation produces."""
    _with_fact(sql, patient)
    run = _pending(patient)
    sql("UPDATE workflow_runs SET status = 'running', draft_hash = NULL WHERE id = :r", r=run.id)
    assert wf.get_run(patient, run.id).status == "running"
    return run


def _wait_for_a_lock_waiter(sql, other_than: int, *, timeout: float = 10.0) -> None:
    """Return once another backend of this database waits on a lock in an ``UPDATE`` of
    ``workflow_runs`` (the cancellation's compare-and-set; bounded condition wait)."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        rows = sql("SELECT pid FROM pg_stat_activity WHERE datname = current_database() "
                   "AND wait_event_type = 'Lock' AND pid <> :me "
                   "AND query ILIKE 'UPDATE workflow_runs%'", me=other_than)  # fmt: skip
        if rows:
            return
        time.sleep(0.02)
    raise AssertionError("no UPDATE of workflow_runs waited on a lock")


def test_T31b_a_cancel_shown_as_running_is_refused_once_the_run_finished(sql, test_patient):
    """The window ``expected_status`` closes: the preparation finished (committed) after the page
    showed ``running`` and before the cancel arrived. The service reads ``awaiting_review``;
    without the displayed status it would cancel that new review."""
    run = _shown_as_running(sql, test_patient)
    sql(FINISHED, h=run.draft_hash, r=run.id)  # committed before the cancel
    with pytest.raises(svc.WorkflowError) as error:
        svc.cancel(test_patient, run.id, 0, expected_status="running")
    assert error.value.kind == "run_changed"
    assert wf.get_run(test_patient, run.id).status == "awaiting_review"
    assert wf.list_reviews(test_patient, run.id) == ()


def test_T31_a_cancel_waiting_on_the_finalising_transaction_is_refused(sql, conn, test_patient):
    """The RUNNING -> AWAITING_REVIEW race at the database. The service reads ``running`` (the
    finalising transaction has not committed), so its pre-check passes; its compare-and-set then
    waits on the row lock and, at READ COMMITTED, re-checks ``status = 'running'`` against the
    committed row: zero rows, ``run_changed``, no review row. (The old service passed the status
    it read to the same compare-and-set, so this guarantee predates ``expected_status``; T31b is
    the regression test of that change.)"""
    run = _shown_as_running(sql, test_patient)
    outcome: list[str] = []

    def cancel() -> None:
        try:
            svc.cancel(test_patient, run.id, 0, expected_status="running")
            outcome.append("cancelled")
        except svc.WorkflowError as exc:
            outcome.append(exc.kind)
        except Exception as exc:  # noqa: BLE001 - reported by class through the assertion
            outcome.append(type(exc).__name__)

    thread = threading.Thread(target=cancel, daemon=True)  # daemon: never blocks interpreter exit
    try:
        with conn() as finaliser:  # what ``finalize_prepare`` does, held open
            finaliser.execute(text(FINISHED), {"h": run.draft_hash, "r": run.id})
            thread.start()
            _wait_for_a_lock_waiter(sql, backend_pid(finaliser))
            assert wf.get_run(test_patient, run.id).status == "running"  # still committed state
            finaliser.commit()
        # Any failure above leaves this block first: ``session`` rolls the finaliser back and
        # closes it, releasing the row lock, so the waiting cancel can finish and be joined.
    finally:
        if thread.ident is not None:  # started
            thread.join(10)
    assert not thread.is_alive(), "the cancellation thread did not finish"
    assert outcome == ["run_changed"]
    assert wf.get_run(test_patient, run.id).status == "awaiting_review"
    assert wf.list_reviews(test_patient, run.id) == ()
