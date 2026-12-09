"""Patient-scoped repository of the Phase 7 workflow (docs/PHASE_7_PLAN.md §5, §7, §11).

Every public function takes ``patient_id`` first and filters by it. Rules:
- workflow rows hold identifiers, codes, counts and hashes only (no medical text, no export bytes);
- ``patient_record_versions`` is READ and LOCKED here, never incremented (the 0006 triggers do
  that); ``ensure_record_version`` only creates a missing row with version 0;
- version reads and locking transactions run at READ COMMITTED, set explicitly, each in its own
  transaction (D27): two version reads never share a snapshot, and a locked ``SELECT ... FOR
  UPDATE/SHARE`` returns the newest committed version after any wait;
- no evidence table is read while a version row is locked (D24): locking functions touch only
  ``patient_record_versions`` and ``workflow_*`` rows;
- every status change is a compare-and-set on (status, review_round[, draft_hash]); zero rows
  updated means ``run_changed``.
"""

import datetime as dt
import uuid
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Final

from sqlalchemy import delete, exists, func, insert, select, text, update
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.core.errors import MediMindError
from app.records.db import session_scope
from app.records.models import (
    Patient,
    PatientRecordVersion,
    WorkflowDraft,
    WorkflowExport,
    WorkflowReview,
    WorkflowRun,
    WorkflowStep,
)

LOCK_TIMEOUT: Final = "5s"
ACTIVE: Final = ("running", "awaiting_review")
FINAL: Final = ("approved", "rejected", "failed", "cancelled", "stale")
LOCK_NOT_AVAILABLE: Final = "55P03"
ACTIVE_INDEX: Final = "uq_workflow_runs_one_active_per_patient"

# Outcomes of locked operations
OK: Final = "ok"
VERSION_CHANGED: Final = "version_changed"
RUN_CHANGED: Final = "run_changed"


class WorkflowRecordError(MediMindError):
    """A refused workflow write. ``kind``: ``patient_not_found``, ``run_not_found``,
    ``run_active``, ``records_busy``. The message never contains record text."""

    def __init__(self, message: str, *, kind: str) -> None:
        super().__init__(message)
        self.kind = kind


@dataclass(frozen=True)
class RunRecord:
    id: uuid.UUID
    patient_id: uuid.UUID
    status: str
    closed_reason: str | None
    review_round: int
    request: dict[str, Any]
    versions: dict[str, Any]
    record_version: int | None
    evidence_fingerprint: str | None
    draft_hash: str | None
    section_hashes: dict[str, Any] | None
    changed_sections: tuple[str, ...]
    created_at: dt.datetime
    updated_at: dt.datetime
    finished_at: dt.datetime | None


@dataclass(frozen=True)
class DraftRecord:
    run_id: uuid.UUID
    review_round: int
    manifest: dict[str, Any] = field(repr=False)
    record_version: int
    draft_hash: str
    evidence_fingerprint: str


@dataclass(frozen=True)
class ReviewRecord:
    id: uuid.UUID
    run_id: uuid.UUID
    review_round: int
    decision: str
    exclusion_revision: dict[str, Any] | None
    record_version: int | None
    draft_hash: str | None
    evidence_fingerprint: str | None
    decided_at: dt.datetime


@dataclass(frozen=True)
class StepRecord:
    review_round: int
    seq: int
    step: str
    attempt: int
    status: str
    duration_ms: int
    counts: dict[str, int]
    issue_codes: tuple[str, ...]


@dataclass(frozen=True)
class ExportRecord:
    id: uuid.UUID
    run_id: uuid.UUID
    patient_id: uuid.UUID
    approval_review_id: uuid.UUID
    record_version: int
    evidence_fingerprint: str
    draft_hash: str
    body_hash: str
    content_hash: str
    format_version: str
    verified_at: dt.datetime


@dataclass(frozen=True)
class AuthorizedExport:
    record: ExportRecord
    data: bytes = field(repr=False)


def _run(row: WorkflowRun) -> RunRecord:
    return RunRecord(
        id=row.id,
        patient_id=row.patient_id,
        status=row.status,
        closed_reason=row.closed_reason,
        review_round=row.review_round,
        request=dict(row.request),
        versions=dict(row.versions),
        record_version=row.record_version,
        evidence_fingerprint=row.evidence_fingerprint,
        draft_hash=row.draft_hash,
        section_hashes=row.section_hashes,
        changed_sections=tuple(row.changed_sections or ()),
        created_at=row.created_at,
        updated_at=row.updated_at,
        finished_at=row.finished_at,
    )


def _review(row: WorkflowReview) -> ReviewRecord:
    return ReviewRecord(
        id=row.id,
        run_id=row.run_id,
        review_round=row.review_round,
        decision=row.decision,
        exclusion_revision=row.exclusion_revision,
        record_version=row.record_version,
        draft_hash=row.draft_hash,
        evidence_fingerprint=row.evidence_fingerprint,
        decided_at=row.decided_at,
    )


def _export(row: WorkflowExport) -> ExportRecord:
    return ExportRecord(
        id=row.id,
        run_id=row.run_id,
        patient_id=row.patient_id,
        approval_review_id=row.approval_review_id,
        record_version=row.record_version,
        evidence_fingerprint=row.evidence_fingerprint,
        draft_hash=row.draft_hash,
        body_hash=row.body_hash,
        content_hash=row.content_hash,
        format_version=row.format_version,
        verified_at=row.verified_at,
    )


@contextmanager
def _read_committed(factory: sessionmaker[Session] | None) -> Iterator[Session]:
    """A fresh transaction, explicitly READ COMMITTED (first statement), with a lock timeout."""
    with session_scope(factory) as session:
        session.execute(text("SET TRANSACTION ISOLATION LEVEL READ COMMITTED"))
        session.execute(text(f"SET LOCAL lock_timeout = '{LOCK_TIMEOUT}'"))
        yield session


def _busy(exc: DBAPIError) -> bool:
    return getattr(exc.orig, "sqlstate", None) == LOCK_NOT_AVAILABLE


def _lock_version(session: Session, patient_id: uuid.UUID, *, share: bool) -> int:
    statement = select(PatientRecordVersion.version).where(
        PatientRecordVersion.patient_id == patient_id
    )
    statement = statement.with_for_update(read=share)
    version = session.scalar(statement)
    if version is None:  # never treated as version 0 (T17)
        raise WorkflowRecordError(
            f"No record version for patient {patient_id}", kind="patient_not_found"
        )
    return int(version)


@contextmanager
def _busy_as_error() -> Iterator[None]:
    busy = False
    try:
        yield
    except DBAPIError as exc:
        if not _busy(exc):
            raise
        busy = True
    if busy:  # raised outside the except block: no chained driver error is kept
        raise WorkflowRecordError("Records are being updated", kind="records_busy")


# --- record versions --------------------------------------------------------------------------


def ensure_record_version(
    patient_id: uuid.UUID, *, factory: sessionmaker[Session] | None = None
) -> None:
    """Create the patient's version row (version 0) if missing. Idempotent, own transaction."""
    missing = False
    with session_scope(factory) as session:
        if not session.scalar(select(exists().where(Patient.id == patient_id))):
            missing = True
        else:
            session.execute(
                text(
                    "INSERT INTO patient_record_versions (patient_id, version, last_xact) "
                    "VALUES (:p, 0, NULL) ON CONFLICT (patient_id) DO NOTHING"
                ),
                {"p": patient_id},
            )
    if missing:
        raise WorkflowRecordError(f"Patient {patient_id} not found", kind="patient_not_found")


def read_record_version(
    patient_id: uuid.UUID, *, factory: sessionmaker[Session] | None = None
) -> int:
    """The committed version, read in its OWN READ COMMITTED transaction (never a shared one)."""
    with _read_committed(factory) as session:
        version = session.scalar(
            select(PatientRecordVersion.version).where(
                PatientRecordVersion.patient_id == patient_id
            )
        )
    if version is None:
        raise WorkflowRecordError(
            f"No record version for patient {patient_id}", kind="patient_not_found"
        )
    return int(version)


# --- runs and steps ---------------------------------------------------------------------------


def create_run(
    patient_id: uuid.UUID,
    request: Mapping[str, Any],
    versions: Mapping[str, str],
    *,
    workflow_type: str = "appointment_prep",
    factory: sessionmaker[Session] | None = None,
) -> RunRecord:
    active = False
    try:
        with session_scope(factory) as session:
            row = WorkflowRun(
                patient_id=patient_id,
                workflow_type=workflow_type,
                status="running",
                request=dict(request),
                versions=dict(versions),
            )
            session.add(row)
            session.flush()
            session.refresh(row)
            record = _run(row)
    except IntegrityError as exc:
        name = getattr(getattr(exc.orig, "diag", None), "constraint_name", None)
        if name != ACTIVE_INDEX:
            raise
        active = True
    if active:
        raise WorkflowRecordError("Another preparation is already active", kind="run_active")
    return record


def get_run(
    patient_id: uuid.UUID, run_id: uuid.UUID, *, factory: sessionmaker[Session] | None = None
) -> RunRecord:
    with session_scope(factory) as session:
        row = session.scalar(
            select(WorkflowRun).where(
                WorkflowRun.id == run_id, WorkflowRun.patient_id == patient_id
            )
        )
        record = _run(row) if row else None
    if record is None:  # another patient's run looks exactly like a missing one
        raise WorkflowRecordError(f"Run {run_id} not found", kind="run_not_found")
    return record


def list_runs(
    patient_id: uuid.UUID, *, limit: int = 20, factory: sessionmaker[Session] | None = None
) -> tuple[RunRecord, ...]:
    with session_scope(factory) as session:
        rows = session.scalars(
            select(WorkflowRun)
            .where(WorkflowRun.patient_id == patient_id)
            .order_by(WorkflowRun.created_at.desc(), WorkflowRun.id.desc())
            .limit(max(1, min(limit, 100)))
        ).all()
        return tuple(_run(r) for r in rows)


def add_step(
    patient_id: uuid.UUID,
    run_id: uuid.UUID,
    *,
    review_round: int,
    seq: int,
    step: str,
    attempt: int,
    status: str,
    duration_ms: int,
    counts: Mapping[str, int],
    issue_codes: Sequence[str] = (),
    error_kind: str | None = None,
    error_class: str | None = None,
    factory: sessionmaker[Session] | None = None,
) -> bool:
    """Insert a step row only while the run is ``running`` in this round (no duplicates: the
    (run, round, seq) key is unique). Returns False when the run moved on (cancelled)."""
    with session_scope(factory) as session:
        live = select(WorkflowRun.id).where(
            WorkflowRun.id == run_id,
            WorkflowRun.patient_id == patient_id,
            WorkflowRun.status == "running",
            WorkflowRun.review_round == review_round,
        )
        if session.scalar(live.with_for_update()) is None:
            return False
        session.execute(
            insert(WorkflowStep).values(
                run_id=run_id,
                patient_id=patient_id,
                review_round=review_round,
                seq=seq,
                step=step,
                attempt=attempt,
                status=status,
                duration_ms=max(0, int(duration_ms)),
                counts={k: int(v) for k, v in counts.items()},
                issue_codes=list(issue_codes),
                error_kind=error_kind,
                error_class=error_class,
            )
        )
        session.execute(
            update(WorkflowRun).where(WorkflowRun.id == run_id).values(updated_at=func.now())
        )
        return True


def list_steps(
    patient_id: uuid.UUID, run_id: uuid.UUID, *, factory: sessionmaker[Session] | None = None
) -> tuple[StepRecord, ...]:
    with session_scope(factory) as session:
        rows = session.scalars(
            select(WorkflowStep)
            .where(WorkflowStep.patient_id == patient_id, WorkflowStep.run_id == run_id)
            .order_by(WorkflowStep.review_round, WorkflowStep.seq)
        ).all()
        return tuple(
            StepRecord(
                r.review_round,
                r.seq,
                r.step,
                r.attempt,
                r.status,
                r.duration_ms,
                dict(r.counts),
                tuple(r.issue_codes),
            )
            for r in rows
        )


def _cas(
    session: Session,
    patient_id: uuid.UUID,
    run_id: uuid.UUID,
    *,
    expected: str,
    review_round: int | None,
    values: dict[str, Any],
    draft_hash: str | None = None,
) -> bool:
    conditions = [
        WorkflowRun.id == run_id,
        WorkflowRun.patient_id == patient_id,
        WorkflowRun.status == expected,
    ]
    if review_round is not None:
        conditions.append(WorkflowRun.review_round == review_round)
    if draft_hash is not None:
        conditions.append(WorkflowRun.draft_hash == draft_hash)
    if values.get("status") in FINAL:
        values = {**values, "finished_at": func.now()}
    result = session.execute(
        update(WorkflowRun)
        .where(*conditions)
        .values(**values, updated_at=func.now())
        .returning(WorkflowRun.id)
    )
    return result.scalar_one_or_none() is not None


def fail_run(
    patient_id: uuid.UUID,
    run_id: uuid.UUID,
    *,
    reason: str,
    error_kind: str | None = None,
    error_class: str | None = None,
    factory: sessionmaker[Session] | None = None,
) -> bool:
    with session_scope(factory) as session:
        return _cas(
            session,
            patient_id,
            run_id,
            expected="running",
            review_round=None,
            values={
                "status": "failed",
                "closed_reason": reason,
                "error_kind": error_kind,
                "error_class": error_class,
            },
        )


def fail_stale_running(
    patient_id: uuid.UUID, *, older_than_seconds: int, factory: sessionmaker[Session] | None = None
) -> int:
    """Runs left ``running`` by a dead process become ``failed``/``interrupted`` (ADR-032 style)."""
    with session_scope(factory) as session:
        result = session.execute(
            update(WorkflowRun)
            .where(
                WorkflowRun.patient_id == patient_id,
                WorkflowRun.status == "running",
                WorkflowRun.updated_at
                < func.now() - text(f"interval '{int(older_than_seconds)} seconds'"),
            )
            .values(
                status="failed",
                closed_reason="interrupted",
                finished_at=func.now(),
                updated_at=func.now(),
            )
            .returning(WorkflowRun.id)
        )
        return len(result.all())


def finalize_prepare(
    patient_id: uuid.UUID,
    run_id: uuid.UUID,
    *,
    review_round: int,
    expected_version: int,
    manifest: Mapping[str, Any],
    evidence_fingerprint: str,
    included_fp: str,
    excluded_fp: str,
    section_hashes: Mapping[str, Any],
    draft_hash: str,
    format_version: str,
    factory: sessionmaker[Session] | None = None,
) -> str:
    """Compute-then-lock step 3 for prepare: version locked FOR UPDATE must equal the version the
    draft was computed at; then the draft and ``running -> awaiting_review`` commit together."""
    with _busy_as_error(), _read_committed(factory) as session:
        if _lock_version(session, patient_id, share=False) != expected_version:
            session.rollback()
            return VERSION_CHANGED
        changed = _cas(
            session,
            patient_id,
            run_id,
            expected="running",
            review_round=review_round,
            values={
                "status": "awaiting_review",
                "record_version": expected_version,
                "evidence_fingerprint": evidence_fingerprint,
                "included_fp": included_fp,
                "excluded_fp": excluded_fp,
                "section_hashes": dict(section_hashes),
                "draft_hash": draft_hash,
            },
        )
        if not changed:
            session.rollback()
            return RUN_CHANGED
        session.add(
            WorkflowDraft(
                run_id=run_id,
                patient_id=patient_id,
                review_round=review_round,
                manifest=dict(manifest),
                record_version=expected_version,
                draft_hash=draft_hash,
                evidence_fingerprint=evidence_fingerprint,
                format_version=format_version,
            )
        )
        return OK


def get_draft(
    patient_id: uuid.UUID,
    run_id: uuid.UUID,
    review_round: int,
    *,
    factory: sessionmaker[Session] | None = None,
) -> DraftRecord | None:
    with session_scope(factory) as session:
        row = session.scalar(
            select(WorkflowDraft).where(
                WorkflowDraft.patient_id == patient_id,
                WorkflowDraft.run_id == run_id,
                WorkflowDraft.review_round == review_round,
            )
        )
        if row is None:
            return None
        return DraftRecord(
            row.run_id,
            row.review_round,
            dict(row.manifest),
            row.record_version,
            row.draft_hash,
            row.evidence_fingerprint,
        )


# --- review decisions -------------------------------------------------------------------------


def approve_run(
    patient_id: uuid.UUID,
    run_id: uuid.UUID,
    *,
    review_round: int,
    draft_hash: str,
    evidence_fingerprint: str,
    expected_version: int,
    factory: sessionmaker[Session] | None = None,
) -> str:
    """Compute-then-lock step 3 for approval. Under ``FOR UPDATE`` of the version row: the version
    must still equal the one the fingerprint was computed at, and the run must still be awaiting
    review in this round with this draft and fingerprint. The review row and the status change
    commit together; any later evidence writer waits for this commit."""
    with _busy_as_error(), _read_committed(factory) as session:
        if _lock_version(session, patient_id, share=False) != expected_version:
            session.rollback()
            return VERSION_CHANGED
        changed = session.execute(
            update(WorkflowRun)
            .where(
                WorkflowRun.id == run_id,
                WorkflowRun.patient_id == patient_id,
                WorkflowRun.status == "awaiting_review",
                WorkflowRun.review_round == review_round,
                WorkflowRun.draft_hash == draft_hash,
                WorkflowRun.evidence_fingerprint == evidence_fingerprint,
            )
            .values(status="approved", finished_at=func.now(), updated_at=func.now())
            .returning(WorkflowRun.id)
        ).scalar_one_or_none()
        if changed is None:
            session.rollback()
            return RUN_CHANGED
        session.add(
            WorkflowReview(
                run_id=run_id,
                patient_id=patient_id,
                review_round=review_round,
                decision="approve",
                record_version=expected_version,
                draft_hash=draft_hash,
                evidence_fingerprint=evidence_fingerprint,
            )
        )
        return OK


def decide_run(
    patient_id: uuid.UUID,
    run_id: uuid.UUID,
    *,
    decision: str,
    review_round: int,
    expected_status: str,
    draft_hash: str | None = None,
    exclusion_revision: Mapping[str, Any] | None = None,
    factory: sessionmaker[Session] | None = None,
) -> str:
    """``reject``, ``cancel`` or ``revise_exclusions``: compare-and-set plus the review row."""
    if decision == "reject":
        values: dict[str, Any] = {"status": "rejected", "closed_reason": "rejected"}
    elif decision == "cancel":
        values = {"status": "cancelled", "closed_reason": "cancelled"}
    elif decision == "revise_exclusions":
        if exclusion_revision is None:
            raise ValueError("revise_exclusions needs the revision")
        values = {
            "status": "running",
            "review_round": review_round + 1,
            "record_version": None,
            "evidence_fingerprint": None,
            "included_fp": None,
            "excluded_fp": None,
            "section_hashes": None,
            "draft_hash": None,
        }
    else:
        raise ValueError(f"unknown decision {decision!r}")
    with session_scope(factory) as session:
        if not _cas(
            session,
            patient_id,
            run_id,
            expected=expected_status,
            review_round=review_round,
            values=values,
            draft_hash=draft_hash,
        ):
            session.rollback()
            return RUN_CHANGED
        session.add(
            WorkflowReview(
                run_id=run_id,
                patient_id=patient_id,
                review_round=review_round,
                decision=decision,
                exclusion_revision=dict(exclusion_revision) if exclusion_revision else None,
                draft_hash=draft_hash,
            )
        )
        return OK


def mark_stale(
    patient_id: uuid.UUID,
    run_id: uuid.UUID,
    *,
    review_round: int,
    reason: str,
    changed_sections: Sequence[str] = (),
    factory: sessionmaker[Session] | None = None,
) -> bool:
    with session_scope(factory) as session:
        return _cas(
            session,
            patient_id,
            run_id,
            expected="awaiting_review",
            review_round=review_round,
            values={
                "status": "stale",
                "closed_reason": reason,
                "changed_sections": list(changed_sections),
            },
        )


def list_reviews(
    patient_id: uuid.UUID, run_id: uuid.UUID, *, factory: sessionmaker[Session] | None = None
) -> tuple[ReviewRecord, ...]:
    with session_scope(factory) as session:
        rows = session.scalars(
            select(WorkflowReview)
            .where(WorkflowReview.patient_id == patient_id, WorkflowReview.run_id == run_id)
            .order_by(WorkflowReview.review_round)
        ).all()
        return tuple(_review(r) for r in rows)


# --- exports (authorisations only; D26, D28) ------------------------------------------------


def authorize_export(
    patient_id: uuid.UUID,
    run_id: uuid.UUID,
    *,
    export_id: uuid.UUID,
    expected_version: int,
    evidence_fingerprint: str,
    draft_hash: str,
    body_hash: str,
    format_version: str,
    render: Callable[[uuid.UUID, dt.datetime], bytes],
    content_hash: Callable[[bytes], str],
    factory: sessionmaker[Session] | None = None,
) -> AuthorizedExport | str:
    """Compute-then-lock step 3 for export: ``FOR SHARE`` of the version row; the version must
    still equal ``expected_version`` and the approval must hold this exact ``F`` and draft hash.
    ``render`` (pure, no evidence reads) builds the bytes with the header (export id and
    ``verified_at``); the authorisation row is written in the same transaction. The bytes are
    returned to the caller and never stored."""
    with _busy_as_error(), _read_committed(factory) as session:
        if _lock_version(session, patient_id, share=True) != expected_version:
            session.rollback()
            return VERSION_CHANGED
        approval = session.scalar(
            select(WorkflowReview)
            .join(
                WorkflowRun,
                (WorkflowRun.id == WorkflowReview.run_id)
                & (WorkflowRun.patient_id == WorkflowReview.patient_id),
            )
            .where(
                WorkflowReview.patient_id == patient_id,
                WorkflowReview.run_id == run_id,
                WorkflowReview.decision == "approve",
                WorkflowRun.status == "approved",
            )
        )
        if (
            approval is None
            or approval.evidence_fingerprint != evidence_fingerprint
            or approval.draft_hash != draft_hash
        ):
            session.rollback()
            return RUN_CHANGED
        verified_at = dt.datetime.now(dt.UTC)
        data = render(export_id, verified_at)
        row = WorkflowExport(
            id=export_id,
            run_id=run_id,
            patient_id=patient_id,
            approval_review_id=approval.id,
            record_version=expected_version,
            evidence_fingerprint=evidence_fingerprint,
            draft_hash=draft_hash,
            body_hash=body_hash,
            content_hash=content_hash(data),
            format_version=format_version,
            verified_at=verified_at,
        )
        session.add(row)
        session.flush()
        return AuthorizedExport(_export(row), data)


def get_export(
    patient_id: uuid.UUID, export_id: uuid.UUID, *, factory: sessionmaker[Session] | None = None
) -> ExportRecord | None:
    """One authorisation row of THIS patient (reads ``workflow_exports`` only)."""
    with session_scope(factory) as session:
        row = session.scalar(
            select(WorkflowExport).where(
                WorkflowExport.id == export_id, WorkflowExport.patient_id == patient_id
            )
        )
        return _export(row) if row else None


def list_exports(
    patient_id: uuid.UUID, run_id: uuid.UUID, *, factory: sessionmaker[Session] | None = None
) -> tuple[ExportRecord, ...]:
    with session_scope(factory) as session:
        rows = session.scalars(
            select(WorkflowExport)
            .where(WorkflowExport.patient_id == patient_id, WorkflowExport.run_id == run_id)
            .order_by(WorkflowExport.verified_at)
        ).all()
        return tuple(_export(r) for r in rows)


def delete_workflow_history(
    patient_id: uuid.UUID, *, factory: sessionmaker[Session] | None = None
) -> int:
    """Delete every workflow run of the patient (steps, reviews, drafts and export authorisations
    cascade). Refused while a run is active (cancel it first)."""
    active = False
    with session_scope(factory) as session:
        if session.scalar(
            select(
                exists().where(WorkflowRun.patient_id == patient_id, WorkflowRun.status.in_(ACTIVE))
            )
        ):
            active = True
        else:
            result = session.execute(
                delete(WorkflowRun)
                .where(WorkflowRun.patient_id == patient_id)
                .returning(WorkflowRun.id)
            )
            deleted = len(result.all())
    if active:
        raise WorkflowRecordError("A preparation is still active", kind="run_active")
    return deleted
