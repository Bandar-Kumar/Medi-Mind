"""Appointment preparation: the Phase 7 workflow service (docs/PHASE_7_PLAN.md §5, §7).

The service owns every saved write, transaction boundary, retry and status change. Pure logic
lives in ``app.workflows``; SQL lives in ``app.records.workflows``; evidence is read only through
the read-only ``EvidenceGateway``. No workflow code writes medical facts (tier W2 never exists).

Compute-then-lock (D24, D27), shared by prepare, approve and export:
1. ``v1 = read_record_version`` in its own READ COMMITTED transaction;
2. read the evidence through the gateway (per-call READ COMMITTED transactions) and compute;
3. ``v2 = read_record_version`` in a new transaction; ``v1 != v2`` -> discard and retry;
4. evaluate the evidence state at ``v1`` (locked operations never use the display fast path);
5. a short locked transaction re-reads the version under ``FOR UPDATE``/``FOR SHARE``; a version
   other than ``v1`` -> retry; otherwise the workflow row changes commit. No evidence is read
   while the lock is held. Every operation has one budget of 3 attempts, then ``records_busy``.
Every evidence-changing transaction increments the version in the same transaction (0006
triggers), so a writer that committed between any two evidence reads makes ``v2 > v1``.

Exports (D26, D28, D29): an export is an AUTHORISED SNAPSHOT recorded in ``workflow_exports``.
The bytes are returned to the caller (the UI keeps them in the session only) and never stored.
``check_offer`` verifies authorisation and integrity only; evidence currency is ``evidence_state``.
Logs carry identifiers, statuses, codes and counts only.
"""

import datetime as dt
import functools
import logging
import time
import uuid
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any, Final, Protocol

from app.core import events
from app.core.events import log_event
from app.core.logging import operation
from app.extraction.reference import load_reference
from app.records.workflows import (
    OK,
    RUN_CHANGED,
    VERSION_CHANGED,
    AuthorizedExport,
    DraftRecord,
    ExportRecord,
    ReviewRecord,
    RunRecord,
    StepRecord,
    WorkflowRecordError,
    add_step,
    approve_run,
    authorize_export,
    create_run,
    decide_run,
    delete_workflow_history,
    ensure_record_version,
    fail_run,
    fail_stale_running,
    finalize_prepare,
    get_draft,
    get_export,
    get_run,
    list_exports,
    list_reviews,
    list_runs,
    list_steps,
    mark_stale,
    read_record_version,
)
from app.services.workflow_tools import EvidenceGateway
from app.workflows.compose import build_draft, excludable_keys
from app.workflows.contracts import (
    Draft,
    DraftManifest,
    EvidenceStateCheck,
    ExclusionRevision,
    LineRef,
    OfferCheck,
    PreparedExport,
    PrepRequest,
    SectionRef,
)
from app.workflows.evidence import EvidenceSnapshot
from app.workflows.evidence_state import evaluate
from app.workflows.fingerprint import changed_sections, draft_hash, evidence_hashes
from app.workflows.reasons import (
    STATE_TO_REASON,
    ClosedReason,
    EvidenceState,
    RunStatus,
    WorkflowError,
)
from app.workflows.render_md import (
    body_hash,
    content_hash,
    export_bytes,
    render_body,
    render_header,
)
from app.workflows.templates import SECTION_TITLES, render_line
from app.workflows.validate import validate_draft
from app.workflows.versions import EXPORT_FORMAT_VERSION, code_versions

logger = logging.getLogger(__name__)


def _action[**P, R](name: str) -> Callable[[Callable[P, R]], Callable[P, R]]:
    """A public workflow action: a ``prep.<name>`` log context (PHASE_8_PLAN §11.2) and one
    ``workflow.refused`` event with the fixed kind when the action raises ``WorkflowError``.

    Nothing else changes: the error is re-raised unchanged; the event carries the action name,
    the kind and the identifiers of the context, never the message.
    """
    contextualize = operation(f"prep.{name}")

    def decorate(function: Callable[P, R]) -> Callable[P, R]:
        @functools.wraps(function)
        def refused_logged(*args: P.args, **kwargs: P.kwargs) -> R:
            try:
                return function(*args, **kwargs)
            except WorkflowError as exc:
                log_event(
                    logger,
                    events.EXPORT_REFUSED if name == "authorize" else events.WORKFLOW_REFUSED,
                    level=logging.WARNING,
                    action=name,
                    error_code=exc.kind,
                )
                raise

        return contextualize(refused_logged)

    return decorate


MAX_ATTEMPTS: Final = 3
STALE_RUNNING_SECONDS: Final = 300  # D16; revisit after measurement


class Store(Protocol):
    """The records operations the service uses (``RecordsStore`` in production, fakes in tests)."""

    def ensure_record_version(self, patient_id: uuid.UUID) -> None: ...
    def read_record_version(self, patient_id: uuid.UUID) -> int: ...
    def create_run(
        self, patient_id: uuid.UUID, request: Mapping, versions: Mapping
    ) -> RunRecord: ...
    def get_run(self, patient_id: uuid.UUID, run_id: uuid.UUID) -> RunRecord: ...
    def list_runs(self, patient_id: uuid.UUID) -> tuple[RunRecord, ...]: ...
    def add_step(self, patient_id: uuid.UUID, run_id: uuid.UUID, **kw: Any) -> bool: ...
    def list_steps(self, patient_id: uuid.UUID, run_id: uuid.UUID) -> tuple[StepRecord, ...]: ...
    def fail_run(self, patient_id: uuid.UUID, run_id: uuid.UUID, **kw: Any) -> bool: ...
    def fail_stale_running(self, patient_id: uuid.UUID, **kw: Any) -> int: ...
    def finalize_prepare(self, patient_id: uuid.UUID, run_id: uuid.UUID, **kw: Any) -> str: ...
    def get_draft(self, patient_id: uuid.UUID, run_id: uuid.UUID, review_round: int): ...  # noqa: ANN201
    def approve_run(self, patient_id: uuid.UUID, run_id: uuid.UUID, **kw: Any) -> str: ...
    def decide_run(self, patient_id: uuid.UUID, run_id: uuid.UUID, **kw: Any) -> str: ...
    def mark_stale(self, patient_id: uuid.UUID, run_id: uuid.UUID, **kw: Any) -> bool: ...
    def list_reviews(
        self, patient_id: uuid.UUID, run_id: uuid.UUID
    ) -> tuple[ReviewRecord, ...]: ...
    def authorize_export(self, patient_id: uuid.UUID, run_id: uuid.UUID, **kw: Any): ...  # noqa: ANN201
    def get_export(self, patient_id: uuid.UUID, export_id: uuid.UUID) -> ExportRecord | None: ...
    def list_exports(
        self, patient_id: uuid.UUID, run_id: uuid.UUID
    ) -> tuple[ExportRecord, ...]: ...
    def delete_workflow_history(self, patient_id: uuid.UUID) -> int: ...


class RecordsStore:
    """The production store: thin calls to the patient-scoped repository."""

    ensure_record_version = staticmethod(ensure_record_version)
    read_record_version = staticmethod(read_record_version)
    create_run = staticmethod(create_run)
    get_run = staticmethod(get_run)
    list_runs = staticmethod(list_runs)
    add_step = staticmethod(add_step)
    list_steps = staticmethod(list_steps)
    fail_run = staticmethod(fail_run)
    fail_stale_running = staticmethod(fail_stale_running)
    finalize_prepare = staticmethod(finalize_prepare)
    get_draft = staticmethod(get_draft)
    approve_run = staticmethod(approve_run)
    decide_run = staticmethod(decide_run)
    mark_stale = staticmethod(mark_stale)
    list_reviews = staticmethod(list_reviews)
    authorize_export = staticmethod(authorize_export)
    get_export = staticmethod(get_export)
    list_exports = staticmethod(list_exports)
    delete_workflow_history = staticmethod(delete_workflow_history)


def _store(store: Store | None) -> Store:
    return store if store is not None else RecordsStore()


def _gateway(gateway: EvidenceGateway | None) -> EvidenceGateway:
    return gateway if gateway is not None else EvidenceGateway()


def _as_workflow_error(exc: WorkflowRecordError) -> WorkflowError:
    return WorkflowError(str(exc), kind=exc.kind)


# --- consistent computation -----------------------------------------------------------------


@dataclass(frozen=True)
class Computed:
    version: int
    snapshot: EvidenceSnapshot = field(repr=False)
    draft: Draft = field(repr=False)
    hashes: dict[str, Any]
    draft_hash: str
    versions: dict[str, str]


def current_versions() -> dict[str, str]:
    return code_versions(load_reference().version)


def _compute_once(
    patient_id: uuid.UUID,
    request: PrepRequest,
    exclusions: frozenset[str],
    store: Store,
    gateway: EvidenceGateway,
) -> Computed | None:
    """Steps 1-3: None when a writer committed between the two version reads."""
    v1 = store.read_record_version(patient_id)
    snapshot = gateway.snapshot(patient_id)
    v2 = store.read_record_version(patient_id)
    if v1 != v2:
        logger.info("Evidence changed during a read: patient_id=%s retrying", patient_id)
        return None
    versions = code_versions(snapshot.reference_data_version)
    draft = build_draft(snapshot, request, exclusions, versions)
    hashes = evidence_hashes(snapshot, request, exclusions, versions)
    return Computed(v1, snapshot, draft, hashes, draft_hash(draft), versions)


def _manifest(computed: Computed, review_round: int, request: PrepRequest) -> DraftManifest:
    sections = tuple(
        SectionRef(
            key=s.key,
            excluded=s.excluded,
            lines=tuple(
                LineRef(
                    key=line.key,
                    kind=line.kind,
                    template_id=line.template_id,
                    label=line.label,
                    citations=line.citations,
                    document_ids=line.document_ids,
                    identity_confirmed=line.identity_confirmed,
                )
                for line in s.lines
            ),
        )
        for s in computed.draft.sections
    )
    return DraftManifest(
        round=review_round,
        sections=sections,
        exclusions=computed.draft.exclusions,
        excludable=excludable_keys(computed.snapshot, request, computed.versions),
        versions=computed.versions,
        record_version=computed.version,
        draft_hash=computed.draft_hash,
        **computed.hashes,
    )


def _referenced(manifest: Mapping[str, Any]) -> tuple[set[str], set[str]]:
    """Fact and document ids the manifest refers to (cited lines AND exclusions)."""
    facts: set[str] = set()
    documents: set[str] = set()
    for section in manifest.get("sections", ()):
        for line in section.get("lines", ()):
            documents.update(line.get("document_ids", ()))
            for citation in line.get("citations", ()):
                facts.add(citation["fact_id"])
                documents.add(citation["document_id"])
    for key in manifest.get("exclusions", ()):
        if key.startswith("fact:"):
            facts.add(key.removeprefix("fact:"))
    return facts, documents


def _missing(manifest: Mapping[str, Any], snapshot: EvidenceSnapshot) -> int:
    facts, documents = _referenced(manifest)
    known_facts = {f.id for f in snapshot.facts}
    known_documents = {d.id for d in snapshot.documents}
    return len(facts - known_facts) + len(documents - known_documents)


# --- views ------------------------------------------------------------------------------------


@dataclass(frozen=True)
class ShownSource:
    document_name: str = field(repr=False)
    page_number: int
    excerpt: str = field(repr=False)  # exact stored text; rendered by the UI as plain text


@dataclass(frozen=True)
class ShownLine:
    section: str
    key: str
    text: str = field(repr=False)
    label: str
    excludable: bool
    identity_confirmed: bool
    sources: tuple[ShownSource, ...] = ()


@dataclass(frozen=True)
class RunView:
    run: RunRecord
    lines: tuple[ShownLine, ...] = ()
    state: EvidenceStateCheck | None = None
    exclusions: frozenset[str] = frozenset()
    excludable: tuple[tuple[str, str], ...] = ()  # (key, plain label) for the reviewer
    issues: tuple[str, ...] = ()


def shown_lines(draft: Draft, snapshot: EvidenceSnapshot) -> tuple[ShownLine, ...]:
    names = snapshot.names()
    shown = []
    for section in draft.sections:
        for line in section.lines:
            sources = []
            for c in line.citations:
                fact = snapshot.fact(c.fact_id)
                sources.append(
                    ShownSource(
                        names.get(c.document_id, "document"),
                        c.page_number,
                        fact.excerpt if fact else "",
                    )  # fmt: skip
                )
            shown.append(
                ShownLine(
                    section=SECTION_TITLES[section.key.value],
                    key=line.key,
                    text=render_line(line, names),
                    label=line.label.value,
                    excludable=line.excludable,
                    identity_confirmed=line.identity_confirmed,
                    sources=tuple(sources),
                )
            )
    return tuple(shown)


# --- prepare ----------------------------------------------------------------------------------


def _prepare(
    patient_id: uuid.UUID,
    run: RunRecord,
    review_round: int,
    request: PrepRequest,
    exclusions: frozenset[str],
    store: Store,
    gateway: EvidenceGateway,
) -> None:
    seq = 0
    for attempt in range(1, MAX_ATTEMPTS + 1):
        started = time.monotonic()
        computed = _compute_once(patient_id, request, exclusions, store, gateway)
        if computed is None:
            continue
        snapshot = computed.snapshot
        store.add_step(
            patient_id, run.id, review_round=review_round, seq=seq, step="gather",
            attempt=attempt, status="succeeded",
            duration_ms=int((time.monotonic() - started) * 1000),
            counts={"facts": len(snapshot.facts), "documents": len(snapshot.documents),
                    "conflicts": len(snapshot.conflicts)},
        )  # fmt: skip
        seq += 1
        issues = validate_draft(computed.draft, snapshot)
        store.add_step(
            patient_id, run.id, review_round=review_round, seq=seq, step="validate",
            attempt=attempt, status="failed" if issues else "succeeded", duration_ms=0,
            counts={"lines": len(computed.draft.lines())}, issue_codes=issues,
        )  # fmt: skip
        seq += 1
        if issues:
            store.fail_run(patient_id, run.id, reason=ClosedReason.VALIDATION_FAILED.value)
            logger.warning(
                "Draft withheld: patient_id=%s run_id=%s issues=%s",
                patient_id, run.id, ",".join(issues),
            )  # fmt: skip
            return
        manifest = _manifest(computed, review_round, request)
        outcome = store.finalize_prepare(
            patient_id,
            run.id,
            review_round=review_round,
            expected_version=computed.version,
            manifest=manifest.model_dump(mode="json"),
            evidence_fingerprint=manifest.evidence_fingerprint,
            included_fp=manifest.included_fp,
            excluded_fp=manifest.excluded_fp,
            section_hashes=manifest.section_hashes,
            draft_hash=manifest.draft_hash,
            format_version=EXPORT_FORMAT_VERSION,
        )
        if outcome in (OK, RUN_CHANGED):  # RUN_CHANGED: cancelled meanwhile; results discarded
            logger.info(
                "Preparation step done: patient_id=%s run_id=%s round=%d outcome=%s",
                patient_id, run.id, review_round, outcome,
            )  # fmt: skip
            return
    store.fail_run(patient_id, run.id, reason=ClosedReason.RECORDS_BUSY.value)


@_action("start")
def start_preparation(
    patient_id: uuid.UUID,
    request: PrepRequest,
    *,
    store: Store | None = None,
    gateway: EvidenceGateway | None = None,
) -> RunRecord:
    """Create a run and prepare round 0. Returns the run as saved afterwards."""
    s, g = _store(store), _gateway(gateway)
    try:
        s.ensure_record_version(patient_id)
        s.fail_stale_running(patient_id, older_than_seconds=STALE_RUNNING_SECONDS)
        run = s.create_run(patient_id, request.model_dump(mode="json"), current_versions())
        try:
            _prepare(patient_id, run, 0, request, frozenset(), s, g)
        except WorkflowRecordError as exc:
            s.fail_run(patient_id, run.id, reason=ClosedReason.RECORDS_BUSY.value
                       if exc.kind == "records_busy" else ClosedReason.DB_ERROR.value)  # fmt: skip
        return s.get_run(patient_id, run.id)
    except WorkflowRecordError as exc:
        raise _as_workflow_error(exc) from None


SECTION_CHOICES: Final = {
    "medications": "Medication history",
    "allergies": "Allergies",
    "events": "Documented diagnoses and events",
    "labs": "Laboratory results",
    "conflicts": "Unresolved conflicts",
    "questions": "Questions you may wish to discuss",
}


def make_request(
    window_start: dt.date | None, window_end: dt.date | None, sections: Iterable[str]
) -> PrepRequest:
    """A validated request from the UI's controlled inputs (no free text; D9)."""
    try:
        return PrepRequest(
            window_start=window_start, window_end=window_end, sections=frozenset(sections)
        )
    except ValueError:
        raise WorkflowError("Check the dates and sections", kind="invalid_request") from None


def _request(run: RunRecord) -> PrepRequest:
    return PrepRequest.model_validate(run.request)


def _draft(store: Store, patient_id: uuid.UUID, run: RunRecord) -> DraftRecord:
    draft = store.get_draft(patient_id, run.id, run.review_round)
    if draft is None:
        raise WorkflowError("No draft for this round", kind="run_changed")
    return draft


# --- view and evidence state -------------------------------------------------------------------


def _display_check(
    patient_id: uuid.UUID,
    run: RunRecord,
    reference: DraftRecord,
    reference_version: int,
    reference_fp: str,
    store: Store,
    gateway: EvidenceGateway,
) -> tuple[EvidenceStateCheck, Computed | None]:
    manifest = reference.manifest
    request = _request(run)
    exclusions = frozenset(manifest.get("exclusions", ()))
    versions_now = current_versions()
    if dict(manifest.get("versions", {})) != versions_now:
        return evaluate(
            mode="display",
            reference_versions=manifest.get("versions", {}),
            current_versions=versions_now,
            reference_record_version=reference_version,
            reference_fingerprint=reference_fp,
            consistent=False,
            current_record_version=None,
        ), None
    for _ in range(MAX_ATTEMPTS):
        computed = _compute_once(patient_id, request, exclusions, store, gateway)
        if computed is None:
            continue
        state = evaluate(
            mode="display",
            reference_versions=manifest.get("versions", {}),
            current_versions=computed.versions,
            reference_record_version=reference_version,
            reference_fingerprint=reference_fp,
            consistent=True,
            current_record_version=computed.version,
            current_fingerprint=computed.hashes["evidence_fingerprint"],
            missing_sources=_missing(manifest, computed.snapshot),
            changed_sections=changed_sections(
                manifest.get("section_hashes", {}), computed.hashes["section_hashes"]
            ),
        )
        return state, computed
    return evaluate(
        mode="display",
        reference_versions=manifest.get("versions", {}),
        current_versions=versions_now,
        reference_record_version=reference_version,
        reference_fingerprint=reference_fp,
        consistent=False,
        current_record_version=None,
    ), None


def _approval(store: Store, patient_id: uuid.UUID, run: RunRecord) -> ReviewRecord:
    approvals = [r for r in store.list_reviews(patient_id, run.id) if r.decision == "approve"]
    if run.status != RunStatus.APPROVED or not approvals:
        raise WorkflowError("This preparation is not approved", kind="not_approved")
    return approvals[-1]


def view_run(
    patient_id: uuid.UUID,
    run_id: uuid.UUID,
    *,
    store: Store | None = None,
    gateway: EvidenceGateway | None = None,
) -> RunView:
    """The run, its draft lines (re-rendered from current evidence and shown only when the draft
    hash still matches) and its evidence state "as of" now. A pending draft whose evidence
    changed becomes ``stale`` here."""
    s, g = _store(store), _gateway(gateway)
    try:
        s.ensure_record_version(patient_id)
        s.fail_stale_running(patient_id, older_than_seconds=STALE_RUNNING_SECONDS)
        run = s.get_run(patient_id, run_id)
        if run.status not in (RunStatus.AWAITING_REVIEW, RunStatus.APPROVED):
            return RunView(run=run)
        draft = _draft(s, patient_id, run)
        if run.status == RunStatus.APPROVED:
            approval = _approval(s, patient_id, run)
            ref_version = approval.record_version or 0
            ref_fp = approval.evidence_fingerprint or ""
        else:
            ref_version, ref_fp = draft.record_version, draft.evidence_fingerprint
        state, computed = _display_check(patient_id, run, draft, ref_version, ref_fp, s, g)
        if state.state != EvidenceState.CURRENT:
            if run.status == RunStatus.AWAITING_REVIEW and state.state in STATE_TO_REASON:
                s.mark_stale(
                    patient_id, run.id, review_round=run.review_round,
                    reason=STATE_TO_REASON[state.state].value,
                    changed_sections=state.changed_sections,
                )  # fmt: skip
                run = s.get_run(patient_id, run_id)
            return RunView(run=run, state=state)
        assert computed is not None
        if computed.draft_hash != draft.draft_hash:  # same evidence must give the same draft
            return RunView(run=run, state=state, issues=("draft_mismatch",))
        excludable_set = frozenset(draft.manifest.get("excludable", ()))
        labels = {line.key: f"{line.section}: {line.text}" for line in shown_lines(
            build_draft(computed.snapshot, _request(run), frozenset(), computed.versions),
            computed.snapshot)}  # fmt: skip
        return RunView(
            run=run,
            lines=shown_lines(computed.draft, computed.snapshot),
            state=state,
            exclusions=frozenset(draft.manifest.get("exclusions", ())),
            excludable=tuple(sorted((k, labels.get(k, k)) for k in excludable_set)),
        )
    except WorkflowRecordError as exc:
        raise _as_workflow_error(exc) from None


def evidence_state(
    patient_id: uuid.UUID,
    run_id: uuid.UUID,
    *,
    store: Store | None = None,
    gateway: EvidenceGateway | None = None,
) -> EvidenceStateCheck:
    """§7.6 against the approval, "as of" now (display mode). Separate from ``check_offer``."""
    s, g = _store(store), _gateway(gateway)
    try:
        s.ensure_record_version(patient_id)
        run = s.get_run(patient_id, run_id)
        approval = _approval(s, patient_id, run)
        draft = _draft(s, patient_id, run)
        state, _ = _display_check(
            patient_id, run, draft, approval.record_version or 0,
            approval.evidence_fingerprint or "", s, g,
        )  # fmt: skip
        return state
    except WorkflowRecordError as exc:
        raise _as_workflow_error(exc) from None


# --- review decisions --------------------------------------------------------------------------


def _require(run: RunRecord, status: RunStatus, review_round: int, draft_hash_: str | None) -> None:
    if run.status in (RunStatus.REJECTED, RunStatus.FAILED, RunStatus.CANCELLED, RunStatus.STALE):
        raise WorkflowError("This preparation is closed", kind="run_closed")
    if run.status != status or run.review_round != review_round:
        raise WorkflowError("The preparation changed; reload it", kind="run_changed")
    if draft_hash_ is not None and run.draft_hash != draft_hash_:
        raise WorkflowError("The preparation changed; reload it", kind="run_changed")


@_action("approve")
def approve(
    patient_id: uuid.UUID,
    run_id: uuid.UUID,
    review_round: int,
    displayed_draft_hash: str,
    *,
    store: Store | None = None,
    gateway: EvidenceGateway | None = None,
) -> RunRecord:
    """Approve the round the reviewer saw. Compute-then-lock; never against changed evidence."""
    s, g = _store(store), _gateway(gateway)
    try:
        s.ensure_record_version(patient_id)
        run = s.get_run(patient_id, run_id)
        _require(run, RunStatus.AWAITING_REVIEW, review_round, displayed_draft_hash)
        draft = _draft(s, patient_id, run)
        manifest = draft.manifest
        request = _request(run)
        exclusions = frozenset(manifest.get("exclusions", ()))
        for _ in range(MAX_ATTEMPTS):
            if dict(manifest.get("versions", {})) != current_versions():
                state_reason = ClosedReason.VERSION_CHANGED
                computed = None
            else:
                computed = _compute_once(patient_id, request, exclusions, s, g)
                if computed is None:
                    continue
                state = evaluate(
                    mode="locked",
                    reference_versions=manifest.get("versions", {}),
                    current_versions=computed.versions,
                    reference_record_version=draft.record_version,
                    reference_fingerprint=draft.evidence_fingerprint,
                    consistent=True,
                    current_record_version=computed.version,
                    current_fingerprint=computed.hashes["evidence_fingerprint"],
                    missing_sources=_missing(manifest, computed.snapshot),
                    changed_sections=changed_sections(
                        manifest.get("section_hashes", {}), computed.hashes["section_hashes"]
                    ),
                )
                state_reason = STATE_TO_REASON.get(state.state)
                if (
                    state.state == EvidenceState.CURRENT
                    and computed.draft_hash != displayed_draft_hash
                ):
                    state_reason = ClosedReason.EVIDENCE_CHANGED
            if state_reason is not None:
                s.mark_stale(
                    patient_id, run.id, review_round=review_round, reason=state_reason.value,
                    changed_sections=state.changed_sections if computed else (),
                )  # fmt: skip
                return s.get_run(patient_id, run.id)
            assert computed is not None
            outcome = s.approve_run(
                patient_id,
                run.id,
                review_round=review_round,
                draft_hash=displayed_draft_hash,
                evidence_fingerprint=draft.evidence_fingerprint,
                expected_version=computed.version,
            )
            if outcome == OK:
                logger.info("Preparation approved: patient_id=%s run_id=%s", patient_id, run.id)
                return s.get_run(patient_id, run.id)
            if outcome == RUN_CHANGED:
                raise WorkflowError("The preparation changed; reload it", kind="run_changed")
            assert outcome == VERSION_CHANGED
        raise WorkflowError("Records are being updated; try again", kind="records_busy")
    except WorkflowRecordError as exc:
        raise _as_workflow_error(exc) from None


@_action("reject")
def reject(
    patient_id: uuid.UUID,
    run_id: uuid.UUID,
    review_round: int,
    displayed_draft_hash: str,
    *,
    store: Store | None = None,
) -> RunRecord:
    s = _store(store)
    try:
        run = s.get_run(patient_id, run_id)
        _require(run, RunStatus.AWAITING_REVIEW, review_round, displayed_draft_hash)
        outcome = s.decide_run(
            patient_id, run.id, decision="reject", review_round=review_round,
            expected_status=RunStatus.AWAITING_REVIEW.value, draft_hash=displayed_draft_hash,
        )  # fmt: skip
        if outcome != OK:
            raise WorkflowError("The preparation changed; reload it", kind="run_changed")
        return s.get_run(patient_id, run.id)
    except WorkflowRecordError as exc:
        raise _as_workflow_error(exc) from None


@_action("cancel")
def cancel(
    patient_id: uuid.UUID,
    run_id: uuid.UUID,
    review_round: int,
    *,
    expected_status: str | None = None,
    store: Store | None = None,
) -> RunRecord:
    """Cancel from ``running`` or ``awaiting_review`` only. A cancelled run is never resumed.

    ``expected_status`` (the status the reviewer saw) binds the cancellation to that status: the
    compare-and-set requires it, so a run that has moved on (e.g. ``running`` -> ``awaiting_review``
    after the page was shown) is refused with ``run_changed`` and nothing is written. Omitted: the
    status read here is required, as before."""
    cancellable = (RunStatus.RUNNING, RunStatus.AWAITING_REVIEW)
    if expected_status is not None and expected_status not in cancellable:
        raise ValueError("expected_status must be 'running' or 'awaiting_review'")
    s = _store(store)
    try:
        run = s.get_run(patient_id, run_id)
        if run.status not in cancellable:
            raise WorkflowError("This preparation can no longer be cancelled", kind="run_closed")
        if run.review_round != review_round:
            raise WorkflowError("The preparation changed; reload it", kind="run_changed")
        if expected_status is not None and run.status != expected_status:
            raise WorkflowError("The preparation changed; reload it", kind="run_changed")
        outcome = s.decide_run(
            patient_id, run.id, decision="cancel", review_round=review_round,
            expected_status=expected_status or run.status,
        )  # fmt: skip
        if outcome != OK:
            raise WorkflowError("The preparation changed; reload it", kind="run_changed")
        return s.get_run(patient_id, run.id)
    except WorkflowRecordError as exc:
        raise _as_workflow_error(exc) from None


@_action("revise_exclusions")
def revise_exclusions(
    patient_id: uuid.UUID,
    run_id: uuid.UUID,
    review_round: int,
    displayed_draft_hash: str,
    *,
    exclude: Iterable[str] = (),
    restore: Iterable[str] = (),
    store: Store | None = None,
    gateway: EvidenceGateway | None = None,
) -> RunRecord:
    """Exclude and/or restore items: a new round, a rebuilt and re-validated draft, new hashes and
    a new explicit approval. The previous round can never be approved afterwards."""
    s, g = _store(store), _gateway(gateway)
    try:
        run = s.get_run(patient_id, run_id)
        _require(run, RunStatus.AWAITING_REVIEW, review_round, displayed_draft_hash)
        manifest = _draft(s, patient_id, run).manifest
        previous = frozenset(manifest.get("exclusions", ()))
        excludable = frozenset(manifest.get("excludable", ()))
        added, removed = frozenset(exclude) - previous, frozenset(restore)
        if not added <= excludable or not removed <= previous:
            raise WorkflowError("Those items cannot be changed", kind="invalid_exclusions")
        try:
            revision = ExclusionRevision(
                from_round=review_round,
                previous=previous,
                resulting_set=(previous | added) - removed,
                added=added,
                removed=removed,
                counts={"excluded": len((previous | added) - removed)},
            )
        except ValueError:
            raise WorkflowError("No change to the exclusions", kind="invalid_exclusions") from None
        outcome = s.decide_run(
            patient_id, run.id, decision="revise_exclusions", review_round=review_round,
            expected_status=RunStatus.AWAITING_REVIEW.value, draft_hash=displayed_draft_hash,
            exclusion_revision=revision.model_dump(mode="json"),
        )  # fmt: skip
        if outcome != OK:
            raise WorkflowError("The preparation changed; reload it", kind="run_changed")
        run = s.get_run(patient_id, run.id)
        try:
            _prepare(patient_id, run, run.review_round, _request(run), revision.resulting_set, s, g)
        except WorkflowRecordError as exc:
            s.fail_run(patient_id, run.id, reason=ClosedReason.RECORDS_BUSY.value
                       if exc.kind == "records_busy" else ClosedReason.DB_ERROR.value)  # fmt: skip
        return s.get_run(patient_id, run.id)
    except WorkflowRecordError as exc:
        raise _as_workflow_error(exc) from None


# --- exports -----------------------------------------------------------------------------------


class ExportRefused(WorkflowError):
    def __init__(self, state: EvidenceStateCheck) -> None:
        super().__init__("A new export cannot be made from this approval", kind="export_refused")
        self.state = state


@_action("authorize")
def authorize(
    patient_id: uuid.UUID,
    run_id: uuid.UUID,
    *,
    prepared_seq: int,
    store: Store | None = None,
    gateway: EvidenceGateway | None = None,
) -> PreparedExport:
    """Authorise a NEW export snapshot (new id, new ``verified_at``) of an approved run. Allowed
    only when the evidence still equals the approved evidence (``F`` and ``draft_hash``)."""
    s, g = _store(store), _gateway(gateway)
    try:
        s.ensure_record_version(patient_id)
        run = s.get_run(patient_id, run_id)
        approval = _approval(s, patient_id, run)
        draft = _draft(s, patient_id, run)
        manifest = draft.manifest
        request = _request(run)
        exclusions = frozenset(manifest.get("exclusions", ()))
        for _ in range(MAX_ATTEMPTS):
            computed = _compute_once(patient_id, request, exclusions, s, g)
            if computed is None:
                continue
            state = evaluate(
                mode="locked",
                reference_versions=manifest.get("versions", {}),
                current_versions=computed.versions,
                reference_record_version=approval.record_version or 0,
                reference_fingerprint=approval.evidence_fingerprint or "",
                consistent=True,
                current_record_version=computed.version,
                current_fingerprint=computed.hashes["evidence_fingerprint"],
                missing_sources=_missing(manifest, computed.snapshot),
            )
            if state.state != EvidenceState.CURRENT or computed.draft_hash != approval.draft_hash:
                raise ExportRefused(state)
            body = render_body(computed.draft, computed.snapshot)
            export_id = uuid.uuid4()
            result = s.authorize_export(
                patient_id,
                run.id,
                export_id=export_id,
                expected_version=computed.version,
                evidence_fingerprint=approval.evidence_fingerprint,
                draft_hash=approval.draft_hash,
                body_hash=body_hash(body),
                format_version=EXPORT_FORMAT_VERSION,
                render=lambda eid, at, body=body: export_bytes(
                    render_header(eid, at, EXPORT_FORMAT_VERSION), body
                ),
                content_hash=content_hash,
            )
            if isinstance(result, AuthorizedExport):
                logger.info(
                    "Export authorised: patient_id=%s run_id=%s export_id=%s",
                    patient_id, run.id, export_id,
                )  # fmt: skip
                return PreparedExport(
                    export_id=result.record.id,
                    patient_id=patient_id,
                    run_id=run.id,
                    content_hash=result.record.content_hash,
                    prepared_seq=prepared_seq,
                    verified_at=result.record.verified_at,
                    data=result.data,
                )
            if result == RUN_CHANGED:
                raise WorkflowError("The preparation changed; reload it", kind="run_changed")
        raise WorkflowError("Records are being updated; try again", kind="records_busy")
    except WorkflowRecordError as exc:
        raise _as_workflow_error(exc) from None


@_action("check_offer")
def check_offer(
    patient_id: uuid.UUID,
    run_id: uuid.UUID,
    export_id: uuid.UUID,
    data: bytes,
    *,
    store: Store | None = None,
) -> OfferCheck:
    """Authorisation and integrity ONLY: the row exists, belongs to this patient and run, and the
    bytes hash to its ``content_hash``. Reads ``workflow_exports`` only; says nothing about
    whether the records are still current (that is ``evidence_state``)."""
    s = _store(store)
    record = s.get_export(patient_id, export_id)
    if record is None:
        return OfferCheck(ok=False, reason="no_authorization")
    if record.patient_id != patient_id or record.run_id != run_id:
        return OfferCheck(ok=False, reason="wrong_patient_or_run")
    if content_hash(data) != record.content_hash:
        return OfferCheck(ok=False, reason="hash_mismatch")
    return OfferCheck(ok=True, reason="ok")


# --- history --------------------------------------------------------------------------------


@dataclass(frozen=True)
class RunHistory:
    run: RunRecord
    reviews: tuple[ReviewRecord, ...]
    exports: tuple[ExportRecord, ...]
    steps: tuple[StepRecord, ...]


def runs(patient_id: uuid.UUID, *, store: Store | None = None) -> tuple[RunRecord, ...]:
    s = _store(store)
    try:
        s.fail_stale_running(patient_id, older_than_seconds=STALE_RUNNING_SECONDS)
        return s.list_runs(patient_id)
    except WorkflowRecordError as exc:
        raise _as_workflow_error(exc) from None


def history(patient_id: uuid.UUID, run_id: uuid.UUID, *, store: Store | None = None) -> RunHistory:
    s = _store(store)
    try:
        run = s.get_run(patient_id, run_id)
        return RunHistory(
            run=run,
            reviews=s.list_reviews(patient_id, run_id),
            exports=s.list_exports(patient_id, run_id),
            steps=s.list_steps(patient_id, run_id),
        )
    except WorkflowRecordError as exc:
        raise _as_workflow_error(exc) from None


@_action("delete_history")
def delete_history(patient_id: uuid.UUID, *, store: Store | None = None) -> int:
    s = _store(store)
    try:
        return s.delete_workflow_history(patient_id)
    except WorkflowRecordError as exc:
        raise _as_workflow_error(exc) from None


def now() -> dt.datetime:
    return dt.datetime.now(dt.UTC)
