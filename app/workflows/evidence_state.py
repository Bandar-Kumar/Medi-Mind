"""Evidence-state semantics (docs/PHASE_7_PLAN.md §7.6). Pure, ordered; first rule wins.

1. ``version_changed``  the code versions differ from the reference (no database read needed);
2. ``undetermined``     display mode without a consistent snapshot after the retry budget, or a
                        record version lower than the reference (``version_regressed``);
3. display fast path    ``v == record_version_R`` -> ``current`` (never in locked operations);
4. ``source_deleted``   a document, page or fact referenced by the reference is missing;
5. ``changed``          the recalculated ``F`` differs (included OR excluded evidence);
6. ``current``          ``F == F_R``, whatever the record version is.

The result is true "as of" its version and time only; it is never claimed to stay current.
"""

import datetime as dt
from collections.abc import Mapping
from typing import Literal

from app.workflows.contracts import EvidenceStateCheck
from app.workflows.reasons import EvidenceState


def evaluate(
    *,
    mode: Literal["display", "locked"],
    reference_versions: Mapping[str, str],
    current_versions: Mapping[str, str],
    reference_record_version: int,
    reference_fingerprint: str,
    consistent: bool,
    current_record_version: int | None,
    current_fingerprint: str | None = None,
    missing_sources: int = 0,
    changed_sections: tuple[str, ...] = (),
    now: dt.datetime | None = None,
) -> EvidenceStateCheck:
    at = now or dt.datetime.now(dt.UTC)

    def result(state: EvidenceState, rule: str, **extra: object) -> EvidenceStateCheck:
        return EvidenceStateCheck(
            state=state,
            mode=mode,
            rule=rule,  # type: ignore[arg-type]
            as_of_version=current_record_version,
            checked_at=at,
            **extra,  # type: ignore[arg-type]
        )

    if dict(reference_versions) != dict(current_versions):
        return result(EvidenceState.VERSION_CHANGED, "versions")
    if not consistent or current_record_version is None:
        return result(EvidenceState.UNDETERMINED, "snapshot")
    if current_record_version < reference_record_version:
        return result(EvidenceState.UNDETERMINED, "regressed")
    if mode == "display" and current_record_version == reference_record_version:
        return result(EvidenceState.CURRENT, "fast_path")
    if missing_sources:
        return result(
            EvidenceState.SOURCE_DELETED, "missing_source", missing_keys_count=missing_sources
        )
    if current_fingerprint is None:
        return result(EvidenceState.UNDETERMINED, "snapshot")
    if current_fingerprint != reference_fingerprint:
        return result(EvidenceState.CHANGED, "fingerprint", changed_sections=changed_sections)
    return result(EvidenceState.CURRENT, "equal")
