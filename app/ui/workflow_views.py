"""Visit preparation page (Phase 7; docs/PHASE_7_PLAN.md §13). Presentation only.

Every rule lives in ``app.services.appointment_prep``. Starting a preparation and every review
decision go through the LangGraph graph in ``app.services.prep_graph``, which pauses for the
reviewer and calls the service; viewing, exports and history call the service directly. This
module keeps the authorised export
bytes of the CURRENT browser session in ``st.session_state["prepared_exports"]`` (D28):
- at most 3 entries; a successful new authorisation evicts the oldest (``prepared_seq``), a refused
  or failed one evicts nothing;
- entries of any other patient are DELETED on every render (patient switch included), not hidden;
- bytes are offered only when ``check_offer`` passes (authorisation row of this patient and run,
  matching content hash); ``check_offer`` says nothing about whether records are still current, so
  the evidence state is shown separately;
- nothing is written to disk, the database or logs; MediMind never records or claims a download.
Session behaviour on refresh, new tab, reconnect or restart is an assumption pending verification
against the pinned Streamlit version (docs/PHASE_7_PLAN.md §7.5C): the wording says "may be lost".
Untrusted text (lines, excerpts, file names) is shown with ``st.text`` only.
"""

import datetime as dt
import logging
import uuid
from dataclasses import dataclass
from typing import Any, Final

import streamlit as st

from app.records.db import is_database_error
from app.services import appointment_prep, prep_graph
from app.ui.safe_text import clean

logger = logging.getLogger(__name__)

STORE_KEY: Final = "prepared_exports"
SEQ_KEY: Final = "prepared_export_seq"
RUN_KEY: Final = "workflow_run_id"
NOTICE_KEY: Final = "workflow_notice"  # one message kind from a decision, shown once
MAX_PREPARED: Final = 3
# Notices about the run's state (shown as information); every other kind is shown as an error.
INFO_KINDS: Final = frozenset({"stale_draft", "run_closed", "already_decided"})

EXPORT_NOTE: Final = (
    "Download it now. The file is kept only in this browser session and may be lost if you "
    "refresh the page, open a new tab or the app restarts. Up to 3 prepared exports are kept per "
    "session. MediMind does not record whether the file was downloaded."
)
NOT_AVAILABLE: Final = "file not available in this session"
SAFETY_NOTE: Final = (
    "Information management only: this summary lists what your documents say. It does not "
    "diagnose, recommend treatment or say which medicines are being taken now."
)
MESSAGES: Final = {
    "run_active": "Another preparation is still open. Finish or cancel it first.",
    "run_changed": "This preparation changed in the meantime. It has been reloaded.",
    "run_closed": "This preparation is already closed. Its current state is shown below.",
    "already_decided": "This action had already been completed. Its current state is shown below.",
    "stale_draft": (
        "This draft changed before your decision was applied, so nothing was decided. Review the "
        "latest draft below and decide again."
    ),
    "action_failed": "This action could not be completed. Try again.",
    "records_busy": "Your records are being updated. Try again.",
    "invalid_request": "Check the dates and sections.",
    "invalid_exclusions": "Those items cannot be changed.",
    "not_approved": "This preparation is not approved.",
    "export_refused": (
        "Records have changed since this summary was approved, so a new export can't be made "
        "from this approval. Start a new preparation for an up-to-date summary."
    ),
    "patient_not_found": "This patient is not available.",
    "run_not_found": "This preparation is not available.",
    "invalid_decision": "This decision could not be read. Reload the page and try again.",
    "tracing_enabled": "Workflow tracing is switched on. Switch it off to use this page.",
}
STATUS_TEXT: Final = {
    "running": "Being prepared",
    "awaiting_review": "Awaiting your review",
    "approved": "Approved",
    "rejected": "Rejected",
    "failed": "Could not be prepared",
    "cancelled": "Cancelled",
    "stale": "Records changed; start again",
}
REASON_TEXT: Final = {
    "evidence_changed": "your records changed after this draft was prepared",
    "source_deleted": "a source document was deleted",
    "version_changed": "MediMind was updated after this draft was prepared",
    "records_busy": "your records were being updated",
    "interrupted": "the preparation was interrupted",
    "validation_failed": "a citation could not be checked, so the draft was withheld",
    "db_error": "the database was unavailable",
    "rejected": "you rejected it",
    "cancelled": "you cancelled it",
}
STATE_TEXT: Final = {
    "current": "unchanged since approval",
    "changed": "records have changed since approval",
    "source_deleted": "a source document was deleted since approval",
    "version_changed": "this summary was made with an earlier MediMind version",
    "undetermined": "your records are being updated; check again",
}


# --- session export store (D28) ------------------------------------------------------------------


def _store() -> dict[str, Any]:
    store = st.session_state.get(STORE_KEY)
    if not isinstance(store, dict):
        store = {}
        st.session_state[STORE_KEY] = store
    return store


def purge_prepared_exports(patient_id: uuid.UUID | None) -> None:
    """Delete (``del``) every prepared export not belonging to the selected patient."""
    store = st.session_state.get(STORE_KEY)
    if not isinstance(store, dict):
        return
    for key in [k for k, v in store.items() if getattr(v, "patient_id", None) != patient_id]:
        del store[key]


def add_prepared(prepared: Any) -> None:
    """Add bytes after a SUCCESSFUL authorisation; evict the oldest beyond 3."""
    store = _store()
    while len(store) >= MAX_PREPARED:
        oldest = min(store, key=lambda k: store[k].prepared_seq)
        del store[oldest]
    store[str(prepared.export_id)] = prepared


def _next_seq() -> int:
    seq = int(st.session_state.get(SEQ_KEY, 0))
    st.session_state[SEQ_KEY] = seq + 1
    return seq


def _offerable(patient_id: uuid.UUID, run_id: uuid.UUID, export_id: uuid.UUID) -> Any | None:
    """The session entry when ``check_offer`` passes; otherwise the entry is deleted.

    A database error while checking is transient: the file is not offered on this run, the entry
    is KEPT (it may still be valid), and only the export id and the error class are logged. Any
    other exception propagates unchanged.
    """
    store = _store()
    entry = store.get(str(export_id))
    if entry is None:
        return None
    try:
        check = appointment_prep.check_offer(patient_id, run_id, export_id, entry.data)
    except Exception as exc:
        if not is_database_error(exc):
            raise
        # Class name only: never the message, arguments, SQL, parameters or a traceback.
        logger.warning(
            "Prepared export check failed: export_id=%s error_class=%s",
            export_id,
            type(exc).__name__,
        )
        return None
    if not check.ok or entry.patient_id != patient_id or entry.run_id != run_id:
        logger.warning("Prepared export discarded: export_id=%s reason=%s", export_id, check.reason)
        del store[str(export_id)]
        return None
    return entry


# --- page --------------------------------------------------------------------------------------


def _attempt(action: Any) -> Any:
    try:
        return action()
    except appointment_prep.WorkflowError as exc:
        st.error(MESSAGES.get(exc.kind, "This action could not be completed."))
        return None
    except Exception as exc:  # noqa: BLE001 - fixed message, never the exception text
        logger.warning("Workflow UI action failed: error_class=%s", type(exc).__name__)
        st.error(MESSAGES["action_failed"])
        return None


# --- review decisions: bound to the displayed draft ----------------------------------------------
#
# Every interaction re-runs this page from the top, so ``view_run`` reloads the run BEFORE any
# ``if st.button(...)`` handler runs: a handler would decide with the values of the reloaded run,
# which may be a newer round the reviewer never saw. Decisions therefore run in ``on_click``
# callbacks whose arguments are fixed when the button is rendered (``Displayed``), and Streamlit
# runs the callback of the button actually clicked before the page re-runs. Keys include the run,
# status, round and draft hash, so a newer draft's buttons are different widgets and can never
# inherit an older click. The graph and the service then refuse a snapshot that is no longer
# current; nothing is decided and the reviewer sees the latest draft with a notice.


@dataclass(frozen=True)
class Displayed:
    """What a decision button was rendered for: identifiers and exclusion keys only."""

    patient_id: uuid.UUID
    run_id: uuid.UUID
    status: str
    review_round: int
    draft_hash: str | None
    exclusions: frozenset[str] = frozenset()

    @property
    def exclusions_key(self) -> str:
        """The widget key of this round's exclusion picker."""
        return f"exclusions_{self.run_id}_{self.review_round}"


def _displayed(patient: Any, view: Any) -> Displayed:
    run = view.run
    return Displayed(
        patient_id=patient.id, run_id=run.id, status=run.status, review_round=run.review_round,
        draft_hash=run.draft_hash, exclusions=frozenset(view.exclusions),
    )  # fmt: skip


def _decision_key(action: str, shown: Displayed) -> str:
    return f"{action}:{shown.run_id}:{shown.status}:{shown.review_round}:{shown.draft_hash or '-'}"


def _decision_button(container: Any, label: str, action: str, shown: Displayed) -> None:
    container.button(
        label, key=_decision_key(action, shown), on_click=_on_decision, args=(shown, action)
    )


def _on_decision(shown: Displayed, action: str) -> None:
    """Button callback (runs before the page re-runs): decide with the DISPLAYED values only and
    leave one message kind for the page. Never shows the exception text."""
    try:
        outcome = _apply(shown, action)
    except appointment_prep.WorkflowError as exc:
        st.session_state[NOTICE_KEY] = "stale_draft" if exc.kind == "run_changed" else exc.kind
        return
    except Exception as exc:  # noqa: BLE001 - fixed message, never the exception text
        logger.warning("Workflow UI action failed: error_class=%s", type(exc).__name__)
        st.session_state[NOTICE_KEY] = "action_failed"
        return
    if getattr(outcome, "recovered", False):
        st.session_state[NOTICE_KEY] = "already_decided"


def _apply(shown: Displayed, action: str) -> Any:
    if action == "cancel" and shown.status == "running":
        return _cancel_running(shown)
    exclusions: dict[str, frozenset[str]] = {}
    if action == "revise_exclusions":  # the displayed round's own picker; unchanged if absent
        chosen = frozenset(st.session_state.get(shown.exclusions_key, shown.exclusions))
        exclusions = {"exclude": chosen - shown.exclusions, "restore": shown.exclusions - chosen}
    return prep_graph.decide(
        shown.patient_id, shown.run_id, action=action, review_round=shown.review_round,
        draft_hash=shown.draft_hash, **exclusions,
    )  # fmt: skip


def _cancel_running(shown: Displayed) -> Any:
    """Cancel a run displayed as ``running`` only while it is still running in that round.

    The service's compare-and-set requires the DISPLAYED status, so an old click can never cancel
    a review prepared after the page was shown (``run_changed``, nothing written); a run closed
    meanwhile is refused as ``run_closed``."""
    return appointment_prep.cancel(
        shown.patient_id, shown.run_id, shown.review_round, expected_status=shown.status
    )


def _show_notice() -> None:
    kind = st.session_state.pop(NOTICE_KEY, None)
    if kind is None:
        return
    message = MESSAGES.get(kind, MESSAGES["action_failed"])
    if kind in INFO_KINDS:
        st.info(message)
    else:
        st.error(message)


def _when(value: dt.datetime | None) -> str:
    return value.astimezone(dt.UTC).strftime("%Y-%m-%d %H:%M UTC") if value else "-"


def visit_preparation_page(patient: Any) -> None:
    st.header("Visit preparation")
    st.caption(SAFETY_NOTE)
    _show_notice()
    runs = _attempt(lambda: appointment_prep.runs(patient.id))
    if runs is None:
        return
    _start_form(patient)
    if not runs:
        st.info("No preparations yet.")
        return
    labels = {
        str(r.id): f"{_when(r.created_at)} · {STATUS_TEXT.get(r.status, r.status)}" for r in runs
    }
    if st.session_state.get(RUN_KEY) not in labels:
        st.session_state[RUN_KEY] = next(iter(labels))
    st.selectbox("Preparation", list(labels), format_func=labels.get, key=RUN_KEY)
    run_id = uuid.UUID(st.session_state[RUN_KEY])
    view = _attempt(lambda: appointment_prep.view_run(patient.id, run_id))
    if view is None:
        return
    _show_run(patient, view)
    _show_history(patient, run_id)
    _delete_history(patient)


def _start_form(patient: Any) -> None:
    with st.form("start_preparation"):
        st.text("Prepare a summary for an appointment")
        use_window = st.checkbox("Limit to a date range")
        start = st.date_input("From", value=None)
        end = st.date_input("To", value=None)
        choices = appointment_prep.SECTION_CHOICES
        sections = st.multiselect(
            "Sections", list(choices), default=list(choices), format_func=choices.get
        )
        if st.form_submit_button("Prepare"):
            request = _attempt(
                lambda: appointment_prep.make_request(
                    start if use_window else None, end if use_window else None, sections
                )
            )
            if request is None:
                return
            outcome = _attempt(lambda: prep_graph.start(patient.id, request))
            if outcome is not None:
                st.session_state[RUN_KEY] = str(outcome.run_id)
                st.rerun()


def _show_run(patient: Any, view: Any) -> None:
    run = view.run
    st.subheader(STATUS_TEXT.get(run.status, run.status))
    if run.closed_reason:
        st.text(f"Closed because {REASON_TEXT.get(run.closed_reason, run.closed_reason)}.")
    if view.state is not None:
        st.text(f"Records as of {_when(view.state.checked_at)}: {STATE_TEXT[view.state.state]}.")
        if view.state.changed_sections:
            st.text("Changed sections: " + ", ".join(view.state.changed_sections))
    if view.issues:
        st.warning("The draft could not be reproduced exactly, so it is not shown.")
    current = None
    for line in view.lines:
        if line.section != current:
            current = line.section
            st.markdown(f"**{current}**")  # fixed section title (trusted)
        suffix = "" if line.label == "documented" else f" ({line.label})"
        st.text(f"• {line.text}{suffix}")
        if line.sources:
            with st.expander("Sources"):
                for source in line.sources:
                    st.text(f"{clean(source.document_name)}, page {source.page_number}")
                    st.text(source.excerpt)
    if run.status == "awaiting_review" and view.lines:
        _review_controls(patient, view)
    if run.status in ("running", "awaiting_review"):
        # Awaiting review: the graph resumes the paused review (round and hash checked). Running:
        # the service requires the displayed status and round (``_cancel_running``).
        _decision_button(st, "Cancel this preparation", "cancel", _displayed(patient, view))
    if run.status == "approved":
        _export_controls(patient, view)


def _review_controls(patient: Any, view: Any) -> None:
    shown = _displayed(patient, view)
    options = dict(view.excludable)
    st.multiselect(
        "Items to exclude (each exclusion stays visible as a count)",
        list(options),
        default=[k for k in options if k in view.exclusions],
        format_func=lambda k: clean(options.get(k, k))[:120],
        key=shown.exclusions_key,
    )
    _decision_button(st, "Apply exclusions", "revise_exclusions", shown)
    left, right = st.columns(2)
    _decision_button(left, "Approve this summary", "approve", shown)
    _decision_button(right, "Reject", "reject", shown)


def _export_controls(patient: Any, view: Any) -> None:
    run = view.run
    allowed = view.state is not None and view.state.state == "current"
    if allowed and st.button("Prepare a new export", key="prepare_export"):
        prepared = _attempt(
            lambda: appointment_prep.authorize(patient.id, run.id, prepared_seq=_next_seq())
        )
        if prepared is not None:
            add_prepared(prepared)
            st.success(
                f"Export ref {str(prepared.export_id)[:8]}: approved summary, snapshot as of "
                f"{_when(prepared.verified_at)}."
            )
            st.caption(EXPORT_NOTE)
    elif not allowed and view.state is not None:
        st.info(MESSAGES["export_refused"] if view.state.state != "undetermined"
                else MESSAGES["records_busy"])  # fmt: skip


def _show_history(patient: Any, run_id: uuid.UUID) -> None:
    found = _attempt(lambda: appointment_prep.history(patient.id, run_id))
    if found is None:
        return
    st.markdown("**History**")
    for review in found.reviews:
        decision = review.decision.replace("_", " ")
        line = f"Round {review.review_round}: {decision} ({_when(review.decided_at)})"
        if review.exclusion_revision:
            r = review.exclusion_revision
            line += (
                f"; excluded {len(r.get('added', []))}, included again {len(r.get('removed', []))}"
            )
        st.text(line)
    for export in found.exports:
        entry = _offerable(patient.id, run_id, export.id)
        ref = str(export.id)[:8]
        if entry is None:
            st.text(f"Export ref {ref}: authorised snapshot as of {_when(export.verified_at)} · "
                    f"{NOT_AVAILABLE}")  # fmt: skip
            continue
        st.text(f"Export ref {ref}: authorised snapshot as of {_when(export.verified_at)} · "
                "file available in this session")  # fmt: skip
        st.download_button(
            "Download Markdown",
            data=entry.data,
            file_name=f"medimind-summary-{ref}.md",
            mime="text/markdown",
            key=f"download_{export.id}",
            on_click="ignore",
        )


def forget_checkpoints(patient_id: uuid.UUID) -> None:
    """Drop the patient's in-memory graph checkpoints after the history was deleted.

    A separate step from the deletion, which has already succeeded and is not reported as failed:
    the checkpoint is only a cache of saved state, and a leftover one is never resumed for a run
    that no longer exists (``prep_graph.decide`` re-checks the run in the database first). So a
    failure here is logged by exception class only and shown to no one.
    """
    try:
        prep_graph.forget(patient_id)
    except Exception as exc:  # noqa: BLE001 - class name only, never the message or a traceback
        logger.warning("Workflow checkpoint cleanup failed: error_class=%s", type(exc).__name__)


def _delete_history(patient: Any) -> None:
    with st.expander("Delete workflow history"):
        st.text(
            "Deletes every preparation, review and export record of this patient. Copies you "
            "keep outside MediMind are not affected."
        )
        confirm = st.checkbox("I understand", key="confirm_delete_history")
        if st.button("Delete workflow history", key="delete_history", disabled=not confirm):
            deleted = _attempt(lambda: appointment_prep.delete_history(patient.id))
            if deleted is not None:
                forget_checkpoints(patient.id)
                purge_prepared_exports(None)
                st.session_state.pop(RUN_KEY, None)
                st.rerun()
