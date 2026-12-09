"""Fixed codes of the Phase 7 workflow. Codes are logged and stored; text never is."""

from enum import StrEnum

from app.core.errors import MediMindError


class RunStatus(StrEnum):
    RUNNING = "running"
    AWAITING_REVIEW = "awaiting_review"
    APPROVED = "approved"
    REJECTED = "rejected"
    FAILED = "failed"
    CANCELLED = "cancelled"
    STALE = "stale"


ACTIVE_STATUSES = frozenset({RunStatus.RUNNING, RunStatus.AWAITING_REVIEW})
FINAL_STATUSES = frozenset(
    {RunStatus.APPROVED, RunStatus.REJECTED, RunStatus.FAILED, RunStatus.CANCELLED, RunStatus.STALE}
)
CLOSED_WITH_REASON = frozenset(
    {RunStatus.REJECTED, RunStatus.FAILED, RunStatus.CANCELLED, RunStatus.STALE}
)


class ClosedReason(StrEnum):
    REJECTED = "rejected"
    CANCELLED = "cancelled"
    VALIDATION_FAILED = "validation_failed"
    TOOL_DENIED = "tool_denied"
    DB_ERROR = "db_error"
    RECORDS_BUSY = "records_busy"
    INTERRUPTED = "interrupted"
    EVIDENCE_CHANGED = "evidence_changed"
    VERSION_CHANGED = "version_changed"
    SOURCE_DELETED = "source_deleted"


class Decision(StrEnum):
    APPROVE = "approve"
    REJECT = "reject"
    REVISE_EXCLUSIONS = "revise_exclusions"
    CANCEL = "cancel"


class StepStatus(StrEnum):
    SUCCEEDED = "succeeded"
    FAILED = "failed"


class EvidenceState(StrEnum):
    CURRENT = "current"
    CHANGED = "changed"
    SOURCE_DELETED = "source_deleted"
    VERSION_CHANGED = "version_changed"
    UNDETERMINED = "undetermined"


STATE_TO_REASON = {
    EvidenceState.CHANGED: ClosedReason.EVIDENCE_CHANGED,
    EvidenceState.SOURCE_DELETED: ClosedReason.SOURCE_DELETED,
    EvidenceState.VERSION_CHANGED: ClosedReason.VERSION_CHANGED,
}


class WorkflowError(MediMindError):
    """An expected workflow refusal. ``kind`` is a stable code; the message holds no record text.

    Kinds: ``patient_not_found``, ``run_not_found``, ``run_active`` (another run is active),
    ``run_changed`` (a concurrent decision won the compare-and-set), ``run_closed``,
    ``records_busy``, ``invalid_request``, ``invalid_exclusions``, ``invalid_transition``,
    ``not_approved``, ``export_refused``, ``evidence_owner_immutable``.
    """

    def __init__(self, message: str, *, kind: str) -> None:
        super().__init__(message)
        self.kind = kind
