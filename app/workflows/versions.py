"""Version stamps of the Phase 7 workflow (docs/PHASE_7_PLAN.md §7.5, §8).

Every stamp takes part in the evidence fingerprint ``F`` and the draft hash, so a change to any of
them makes a pending draft ``stale`` (``version_changed``) and blocks new exports of an older
approval. Bump a stamp whenever the behaviour it names changes.
"""

from typing import Final

from app.clinical.versions import (
    CLINICAL_COMPARE_VERSION,
    CLINICAL_EXTRACTOR_VERSION,
    CLINICAL_NORMALIZER_VERSION,
)
from app.longitudinal.model import LONGITUDINAL_VERSION

WORKFLOW_TYPE: Final = "appointment_prep"
WORKFLOW_VERSION: Final = "appointment-prep-1"
SECTIONS_VERSION: Final = "sections-1"
TEMPLATES_VERSION: Final = "templates-1"
COMPOSE_VERSION: Final = "compose-1"
FINGERPRINT_VERSION: Final = "evidence-fp-2"
DRAFT_HASH_VERSION: Final = "draft-2"
EXPORT_FORMAT_VERSION: Final = "export-md-1"


def code_versions(reference_data_version: str) -> dict[str, str]:
    """Every version the reproducibility of a draft depends on (sorted keys)."""
    return dict(
        sorted(
            {
                "workflow": WORKFLOW_VERSION,
                "sections": SECTIONS_VERSION,
                "templates": TEMPLATES_VERSION,
                "compose": COMPOSE_VERSION,
                "fingerprint": FINGERPRINT_VERSION,
                "draft_hash": DRAFT_HASH_VERSION,
                "export_format": EXPORT_FORMAT_VERSION,
                "clinical_rules": CLINICAL_EXTRACTOR_VERSION,
                "clinical_norm": CLINICAL_NORMALIZER_VERSION,
                "clinical_compare": CLINICAL_COMPARE_VERSION,
                "longitudinal": LONGITUDINAL_VERSION,
                "reference_data": reference_data_version,
            }.items()
        )
    )
