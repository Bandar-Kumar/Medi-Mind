"""The workflow's ``EvidenceGateway``: read-only, patient-scoped evidence reads (Phase 7, tier R).

Builds one ``EvidenceSnapshot`` from the existing Phase 3-6 read paths, unchanged:
- documents: ``list_timeline_documents`` (dates, identity) and ``list_clinical_documents``
  (Phase 6 type, display name);
- clinical facts: ``list_clinical_facts`` with the Phase 6 ``to_fact`` (corrections applied,
  identity carried); identity-``mismatch`` facts are dropped and their documents counted;
- lab facts: ``list_usable_facts`` with the Phase 4 ``fact_view``/``to_observation`` display values;
  needs-review lab results are only counted (``count_facts_by_status``);
- conflicts: stored lab conflicts (``services.facts.conflicts``) and derived clinical conflicts
  (``detect_conflicts``), never resolved; a stored conflict with fewer than two live members is
  ignored (USER_FLOWS F10);
- the stored page texts of every fact's page (``stored_page_texts``), for exact-slice checks.

Session semantics (D27): every repository call opens its own short transaction at READ COMMITTED
(the engine default), and the gateway never holds a session across calls, so it must never be
called inside a version-row lock (D24). ``between_queries`` is a test hook (T30): it is called after
the clinical reads and before the lab reads, and is ``None`` in production.
"""

import uuid
from collections.abc import Callable
from dataclasses import dataclass

from app.clinical.compare import detect_conflicts
from app.extraction.reference import load_reference
from app.records.clinical import list_clinical_documents, list_clinical_facts, stored_page_texts
from app.records.longitudinal import (
    count_facts_by_status,
    list_timeline_documents,
    list_usable_facts,
)
from app.services import facts as fact_service
from app.services.clinical_records import to_fact
from app.services.facts import fact_view
from app.services.longitudinal import to_observation
from app.workflows.evidence import (
    CLINICAL,
    LAB,
    MISMATCH,
    NEEDS_REVIEW,
    EvidenceConflict,
    EvidenceDocument,
    EvidenceFact,
    EvidenceSnapshot,
)


@dataclass
class EvidenceGateway:
    between_queries: Callable[[], None] | None = None
    calls: int = 0  # number of snapshots built (tests assert no reads under a lock)

    def snapshot(self, patient_id: uuid.UUID) -> EvidenceSnapshot:
        self.calls += 1
        timeline = list_timeline_documents(patient_id)
        clinical_docs = {d.document_id: d for d in list_clinical_documents(patient_id)}
        mismatch = {d.id for d in timeline if d.identity_check == MISMATCH}
        documents = tuple(
            EvidenceDocument(
                id=str(d.id),
                doc_type=d.doc_type,
                clinical_doc_type=(
                    clinical_docs[d.id].clinical_doc_type if d.id in clinical_docs else None
                ),
                document_date=d.document_date,
                date_precision=d.document_date_precision,
                identity_check=d.identity_check,
                name=d.original_filename,
            )
            for d in timeline
            if d.id not in mismatch
        )
        by_document = {d.id: d for d in timeline}

        facts: list[EvidenceFact] = []
        clinical_for_conflicts = []
        for view in list_clinical_facts(patient_id):
            if view.identity_check == MISMATCH or view.document_id in mismatch:
                continue
            fact = to_fact(view)
            clinical_for_conflicts.append(fact)
            facts.append(
                EvidenceFact(
                    id=fact.id,
                    source=CLINICAL,
                    fact_type=fact.fact_type,
                    document_id=fact.document_id,
                    page_number=fact.page_number,
                    char_start=fact.char_start,
                    char_end=fact.char_end,
                    excerpt=fact.source_excerpt,
                    review_status=fact.review_status,
                    review_reasons=tuple(fact.review_reasons),
                    subject=fact.subject,
                    negated=fact.negated,
                    date=fact.date,
                    date_precision=fact.date_precision,
                    date_source=fact.date_source,
                    values=dict(fact.values),
                    corrected=view.review_status == "corrected",
                    decision_ids=tuple(sorted(str(d.id) for d in view.decisions)),
                    identity_check=fact.identity_check,
                )
            )
        if self.between_queries is not None:
            self.between_queries()

        for record in list_usable_facts(patient_id):
            document = by_document.get(record.document_id)
            if document is None or document.identity_check == MISMATCH:
                continue
            view = fact_view(record)
            o = to_observation(view, document)
            facts.append(
                EvidenceFact(
                    id=o.fact_id,
                    source=LAB,
                    fact_type="observation",
                    document_id=o.document_id,
                    page_number=o.page_number,
                    char_start=o.char_start,
                    char_end=o.char_end,
                    excerpt=record.source_excerpt,
                    review_status=o.review_status,
                    review_reasons=tuple(record.review_reasons),
                    date=o.effective_date,
                    date_precision=o.date_precision,
                    date_source=o.date_source,
                    values={
                        "analyte_name": o.analyte_name,
                        "analyte_raw": o.analyte_raw,
                        "value": o.value,
                        "comparator": o.comparator,
                        "unit": o.unit,
                        "qualitative": o.qualitative,
                        "ref_low": o.ref_low,
                        "ref_high": o.ref_high,
                        "range_comparison": o.range_comparison,
                        "value_raw": o.value_raw,
                        "unit_raw": o.unit_raw,
                        "ref_range_raw": o.ref_range_raw,
                    },
                    corrected=o.value_source == "human_correction",
                    decision_ids=tuple(sorted(str(d.id) for d in record.decisions)),
                    identity_check=o.identity_check,
                )
            )
        lab_needs_review = sum(
            c.count for c in count_facts_by_status(patient_id) if c.review_status == NEEDS_REVIEW
        )

        known = {f.id for f in facts}
        conflicts: list[EvidenceConflict] = []
        for view in fact_service.conflicts(patient_id, current=True):
            members = tuple(
                sorted(str(m) for m in view.conflict.member_fact_ids if str(m) in known)
            )
            if len(members) < 2:
                continue
            conflicts.append(
                EvidenceConflict(
                    key=f"lab:{view.conflict.id}",
                    source=LAB,
                    conflict_type=view.conflict.conflict_type,
                    fact_ids=members,
                    status=view.conflict.status,
                    rule_version=view.conflict.description,
                )
            )
        for conflict in detect_conflicts(clinical_for_conflicts):
            ids = tuple(sorted(conflict.member_ids))
            conflicts.append(
                EvidenceConflict(
                    key=f"clinical:{conflict.conflict_type}:{ids[0]}:{ids[1]}",
                    source=CLINICAL,
                    conflict_type=conflict.conflict_type,
                    fact_ids=ids,
                    differing_fields=tuple(conflict.differing_fields),
                    rule_version="clinical-compare-1",
                )
            )

        keys = sorted({(uuid.UUID(f.document_id), f.page_number) for f in facts})
        pages = stored_page_texts(patient_id, keys) if keys else {}
        return EvidenceSnapshot(
            patient_id=str(patient_id),
            documents=documents,
            facts=tuple(facts),
            conflicts=tuple(conflicts),
            page_texts=pages,
            lab_needs_review=lab_needs_review,
            mismatch_documents=len(mismatch),
            reference_data_version=load_reference().version,
        )
