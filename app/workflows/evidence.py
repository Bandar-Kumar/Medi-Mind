"""The evidence a workflow run reads, as plain immutable records (docs/PHASE_7_PLAN.md §7.4, §8).

The service's ``EvidenceGateway`` builds one ``EvidenceSnapshot`` per consistent read (between two
equal patient record versions). Everything here is pure data: exact stored excerpts and page texts
are carried for validation and rendering but hidden from ``repr`` and never logged.
"""

import datetime as dt
import hashlib
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Final

LAB: Final = "lab"
CLINICAL: Final = "clinical"
USABLE: Final = frozenset({"validated", "verified", "corrected"})
NEEDS_REVIEW: Final = "needs_review"
PATIENT: Final = "patient"
MATCH: Final = "match"
MISMATCH: Final = "mismatch"


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class EvidenceDocument:
    id: str
    doc_type: str
    clinical_doc_type: str | None
    document_date: dt.date | None
    date_precision: str | None
    identity_check: str  # match / unknown (mismatch documents are counted, never loaded)
    name: str = field(repr=False, default="")  # display only; never canonical identity

    @property
    def kind(self) -> str:
        return self.clinical_doc_type or self.doc_type


@dataclass(frozen=True)
class EvidenceFact:
    """One stored fact as the workflow sees it: display values resolved (latest correction, else
    machine-normalized), provenance exact, decisions by identifier."""

    id: str
    source: str  # lab / clinical
    fact_type: str  # medication / allergy / event / observation
    document_id: str
    page_number: int
    char_start: int | None
    char_end: int | None
    excerpt: str = field(repr=False)
    review_status: str = "validated"
    review_reasons: tuple[str, ...] = ()
    subject: str = PATIENT
    negated: bool = False
    date: dt.date | None = None
    date_precision: str | None = None
    date_source: str | None = None
    values: Mapping[str, Any] = field(repr=False, default_factory=dict)
    corrected: bool = False
    decision_ids: tuple[str, ...] = ()
    identity_check: str = "unknown"  # cautious default: can only add a warning

    @property
    def usable(self) -> bool:
        return self.review_status in USABLE and self.subject == PATIENT

    @property
    def uncertain(self) -> bool:
        return self.review_status == NEEDS_REVIEW and self.subject == PATIENT

    @property
    def identity_confirmed(self) -> bool:
        return self.identity_check == MATCH

    @property
    def excerpt_sha256(self) -> str:
        return sha256_text(self.excerpt)


@dataclass(frozen=True)
class EvidenceConflict:
    """A conflict between facts, never resolved. ``key`` is stable for the same members."""

    key: str
    source: str  # lab (stored, Phase 3) / clinical (derived, Phase 6)
    conflict_type: str
    fact_ids: tuple[str, ...]  # sorted
    differing_fields: tuple[str, ...] = ()
    status: str = "open"
    rule_version: str = ""


@dataclass(frozen=True)
class EvidenceSnapshot:
    """One consistent read of one patient's evidence."""

    patient_id: str
    documents: tuple[EvidenceDocument, ...]
    facts: tuple[EvidenceFact, ...]
    conflicts: tuple[EvidenceConflict, ...]
    page_texts: Mapping[tuple[str, int], str] = field(repr=False, default_factory=dict)
    lab_needs_review: int = 0
    mismatch_documents: int = 0
    reference_data_version: str = ""

    def document(self, document_id: str) -> EvidenceDocument | None:
        return next((d for d in self.documents if d.id == document_id), None)

    def fact(self, fact_id: str) -> EvidenceFact | None:
        return next((f for f in self.facts if f.id == fact_id), None)

    def page_sha256(self, document_id: str, page_number: int) -> str | None:
        text = self.page_texts.get((document_id, page_number))
        return None if text is None else sha256_text(text)

    def names(self) -> dict[str, str]:
        return {d.id: d.name for d in self.documents}
