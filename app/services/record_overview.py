"""Read-only Record overview (Phase 7, workflow A): the same deterministic sections as the
appointment preparation, for all dates, with nothing saved and nothing to approve.

The draft is validated like a workflow draft; on any issue the lines are withheld (never repaired)
and only the fixed issue codes are returned.
"""

import logging
import uuid
from dataclasses import dataclass

from app.services.appointment_prep import ShownLine, shown_lines
from app.services.workflow_tools import EvidenceGateway
from app.workflows.compose import build_draft
from app.workflows.contracts import PrepRequest
from app.workflows.validate import validate_draft
from app.workflows.versions import code_versions

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Overview:
    lines: tuple[ShownLine, ...]
    issues: tuple[str, ...] = ()


def overview(patient_id: uuid.UUID, *, gateway: EvidenceGateway | None = None) -> Overview:
    snapshot = (gateway or EvidenceGateway()).snapshot(patient_id)
    draft = build_draft(
        snapshot, PrepRequest(), frozenset(), code_versions(snapshot.reference_data_version)
    )
    issues = validate_draft(draft, snapshot)
    if issues:
        logger.warning(
            "Record overview withheld: patient_id=%s issues=%s", patient_id, ",".join(issues)
        )
        return Overview(lines=(), issues=issues)
    return Overview(lines=shown_lines(draft, snapshot))
