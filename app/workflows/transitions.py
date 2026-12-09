"""The run state machine (hand-written; LangGraph declined, D2/D3). Pure.

Every allowed transition is listed; anything else is ``invalid_transition``. The records layer
applies each one as an atomic compare-and-set on (status, review_round[, draft_hash]).
"""

from enum import StrEnum
from typing import Final

from app.workflows.reasons import RunStatus, WorkflowError


class Action(StrEnum):
    PREPARED = "prepared"  # prepare finalisation committed
    FAIL = "fail"  # validation, tool, database, records_busy or interrupted
    CANCEL = "cancel"
    APPROVE = "approve"
    REJECT = "reject"
    REVISE_EXCLUSIONS = "revise_exclusions"
    MARK_STALE = "mark_stale"
    EXPORT = "export"  # adds an authorisation row; the status stays approved


TRANSITIONS: Final[dict[tuple[RunStatus, Action], RunStatus]] = {
    (RunStatus.RUNNING, Action.PREPARED): RunStatus.AWAITING_REVIEW,
    (RunStatus.RUNNING, Action.FAIL): RunStatus.FAILED,
    (RunStatus.RUNNING, Action.CANCEL): RunStatus.CANCELLED,
    (RunStatus.AWAITING_REVIEW, Action.APPROVE): RunStatus.APPROVED,
    (RunStatus.AWAITING_REVIEW, Action.REJECT): RunStatus.REJECTED,
    (RunStatus.AWAITING_REVIEW, Action.REVISE_EXCLUSIONS): RunStatus.RUNNING,
    (RunStatus.AWAITING_REVIEW, Action.CANCEL): RunStatus.CANCELLED,
    (RunStatus.AWAITING_REVIEW, Action.MARK_STALE): RunStatus.STALE,
    (RunStatus.APPROVED, Action.EXPORT): RunStatus.APPROVED,
}


def next_status(current: RunStatus | str, action: Action | str) -> RunStatus:
    key = (RunStatus(current), Action(action))
    if key not in TRANSITIONS:
        kind = "run_closed" if RunStatus(current) in _CLOSED else "invalid_transition"
        raise WorkflowError(f"Action {key[1].value} not allowed from {key[0].value}", kind=kind)
    return TRANSITIONS[key]


_CLOSED: Final = frozenset(
    {RunStatus.REJECTED, RunStatus.FAILED, RunStatus.CANCELLED, RunStatus.STALE}
)
