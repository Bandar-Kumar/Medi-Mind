"""Typed contracts of the Phase 7 workflow (docs/PHASE_7_PLAN.md §9). Pydantic, frozen.

- ``PrepRequest``     what the user asked for: a date window and a controlled section list only
                      (no free-text topics, D9).
- ``Citation``        one exact source span (fact, document, page, offsets, excerpt hash).
- ``Line``            one summary line: a template id plus parameters filled from stored values.
- ``Draft``           the in-memory draft model; ``draft_hash`` is computed over it.
- ``DraftManifest``   what is persisted for a draft: references, codes and hashes, no text.
- ``ExclusionRevision`` one ``revise_exclusions`` decision: the full resulting set plus deltas.
- ``EvidenceStateCheck``, ``ExportAuthorization``, ``PreparedExport``, ``OfferCheck``.
"""

import datetime as dt
import uuid
from enum import StrEnum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.workflows.reasons import EvidenceState

HASH_PATTERN = r"^[0-9a-f]{64}$"


class SectionKey(StrEnum):
    DOCUMENTS = "documents"
    CHRONOLOGY = "chronology"
    MEDICATIONS = "medications"
    ALLERGIES = "allergies"
    EVENTS = "events"
    LABS = "labs"
    CONFLICTS = "conflicts"
    REVIEW = "review"
    GAPS = "gaps"
    QUESTIONS = "questions"


SELECTABLE_SECTIONS = frozenset(
    {
        SectionKey.MEDICATIONS,
        SectionKey.ALLERGIES,
        SectionKey.EVENTS,
        SectionKey.LABS,
        SectionKey.CONFLICTS,
        SectionKey.QUESTIONS,
    }
)
ALWAYS_SECTIONS = (SectionKey.DOCUMENTS, SectionKey.CHRONOLOGY, SectionKey.REVIEW, SectionKey.GAPS)
SECTION_ORDER = (
    SectionKey.DOCUMENTS,
    SectionKey.CHRONOLOGY,
    SectionKey.MEDICATIONS,
    SectionKey.ALLERGIES,
    SectionKey.EVENTS,
    SectionKey.LABS,
    SectionKey.CONFLICTS,
    SectionKey.REVIEW,
    SectionKey.GAPS,
    SectionKey.QUESTIONS,
)


class Label(StrEnum):
    DOCUMENTED = "documented"
    DERIVED = "derived"
    UNCERTAIN = "uncertain"
    CONFLICTING = "conflicting"
    UNAVAILABLE = "unavailable"


LineKind = Literal["fact", "document", "conflict", "notice", "question"]
EXCLUDABLE_KINDS = frozenset({"fact", "conflict", "question"})


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class PrepRequest(_Frozen):
    window_start: dt.date | None = None
    window_end: dt.date | None = None
    sections: frozenset[SectionKey] = Field(default=SELECTABLE_SECTIONS)

    @model_validator(mode="after")
    def _valid(self) -> "PrepRequest":
        if self.window_start and self.window_end and self.window_start > self.window_end:
            raise ValueError("window_start is after window_end")
        if not self.sections:
            raise ValueError("choose at least one section")
        if not self.sections <= SELECTABLE_SECTIONS:
            raise ValueError("unknown section")
        return self

    def within(self, day: dt.date | None) -> bool:
        """Dated items outside the window are out of scope; undated items stay (listed apart)."""
        if day is None:
            return True
        if self.window_start and day < self.window_start:
            return False
        return not (self.window_end and day > self.window_end)


class Citation(_Frozen):
    fact_id: str
    document_id: str
    page_number: int
    char_start: int
    char_end: int
    excerpt_sha256: str = Field(pattern=HASH_PATTERN)


class Line(_Frozen):
    key: str
    kind: LineKind
    template_id: str
    params: tuple[tuple[str, str], ...] = Field(
        default=(), repr=False
    )  # stored values: never logged
    label: Label
    citations: tuple[Citation, ...] = ()
    document_ids: tuple[str, ...] = ()
    identity_confirmed: bool = True

    @property
    def excludable(self) -> bool:
        return self.kind in EXCLUDABLE_KINDS


class Section(_Frozen):
    key: SectionKey
    lines: tuple[Line, ...] = ()
    excluded: int = 0  # lines of this section excluded by the reviewer (always shown as a count)


class Draft(_Frozen):
    request: PrepRequest
    sections: tuple[Section, ...]
    exclusions: frozenset[str] = frozenset()
    versions: dict[str, str]

    def lines(self) -> tuple[Line, ...]:
        return tuple(line for s in self.sections for line in s.lines)

    def section(self, key: SectionKey) -> Section | None:
        return next((s for s in self.sections if s.key == key), None)


class LineRef(_Frozen):
    key: str
    kind: LineKind
    template_id: str
    label: Label
    citations: tuple[Citation, ...] = ()
    document_ids: tuple[str, ...] = ()
    identity_confirmed: bool = True


class SectionRef(_Frozen):
    key: SectionKey
    lines: tuple[LineRef, ...] = ()
    excluded: int = 0


class DraftManifest(_Frozen):
    """Persisted per round: references, codes, counts and hashes only (D7: no medical text)."""

    round: int = Field(ge=0)
    sections: tuple[SectionRef, ...]
    exclusions: frozenset[str] = frozenset()
    excludable: frozenset[str] = frozenset()  # keys a reviewer may exclude in this round
    versions: dict[str, str]
    record_version: int = Field(ge=0)
    evidence_fingerprint: str = Field(pattern=HASH_PATTERN)
    included_fp: str = Field(pattern=HASH_PATTERN)
    excluded_fp: str = Field(pattern=HASH_PATTERN)
    section_hashes: dict[str, dict[str, str]]
    draft_hash: str = Field(pattern=HASH_PATTERN)


class ExclusionRevision(_Frozen):
    """One ``revise_exclusions`` decision (exclude and restore together)."""

    from_round: int = Field(ge=0)
    previous: frozenset[str]
    resulting_set: frozenset[str]
    added: frozenset[str]
    removed: frozenset[str]
    counts: dict[str, int] = {}

    @model_validator(mode="after")
    def _algebra(self) -> "ExclusionRevision":
        if self.added & self.removed:
            raise ValueError("a key cannot be excluded and restored at once")
        if not (self.added | self.removed):
            raise ValueError("no change")
        if self.added & self.previous:
            raise ValueError("already excluded")
        if not self.removed <= self.previous:
            raise ValueError("restored keys were not excluded")
        if self.resulting_set != (self.previous | self.added) - self.removed:
            raise ValueError("resulting set does not match the change")
        return self


class EvidenceStateCheck(_Frozen):
    state: EvidenceState
    mode: Literal["display", "locked"]
    rule: Literal[
        "versions", "snapshot", "regressed", "fast_path", "missing_source", "fingerprint", "equal"
    ]
    as_of_version: int | None = None
    checked_at: dt.datetime
    changed_sections: tuple[str, ...] = ()
    missing_keys_count: int = 0


class ExportAuthorization(_Frozen):
    export_id: uuid.UUID
    run_id: uuid.UUID
    approval_review_id: uuid.UUID
    record_version: int
    evidence_fingerprint: str = Field(pattern=HASH_PATTERN)
    draft_hash: str = Field(pattern=HASH_PATTERN)
    body_hash: str = Field(pattern=HASH_PATTERN)
    content_hash: str = Field(pattern=HASH_PATTERN)
    format_version: str
    verified_at: dt.datetime


class PreparedExport(_Frozen):
    """A session-store entry (D28): never persisted, never logged."""

    export_id: uuid.UUID
    patient_id: uuid.UUID
    run_id: uuid.UUID
    content_hash: str = Field(pattern=HASH_PATTERN)
    prepared_seq: int = Field(ge=0)
    verified_at: dt.datetime
    data: bytes = Field(repr=False)


class OfferCheck(_Frozen):
    """Authorisation and integrity only. It never says anything about evidence currency."""

    ok: bool
    reason: Literal["ok", "no_authorization", "wrong_patient_or_run", "hash_mismatch"]
