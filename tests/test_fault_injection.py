"""Fault injection for the reliability matrix (Phase 8 WS4; docs/RELIABILITY.md).

Each test injects one failure with an in-memory fake and pins what the system does with it. No
database, parser, model or network is used: database outages are simulated by raising
SQLAlchemy's ``OperationalError`` from a fake (never by stopping or changing a real database).
Row ids (R1, R2, ...) refer to the matrix in docs/RELIABILITY.md.

What these tests must NOT find: an automatic retry, an automatic stale-claim recovery, or a
failure that is silently turned into success. Every fault either propagates unchanged, is
recorded as a fixed kind, or is reported per stage; a retry is always the caller's next call.

Fixtures and fakes are reused from the existing unit suites (imported, not copied). All data is
fictional. Written in Phase 8 and NOT run yet (verification deferred).
"""

import datetime as dt
import logging
import uuid
from collections.abc import Callable
from pathlib import Path

import pytest
from sqlalchemy.exc import OperationalError

from app.core.config import Settings
from app.core.errors import RetrievalError
from app.retrieval.evidence import RetrievalConfig, RetrievalMode
from app.services import appointment_prep as prep
from app.services import copilot, ui_runtime
from app.services import copilot_tools as tools
from app.services import document_pipeline as pipe
from app.services import process_document as svc
from app.services.document_pipeline import error_kind
from app.ui import texts
from app.workflows.contracts import PrepRequest
from app.workflows.reasons import WorkflowError
from tests.fixtures import pdfs
from tests.test_appointment_prep_service import P, env  # noqa: F401 (fixture)
from tests.test_copilot_service import ask, fakes  # noqa: F401 (fixture)
from tests.test_document_pipeline import Doc, world  # noqa: F401 (fixture)
from tests.test_process_document import FakeParser, FakeRecords, _ref

SECRET = "Fictional Person 01/02/1980 HbA1c 6.2"  # must never reach a result, kind or log


def _db_error() -> OperationalError:
    """A driver-level failure as SQLAlchemy raises it, carrying sensitive-looking text."""
    return OperationalError(
        "SELECT 1", {"p": SECRET}, Exception(f"server closed the connection: {SECRET}")
    )


def _raiser(exc: BaseException) -> Callable[..., object]:
    def fail(*args: object, **kwargs: object) -> object:
        raise exc

    return fail


# --- parse protocol (R1 database disconnect, R2 transaction rollback) --------------------------


@pytest.fixture
def parse_settings(tmp_path: Path) -> Settings:
    return Settings(data_dir=tmp_path / "data")


@pytest.fixture
def parse_patient() -> uuid.UUID:
    return uuid.uuid4()


@pytest.fixture
def stored(parse_settings: Settings, parse_patient: uuid.UUID):  # noqa: ANN201
    from app.ingestion.storage import store_original

    return store_original(parse_settings, parse_patient, pdfs.native_pdf(2))


def test_r1_db_failure_at_the_claim_propagates_and_parses_nothing(
    parse_settings, parse_patient, stored, monkeypatch
) -> None:
    """Tx A fails: no claim exists, so nothing is parsed and no failure is recorded."""
    records = FakeRecords(_ref(stored))
    records.install(monkeypatch)
    boom = _db_error()
    monkeypatch.setattr(svc, "claim_document_for_parsing", _raiser(boom))
    parser = FakeParser(stored)
    with pytest.raises(OperationalError) as caught:
        svc.process_document(parse_settings, parser, parse_patient, records.ref.id)
    assert caught.value is boom
    assert parser.calls == 0 and records.recorded == [] and records.persisted == []


def test_r1_r2_db_failure_at_tx_b_is_recorded_and_a_manual_retry_reuses_the_outputs(
    parse_settings, parse_patient, stored, monkeypatch
) -> None:
    """Tx B fails mid-stage: no pages (all or none), the run is recorded as ``database_error``
    (Tx C), the original exception propagates, and the caller's next call reuses the published
    outputs without parsing again. Nothing retries by itself."""
    records = FakeRecords(_ref(stored))
    records.install(monkeypatch)
    boom = _db_error()
    monkeypatch.setattr(svc, "persist_ir_pages", _raiser(boom))
    parser = FakeParser(stored)

    with pytest.raises(OperationalError) as caught:
        svc.process_document(parse_settings, parser, parse_patient, records.ref.id)
    assert caught.value is boom
    assert records.persisted == []  # Tx B wrote nothing
    assert records.recorded == [(records.runs[0], "database_error", "OperationalError")]
    assert parser.calls == 1 and len(records.runs) == 1  # no automatic second attempt

    monkeypatch.setattr(svc, "persist_ir_pages", records.persist)  # the database is back
    result = svc.process_document(parse_settings, parser, parse_patient, records.ref.id)
    assert parser.calls == 1  # reused, not parsed again
    assert result.reused_outputs and result.producing_run_id == records.runs[0]


def test_r1_db_failure_at_tx_b_and_tx_c_keeps_the_original_and_leaves_the_claim_to_go_stale(
    parse_settings, parse_patient, stored, monkeypatch, caplog
) -> None:
    """Both writes fail: the Tx B error is re-raised unchanged, nothing is recorded, the claim
    stays ``running`` and becomes stale; it is recovered only explicitly (R4)."""
    caplog.set_level(logging.DEBUG)
    records = FakeRecords(_ref(stored), record_raises=_db_error())
    records.install(monkeypatch)
    boom = _db_error()
    monkeypatch.setattr(svc, "persist_ir_pages", _raiser(boom))
    with pytest.raises(OperationalError) as caught:
        svc.process_document(parse_settings, FakeParser(stored), parse_patient, records.ref.id)
    assert caught.value is boom
    assert records.recorded == []
    assert "Parse failure could not be recorded" in caplog.text
    assert SECRET not in caplog.text


def test_r4_the_service_never_recovers_a_stale_claim_by_itself(
    parse_settings, parse_patient, stored, monkeypatch
) -> None:
    """The default call asks for no recovery; only an explicit ``recover_stale=True`` does."""
    records = FakeRecords(_ref(stored))
    records.install(monkeypatch)
    asked: list[bool] = []

    def claim(patient_id, document_id, *, component_versions, recover_stale):  # noqa: ANN001, ANN202
        asked.append(recover_stale)
        return records.claim(
            patient_id, document_id, component_versions=component_versions,
            recover_stale=recover_stale,
        )  # fmt: skip

    monkeypatch.setattr(svc, "claim_document_for_parsing", claim)
    svc.process_document(parse_settings, FakeParser(stored), parse_patient, records.ref.id)
    assert asked == [False]


def test_r4_the_pipeline_never_asks_for_stale_recovery(monkeypatch) -> None:
    """``run_document_pipeline`` passes no ``recover_stale``: a stale claim stays ``blocked``."""
    seen: list[dict] = []

    def process(settings, parser, patient_id, document_id, **kwargs):  # noqa: ANN001, ANN202
        seen.append(kwargs)
        raise svc.DocumentProcessingError("busy", kind="already_running")

    doc = Doc()
    monkeypatch.setattr(pipe, "process_document", process)
    monkeypatch.setattr(pipe, "get_document", lambda patient_id, document_id: None)
    not_parsed = _raiser(svc.DocumentProcessingError("x", kind="not_parsed"))
    for name in (
        "classify_document", "check_document_identity", "index_document", "extract_document",
        "extract_clinical_document",
    ):  # fmt: skip
        monkeypatch.setattr(pipe, name, not_parsed)
    result = pipe.run_document_pipeline(None, None, None, doc.patient_id, doc.id)  # type: ignore[arg-type]
    assert seen == [{}]
    assert (result.stage(pipe.PARSE).status, result.stage(pipe.PARSE).reason) == (
        pipe.BLOCKED,
        "already_running",
    )


# --- document pipeline (R7 partial document failure, R9 model failure) -------------------------

_ERROR_FIELD = {
    pipe.PARSE: "parse_error",
    pipe.CLASSIFY: "classify_error",
    pipe.IDENTITY: "identity_error",
    pipe.INDEX: "index_error",
    pipe.EXTRACT: "extract_error",
    pipe.CLINICAL_EXTRACT: "clinical_error",
}


@pytest.mark.parametrize("stage", pipe.STAGES)
def test_r7_a_db_failure_in_one_stage_is_reported_and_retried_only_on_rerun(world, stage) -> None:  # noqa: F811
    """One fault per stage: that stage is ``failed`` with ``database_error``; every stage is
    still reported, no exception escapes, and only the caller's rerun attempts it again."""
    doc = Doc(**{_ERROR_FIELD[stage]: _db_error()})
    w = world(doc)
    first = pipe.run_document_pipeline(None, None, None, doc.patient_id, doc.id)  # type: ignore[arg-type]
    failed = first.stage(stage)
    assert (failed.status, failed.reason, failed.error_class) == (
        pipe.FAILED,
        "database_error",
        "OperationalError",
    )
    assert [s.stage for s in first.stages] == list(pipe.STAGES)
    assert sum(s.status == pipe.FAILED for s in first.stages) == 1
    assert SECRET not in repr(first)
    assert w.calls.count((stage, doc.id)) == 1  # attempted once, not retried

    setattr(doc, _ERROR_FIELD[stage], None)  # the database is back; the caller reruns
    second = pipe.run_document_pipeline(None, None, None, doc.patient_id, doc.id)  # type: ignore[arg-type]
    assert second.stage(stage).status == pipe.SUCCEEDED
    assert not any(s.status == pipe.FAILED for s in second.stages)


def test_r7_a_failing_document_does_not_stop_the_next_one(world) -> None:  # noqa: F811
    bad = Doc(created=0, parse_error=_db_error())
    good = Doc(created=1)
    world(bad, good)
    results = pipe.run_patient_pipeline(None, None, None, bad.patient_id)  # type: ignore[arg-type]
    assert [r.document_id for r in results] == [bad.id, good.id]
    assert results[0].stage(pipe.PARSE).reason == "database_error"
    assert results[1].indexed and results[1].extracted


@pytest.mark.parametrize("kind", ["model_not_available", "revision_not_configured"])
def test_r9_a_missing_model_fails_only_the_index_stage(world, kind) -> None:  # noqa: F811
    """The embedder cannot load: index is ``failed`` with the fixed kind; extraction, which needs
    no model, still completes."""
    doc = Doc(index_error=RetrievalError(SECRET, kind=kind))
    world(doc)
    result = pipe.run_document_pipeline(None, None, None, doc.patient_id, doc.id)  # type: ignore[arg-type]
    index = result.stage(pipe.INDEX)
    assert (index.status, index.reason, index.error_class) == (pipe.FAILED, kind, "RetrievalError")
    assert result.extracted
    assert result.stage(pipe.CLINICAL_EXTRACT).status == pipe.SUCCEEDED
    assert SECRET not in repr(result)


def test_r9_without_an_approved_revision_the_embedder_refuses_with_a_fixed_kind() -> None:
    embedder = ui_runtime.make_embedder(Settings())
    for call in (lambda: embedder.embed_passages(["x"]), lambda: embedder.embed_query("x")):
        with pytest.raises(RetrievalError) as caught:
            call()
        assert caught.value.kind == "revision_not_configured"


# --- copilot fails closed (R9 model failure, R10 retrieval failure) -----------------------------


class SpyGenerator:
    """A generator that must never be reached after an upstream fault."""

    label = "spy"

    def __init__(self) -> None:
        self.calls = 0

    def generate(self, *args: object, **kwargs: object) -> object:
        self.calls += 1
        raise AssertionError("the generator must not run after a fault")


def _lexical() -> copilot.RetrievalDeps:
    return copilot.RetrievalDeps(RetrievalConfig(mode=RetrievalMode.LEXICAL), None, None)


def test_r1_a_db_failure_in_a_fact_tool_fails_closed(fakes, monkeypatch) -> None:  # noqa: F811
    boom = _db_error()
    monkeypatch.setattr(tools, "run_tool", _raiser(boom))
    spy = SpyGenerator()
    with pytest.raises(OperationalError) as caught:
        ask("What was my latest HbA1c?", generator=spy)
    assert caught.value is boom and spy.calls == 0
    assert error_kind(caught.value) == "database_error"
    assert texts.reason_text("database_error") == texts.REASONS["database_error"]


@pytest.mark.parametrize(
    "fault",
    [
        RetrievalError(SECRET, kind="model_not_available"),
        RetrievalError(SECRET, kind="revision_not_configured"),
        _db_error(),
    ],
)
def test_r9_r10_a_retrieval_failure_fails_closed(fakes, monkeypatch, fault) -> None:  # noqa: F811
    """Search raises (model missing, database down): no answer object, no generation."""
    monkeypatch.setattr(copilot, "search_evidence", _raiser(fault))
    spy = SpyGenerator()
    with pytest.raises(type(fault)) as caught:
        ask("Which laboratory issued my reports?", generator=spy, retrieval=_lexical())
    assert caught.value is fault and spy.calls == 0
    kind = error_kind(caught.value)
    assert SECRET not in kind and SECRET not in texts.reason_text(kind)


def test_r10_a_db_failure_in_the_source_check_fails_closed(fakes, monkeypatch) -> None:  # noqa: F811
    """The catalog (this patient's stored evidence) cannot be read: nothing is generated."""
    boom = _db_error()
    monkeypatch.setattr(copilot, "_catalog", _raiser(boom))
    spy = SpyGenerator()
    with pytest.raises(OperationalError):
        ask("What was my latest HbA1c?", generator=spy)
    assert spy.calls == 0


# --- appointment preparation (R1 during a workflow, R11 interruption) --------------------------


def test_r1_r11_a_db_failure_while_preparing_leaves_the_run_running_until_the_stale_rule(
    env,  # noqa: F811
) -> None:
    """A raw database error mid-prepare propagates; the run stays ``running`` (no draft) and
    blocks a new run. Only after ``STALE_RUNNING_SECONDS``, on the patient's next action, the
    existing on-access rule marks it ``failed``/``interrupted``. Nothing runs in the background
    and nothing is resumed: the next run starts from PostgreSQL evidence."""
    _, store, gateway = env
    boom = _db_error()
    gateway.between_queries = _raiser(boom)
    with pytest.raises(OperationalError) as caught:
        prep.start_preparation(P, PrepRequest(), store=store, gateway=gateway)
    assert caught.value is boom
    (row,) = store.runs.values()
    assert row["status"] == "running" and store.drafts == {}

    gateway.between_queries = None  # the database is back
    with pytest.raises(WorkflowError) as refused:
        prep.start_preparation(P, PrepRequest(), store=store, gateway=gateway)
    assert refused.value.kind == "run_active"

    row["updated_at"] -= dt.timedelta(seconds=prep.STALE_RUNNING_SECONDS + 1)
    fresh = prep.start_preparation(P, PrepRequest(), store=store, gateway=gateway)
    assert (row["status"], row["closed_reason"]) == ("failed", "interrupted")
    assert fresh.status == "awaiting_review" and fresh.id != row["id"]
