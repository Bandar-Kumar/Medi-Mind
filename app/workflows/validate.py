"""Deterministic validation of a draft before it is saved, shown, approved or exported.

Every citation must be an exact slice of this patient's ORIGINAL stored page text (never an escaped
or rendered copy), name a fact of the snapshot with the same provenance, and carry the right
identity label. Every sentence must pass the frozen Phase 5 output gate. Fixed issue codes only.
"""

from collections.abc import Mapping

from app.answering.guardrails import prohibited_output
from app.workflows.contracts import Draft
from app.workflows.evidence import EvidenceSnapshot, sha256_text
from app.workflows.templates import TEMPLATES, render_line


def validate_draft(draft: Draft, snapshot: EvidenceSnapshot) -> tuple[str, ...]:
    issues: set[str] = set()
    names: Mapping[str, str] = snapshot.names()
    for line in draft.lines():
        if line.template_id not in TEMPLATES:
            issues.add("unknown_template")
            continue
        if line.kind in ("fact", "conflict") and not line.citations:
            issues.add("uncited_fact")
        for document_id in line.document_ids:
            if snapshot.document(document_id) is None:
                issues.add("source_missing")
        confirmed = True
        for citation in line.citations:
            fact = snapshot.fact(citation.fact_id)
            if fact is None or fact.document_id != citation.document_id:
                issues.add("source_missing")
                continue
            confirmed = confirmed and fact.identity_confirmed
            if (
                fact.page_number != citation.page_number
                or fact.char_start != citation.char_start
                or fact.char_end != citation.char_end
                or sha256_text(fact.excerpt) != citation.excerpt_sha256
            ):
                issues.add("citation_mismatch")
                continue
            if fact.char_start is None or fact.char_end is None:
                issues.add("offsets_missing")
                continue
            page = snapshot.page_texts.get((fact.document_id, fact.page_number))
            if page is None:
                issues.add("source_missing")
            elif page[fact.char_start : fact.char_end] != fact.excerpt:
                issues.add("excerpt_mismatch")
        if line.citations and line.identity_confirmed and not confirmed:
            issues.add("identity_label_missing")
        try:
            # The gate checks MediMind's own (template) wording. Stored values are quoted, as the
            # gate expects for exact stored evidence; a value that breaks out of its quotes is
            # checked like template text, so the check fails closed.
            text = render_line(line, names, wrap=lambda value: f'"{value}"')
        except (KeyError, IndexError):
            issues.add("template_parameters")
            continue
        if prohibited_output(text):
            issues.add("prohibited_language")
    return tuple(sorted(issues))
