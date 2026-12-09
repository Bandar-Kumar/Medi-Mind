"""Canonical serialization and the workflow hashes (``evidence-fp-2``, ``draft-2``; D29).

- ``F`` (evidence fingerprint): every in-scope evidence record, included AND excluded (each with
  its ``inclusion`` flag), the header counts and the code versions. Display-only metadata (file
  names, the patient's display name, timestamps, pipeline runs, chunks) is never part of it.
- ``draft_hash``: the in-memory draft model (template ids, parameters from stored values, labels,
  citation references, exclusions, versions). Documents appear by identifier only.
- ``body_hash`` / ``content_hash``: see ``app.workflows.render_md``.

Canonical JSON: UTF-8, sorted keys, compact separators, ``ensure_ascii=False``; Decimals as their
exact stored string, dates ISO, UUIDs lowercase, sets sorted; floats are refused. Text is never
normalized.
"""

import datetime as dt
import hashlib
import json
import uuid
from collections.abc import Mapping
from decimal import Decimal
from enum import Enum
from typing import Any

from app.workflows.compose import (
    fact_inclusion,
    in_scope_conflicts,
    in_scope_documents,
    in_scope_facts,
    section_of,
)
from app.workflows.contracts import Draft, PrepRequest, SectionKey
from app.workflows.evidence import EvidenceSnapshot

EVIDENCE_PREFIX = b"medimind/evidence-fp/2\n"
DRAFT_PREFIX = b"medimind/draft/2\n"
INCLUDED, EXCLUDED = "included", "excluded"


def _normal(value: Any) -> Any:
    if isinstance(value, bool) or value is None or isinstance(value, (int, str)):
        return value
    if isinstance(value, float):
        raise TypeError("floats are not canonical; use Decimal")
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, (dt.datetime, dt.date, dt.time)):
        return value.isoformat()
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, Mapping):
        return {str(k): _normal(v) for k, v in value.items()}
    if isinstance(value, (set, frozenset)):
        return sorted((_normal(v) for v in value), key=lambda v: json.dumps(v, sort_keys=True))
    if isinstance(value, (list, tuple)):
        return [_normal(v) for v in value]
    if hasattr(value, "model_dump"):
        return _normal(value.model_dump())
    raise TypeError(f"not canonical: {type(value).__name__}")


def canonical(value: Any) -> bytes:
    return json.dumps(
        _normal(value), sort_keys=True, separators=(",", ":"), ensure_ascii=False
    ).encode("utf-8")


def _sha(prefix: bytes, value: Any) -> str:
    return hashlib.sha256(prefix + canonical(value)).hexdigest()


def evidence_records(
    snapshot: EvidenceSnapshot, request: PrepRequest, exclusions: frozenset[str]
) -> list[dict[str, Any]]:
    """The canonical records ``F`` covers, each tagged with its section and inclusion."""
    inclusion = fact_inclusion(snapshot, request, exclusions)
    facts = in_scope_facts(snapshot, request)
    records: list[dict[str, Any]] = []
    for f in facts:
        records.append(
            {
                "kind": f"{f.source}_fact",
                "id": f.id,
                "section": section_of(f).value,
                "inclusion": INCLUDED if inclusion[f.id] else EXCLUDED,
                "fact_type": f.fact_type,
                "subject": f.subject,
                "negated": f.negated,
                "review_status": f.review_status,
                "review_reasons": sorted(f.review_reasons),
                "values": dict(f.values),
                "corrected": f.corrected,
                "decision_ids": sorted(f.decision_ids),
                "date": f.date,
                "date_precision": f.date_precision,
                "date_source": f.date_source,
                "document_id": f.document_id,
                "page_number": f.page_number,
                "char_start": f.char_start,
                "char_end": f.char_end,
                "excerpt_sha256": f.excerpt_sha256,
                "page_sha256": snapshot.page_sha256(f.document_id, f.page_number),
                "identity_check": f.identity_check,
            }
        )
    for d in in_scope_documents(snapshot, request):
        records.append(
            {
                "kind": "document",
                "id": d.id,
                "section": SectionKey.DOCUMENTS.value,
                "inclusion": INCLUDED,
                "doc_type": d.doc_type,
                "clinical_doc_type": d.clinical_doc_type,
                "document_date": d.document_date,
                "date_precision": d.date_precision,
                "identity_check": d.identity_check,
            }
        )
    for c in in_scope_conflicts(snapshot, request, facts):
        key = f"conflict:{c.key}"
        records.append(
            {
                "kind": f"{c.source}_conflict",
                "id": c.key,
                "section": SectionKey.CONFLICTS.value,
                "inclusion": EXCLUDED if key in exclusions else INCLUDED,
                "conflict_type": c.conflict_type,
                "fact_ids": sorted(c.fact_ids),
                "differing_fields": sorted(c.differing_fields),
                "status": c.status,
                "rule_version": c.rule_version,
            }
        )
    records.sort(key=lambda r: (r["kind"], r["id"]))
    return records


def header_counts(snapshot: EvidenceSnapshot, request: PrepRequest) -> dict[str, int]:
    facts = in_scope_facts(snapshot, request)
    return {
        "needs_review": sum(f.uncertain for f in facts)
        + (snapshot.lab_needs_review if SectionKey.LABS in request.sections else 0),
        "unknown_identity": sum(
            d.identity_check != "match" for d in in_scope_documents(snapshot, request)
        ),
        "mismatch_excluded": snapshot.mismatch_documents,
        "undated": sum(f.date is None for f in facts if f.usable),
    }


def evidence_hashes(
    snapshot: EvidenceSnapshot,
    request: PrepRequest,
    exclusions: frozenset[str],
    versions: Mapping[str, str],
) -> dict[str, Any]:
    """``F``, ``F_included``, ``F_excluded`` and per-section, per-inclusion hashes."""
    records = evidence_records(snapshot, request, exclusions)
    counts = header_counts(snapshot, request)
    sections: dict[str, dict[str, list]] = {}
    for record in records:
        sections.setdefault(record["section"], {}).setdefault(record["inclusion"], []).append(
            record
        )
    return {
        "evidence_fingerprint": _sha(
            EVIDENCE_PREFIX, {"records": records, "counts": counts, "versions": dict(versions)}
        ),
        "included_fp": _sha(EVIDENCE_PREFIX, [r for r in records if r["inclusion"] == INCLUDED]),
        "excluded_fp": _sha(EVIDENCE_PREFIX, [r for r in records if r["inclusion"] == EXCLUDED]),
        "section_hashes": {
            section: {inc: _sha(EVIDENCE_PREFIX, rows) for inc, rows in sorted(parts.items())}
            for section, parts in sorted(sections.items())
        },
    }


def draft_hash(draft: Draft) -> str:
    return _sha(DRAFT_PREFIX, draft)


def changed_sections(old: Mapping[str, Mapping[str, str]], new: Mapping[str, Mapping[str, str]]):  # noqa: ANN201
    """Section names whose included or excluded hash differs (for the stale explanation)."""
    return tuple(sorted(k for k in set(old) | set(new) if old.get(k) != new.get(k)))
