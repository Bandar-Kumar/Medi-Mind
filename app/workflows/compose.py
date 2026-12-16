"""Deterministic section builders and the draft model ``sections-1`` / ``compose-2``.

Pure functions of (snapshot, request, exclusions, versions): the same inputs always give the same
draft, so the same evidence gives the same ``draft_hash`` (D29). Only stored values are used;
nothing is inferred, conflicts are listed and never resolved, unknown stays unknown:
- a medicine's latest record is never called current, and a medicine missing from a later
  document is never called stopped (only an explicit "discontinued" mention is);
- an absent allergy record is "not documented", never "no allergies";
- needs-review facts are counted, never shown as facts; family-history facts are left out.
"""

import datetime as dt
from collections import defaultdict
from collections.abc import Iterable, Sequence
from decimal import Decimal
from typing import Any

from app.workflows.contracts import (
    ALWAYS_SECTIONS,
    SECTION_ORDER,
    Citation,
    Draft,
    Label,
    Line,
    PrepRequest,
    Section,
    SectionKey,
)
from app.workflows.evidence import CLINICAL, LAB, EvidenceConflict, EvidenceFact, EvidenceSnapshot

MED_FIELDS = (
    "strength_value",
    "strength_unit",
    "frequency_per_day",
    "as_needed",
    "dosage_form",
    "route_norm",
)
FACT_SECTION = {
    "medication": SectionKey.MEDICATIONS,
    "allergy": SectionKey.ALLERGIES,
    "event": SectionKey.EVENTS,
    "observation": SectionKey.LABS,
}
WHAT = {
    SectionKey.MEDICATIONS: "medication records",
    SectionKey.ALLERGIES: "allergy records",
    SectionKey.EVENTS: "documented diagnoses or events",
    SectionKey.LABS: "laboratory results",
    SectionKey.CONFLICTS: "conflicting records",
}


# --- formatting of stored values (no interpretation) ---------------------------------------------


def _date(day: dt.date | None) -> str:
    return day.isoformat() if day else "undated"


def _text(value: Any) -> str:
    if value is None or value == "":
        return "not recorded"
    if isinstance(value, Decimal):
        return format(value, "f")
    return " ".join(str(value).split())


def fact_key(fact_id: str) -> str:
    return f"fact:{fact_id}"


def conflict_key(conflict: EvidenceConflict) -> str:
    return f"conflict:{conflict.key}"


def _cite(fact: EvidenceFact) -> Citation:
    return Citation(
        fact_id=fact.id,
        document_id=fact.document_id,
        page_number=fact.page_number,
        char_start=fact.char_start if fact.char_start is not None else -1,
        char_end=fact.char_end if fact.char_end is not None else -1,
        excerpt_sha256=fact.excerpt_sha256,
    )


def _sort_key(fact: EvidenceFact) -> tuple:
    return (
        fact.date or dt.date.max,
        fact.document_id,
        fact.page_number,
        fact.char_start or 0,
        fact.id,
    )


# --- scope ----------------------------------------------------------------------------------------


def section_of(fact: EvidenceFact) -> SectionKey:
    return FACT_SECTION.get(fact.fact_type, SectionKey.EVENTS)


def in_scope_facts(snapshot: EvidenceSnapshot, request: PrepRequest) -> tuple[EvidenceFact, ...]:
    """Patient facts (usable or awaiting review) of the selected sections within the window."""
    return tuple(
        sorted(
            (
                f
                for f in snapshot.facts
                if (f.usable or f.uncertain)
                and section_of(f) in request.sections
                and request.within(f.date)
            ),
            key=_sort_key,
        )
    )


def in_scope_documents(snapshot: EvidenceSnapshot, request: PrepRequest):  # noqa: ANN201
    return tuple(
        sorted(
            (d for d in snapshot.documents if request.within(d.document_date)),
            key=lambda d: (d.document_date or dt.date.max, d.id),
        )
    )


def in_scope_conflicts(
    snapshot: EvidenceSnapshot, request: PrepRequest, facts: Sequence[EvidenceFact]
) -> tuple[EvidenceConflict, ...]:
    if SectionKey.CONFLICTS not in request.sections:
        return ()
    usable = {f.id for f in facts if f.usable}
    return tuple(
        sorted(
            (
                c
                for c in snapshot.conflicts
                if len(c.fact_ids) >= 2 and all(i in usable for i in c.fact_ids)
            ),
            key=lambda c: c.key,
        )
    )


# --- section builders -----------------------------------------------------------------------------


def _fact_line(fact: EvidenceFact, template: str, params: dict[str, str]) -> Line:
    return Line(
        key=fact_key(fact.id),
        kind="fact",
        template_id=template,
        params=tuple(sorted(params.items())),
        label=Label.DOCUMENTED,
        citations=(_cite(fact),),
        document_ids=(fact.document_id,),
        identity_confirmed=fact.identity_confirmed,
    )


def _medicine_key(fact: EvidenceFact) -> tuple[str, bool]:
    generic = fact.values.get("name_norm")
    if generic:
        return f"generic:{generic}", False
    return f"text:{_text(fact.values.get('name_raw')).lower()}", True


def _strength(values: Any) -> str:
    value, unit = values.get("strength_value"), values.get("strength_unit")
    return "strength not recorded" if value is None else f"{_text(value)} {_text(unit)}"


def _frequency(values: Any) -> str:
    if values.get("as_needed"):
        return "as needed"
    per_day = values.get("frequency_per_day")
    return "frequency not recorded" if per_day is None else f"{per_day} per day"


def medication_lines(facts: Iterable[EvidenceFact]) -> list[Line]:
    groups: dict[tuple[str, bool], list[EvidenceFact]] = defaultdict(list)
    for fact in facts:
        if fact.fact_type == "medication" and fact.usable:
            groups[_medicine_key(fact)].append(fact)
    lines: list[Line] = []
    for (_key, uncertain_match), entries in sorted(groups.items()):
        entries.sort(key=_sort_key)
        previous: EvidenceFact | None = None
        for fact in entries:
            v = fact.values
            params = {
                "medicine": _text(v.get("name_raw")),
                "strength": _strength(v),
                "frequency": _frequency(v),
                "date": _date(fact.date),
            }
            if v.get("mention_context") == "discontinued":
                template = "med.discontinued"
                params = {"medicine": params["medicine"], "date": params["date"]}
            elif previous is None:
                template = "med.first"
            else:
                changed = [f for f in MED_FIELDS if v.get(f) != previous.values.get(f)]
                if changed:
                    template = "med.changed"
                    params["fields"] = ", ".join(changed)
                else:
                    template = "med.repeated"
            lines.append(_fact_line(fact, template, params))
            previous = fact
        if uncertain_match:
            first = entries[0]
            lines.append(
                Line(
                    key=f"notice:uncertain_match:{first.id}",
                    kind="notice",
                    template_id="med.uncertain_match",
                    params=(("medicine", _text(first.values.get("name_raw"))),),
                    label=Label.UNCERTAIN,
                    document_ids=(first.document_id,),
                )
            )
    return lines


def allergy_lines(facts: Iterable[EvidenceFact]) -> list[Line]:
    lines = []
    for fact in facts:
        if fact.fact_type != "allergy" or not fact.usable:
            continue
        v = fact.values
        if v.get("allergy_status") == "none_known":
            lines.append(_fact_line(fact, "allergy.none_known", {"date": _date(fact.date)}))
            continue
        severity = v.get("severity_norm")
        lines.append(
            _fact_line(
                fact,
                "allergy.item",
                {
                    "substance": _text(v.get("substance_raw")),
                    "status": _text(v.get("allergy_status")),
                    "severity": f", severity {_text(severity)}" if severity else "",
                    "date": _date(fact.date),
                },
            )
        )
    return lines


def event_lines(facts: Iterable[EvidenceFact]) -> list[Line]:
    return [
        _fact_line(
            fact,
            "event.item",
            {
                "event_type": _text(fact.values.get("event_type")).replace("_", " "),
                "description": _text(fact.values.get("description_raw")),
                "date": _date(fact.date),
            },
        )
        for fact in facts
        if fact.fact_type == "event" and fact.usable
    ]


def lab_lines(facts: Iterable[EvidenceFact]) -> list[Line]:
    labs = [f for f in facts if f.fact_type == "observation" and f.usable]
    labs.sort(key=lambda f: (_text(f.values.get("analyte_name")),) + _sort_key(f))
    lines = []
    for fact in labs:
        v = fact.values
        low, high = v.get("ref_low"), v.get("ref_high")
        printed = "not printed" if low is None and high is None else f"{_text(low)}-{_text(high)}"
        comparison = v.get("range_comparison")
        lines.append(
            _fact_line(
                fact,
                "lab.item",
                {
                    "analyte": _text(v.get("analyte_name") or v.get("analyte_raw")),
                    "value": _text(
                        v.get("value") if v.get("value") is not None else v.get("qualitative")
                    ),
                    "unit": _text(v.get("unit")) if v.get("unit") else "",
                    "date": _date(fact.date),
                    "range": printed,
                    "comparison": f"{comparison} printed range" if comparison else "no comparison",
                },
            )
        )
    return lines


def conflict_lines(
    conflicts: Sequence[EvidenceConflict], facts_by_id: dict[str, EvidenceFact]
) -> list[Line]:
    lines = []
    for conflict in conflicts:
        members = [facts_by_id[i] for i in conflict.fact_ids if i in facts_by_id]
        if conflict.source == LAB:
            first = members[0]
            params = {
                "analyte": _text(first.values.get("analyte_name")),
                "date": _date(first.date),
            }
            template = "conflict.lab"
        else:
            params = {
                "conflict_type": conflict.conflict_type.replace("_", " "),
                "fields": ", ".join(conflict.differing_fields) or "status",
            }
            template = "conflict.clinical"
        lines.append(
            Line(
                key=conflict_key(conflict),
                kind="conflict",
                template_id=template,
                params=tuple(sorted(params.items())),
                label=Label.CONFLICTING,
                citations=tuple(_cite(m) for m in members),
                document_ids=tuple(dict.fromkeys(m.document_id for m in members)),
                identity_confirmed=all(m.identity_confirmed for m in members),
            )
        )
    return lines


def _notice(key: str, template: str, label: Label, **params: Any) -> Line:
    return Line(
        key=f"notice:{key}",
        kind="notice",
        template_id=template,
        params=tuple(sorted((k, _text(v)) for k, v in params.items())),
        label=label,
    )


def question_lines(
    request: PrepRequest,
    facts: Sequence[EvidenceFact],
    conflicts: Sequence[EvidenceConflict],
    facts_by_id: dict[str, EvidenceFact],
    review_count: int,
    unknown_identity: int,
) -> list[Line]:
    if SectionKey.QUESTIONS not in request.sections:
        return []
    lines: list[Line] = []
    for conflict in conflicts:
        members = [facts_by_id[i] for i in conflict.fact_ids if i in facts_by_id]
        subject = _text(
            members[0].values.get("name_raw")
            or members[0].values.get("substance_raw")
            or members[0].values.get("analyte_name")
        )
        lines.append(
            Line(
                key=f"question:conflict:{conflict.key}",
                kind="question",
                template_id="q.conflict",
                params=(
                    ("fields", ", ".join(conflict.differing_fields) or "values"),
                    ("subject", subject),
                ),
                label=Label.DERIVED,
                citations=tuple(_cite(m) for m in members),
                document_ids=tuple(dict.fromkeys(m.document_id for m in members)),
                identity_confirmed=all(m.identity_confirmed for m in members),
            )
        )
    # Only when no allergy record exists at all: records awaiting review are counted by q.review,
    # and saying "no allergy status is documented" would be untrue.
    if SectionKey.ALLERGIES in request.sections and not any(
        f.fact_type == "allergy" and (f.usable or f.uncertain) for f in facts
    ):
        lines.append(
            Line(
                key="question:allergy_unknown",
                kind="question",
                template_id="q.allergy_unknown",
                label=Label.DERIVED,
            )
        )
    if SectionKey.MEDICATIONS in request.sections:
        latest: dict[tuple[str, bool], EvidenceFact] = {}
        for fact in facts:
            if fact.fact_type == "medication" and fact.usable and fact.date is not None:
                latest[_medicine_key(fact)] = fact  # facts are sorted by date
        for _key, fact in sorted(latest.items()):
            if fact.values.get("mention_context") == "discontinued":
                continue
            lines.append(
                Line(
                    # Keyed by the fact id: line keys are persisted and must hold no medical text.
                    key=f"question:med_status:{fact.id}",
                    kind="question",
                    template_id="q.med_status",
                    params=(
                        ("date", _date(fact.date)),
                        ("medicine", _text(fact.values.get("name_raw"))),
                    ),
                    label=Label.DERIVED,
                    citations=(_cite(fact),),
                    document_ids=(fact.document_id,),
                    identity_confirmed=fact.identity_confirmed,
                )
            )
    if review_count:
        lines.append(
            Line(
                key="question:review",
                kind="question",
                template_id="q.review",
                params=(("count", str(review_count)),),
                label=Label.DERIVED,
            )
        )
    if unknown_identity:
        lines.append(
            Line(
                key="question:identity",
                kind="question",
                template_id="q.identity",
                params=(("count", str(unknown_identity)),),
                label=Label.DERIVED,
            )
        )
    return lines


# --- draft ----------------------------------------------------------------------------------------


def build_draft(
    snapshot: EvidenceSnapshot,
    request: PrepRequest,
    exclusions: frozenset[str],
    versions: dict[str, str],
) -> Draft:
    facts = in_scope_facts(snapshot, request)
    by_id = {f.id: f for f in facts}
    documents = in_scope_documents(snapshot, request)
    conflicts = in_scope_conflicts(snapshot, request, facts)
    review_by_type: dict[str, int] = defaultdict(int)
    for fact in facts:
        if fact.uncertain:
            review_by_type[fact.fact_type] += 1
    if SectionKey.LABS in request.sections:
        review_by_type["observation"] += snapshot.lab_needs_review
    review_total = sum(review_by_type.values())
    unknown_identity = sum(d.identity_check != "match" for d in documents)

    built: dict[SectionKey, list[Line]] = defaultdict(list)
    for d in documents:
        built[SectionKey.DOCUMENTS].append(
            Line(
                key=f"document:{d.id}",
                kind="document",
                template_id="doc.item",
                params=(
                    ("date", _date(d.document_date)),
                    ("kind", _text(d.kind).replace("_", " ")),
                ),
                label=Label.DOCUMENTED,
                document_ids=(d.id,),
                identity_confirmed=d.identity_check == "match",
            )
        )
    chronology: list[tuple[dt.date, str, Line]] = []
    for d in documents:
        if d.document_date is not None:
            chronology.append(
                (
                    d.document_date,
                    f"0:{d.id}",
                    Line(
                        key=f"chrono:document:{d.id}",
                        kind="document",
                        template_id="chrono.document",
                        params=(
                            ("date", _date(d.document_date)),
                            ("kind", _text(d.kind).replace("_", " ")),
                        ),
                        label=Label.DERIVED,
                        document_ids=(d.id,),
                        identity_confirmed=d.identity_check == "match",
                    ),
                )
            )
    for fact in facts:
        if fact.fact_type == "event" and fact.usable and fact.date is not None:
            chronology.append(
                (
                    fact.date,
                    f"1:{fact.id}",
                    Line(
                        key=f"chrono:event:{fact.id}",
                        kind="document",
                        template_id="chrono.event",
                        params=(
                            ("date", _date(fact.date)),
                            ("event_type", _text(fact.values.get("event_type")).replace("_", " ")),
                        ),
                        label=Label.DERIVED,
                        citations=(_cite(fact),),
                        document_ids=(fact.document_id,),
                        identity_confirmed=fact.identity_confirmed,
                    ),
                )
            )
    built[SectionKey.CHRONOLOGY] = [line for _, _, line in sorted(chronology, key=lambda t: t[:2])]
    if SectionKey.MEDICATIONS in request.sections:
        built[SectionKey.MEDICATIONS] = medication_lines(facts)
    if SectionKey.ALLERGIES in request.sections:
        built[SectionKey.ALLERGIES] = allergy_lines(facts)
    if SectionKey.EVENTS in request.sections:
        built[SectionKey.EVENTS] = event_lines(facts)
    if SectionKey.LABS in request.sections:
        built[SectionKey.LABS] = lab_lines(facts)
    if SectionKey.CONFLICTS in request.sections:
        built[SectionKey.CONFLICTS] = conflict_lines(conflicts, by_id)

    review = built[SectionKey.REVIEW]
    names = {"medication": "medication item(s)", "allergy": "allergy item(s)",
             "event": "event item(s)", "observation": "laboratory result(s)"}  # fmt: skip
    for fact_type in sorted(review_by_type):
        if review_by_type[fact_type]:
            review.append(
                _notice(
                    f"review:{fact_type}",
                    "review.count",
                    Label.UNCERTAIN,
                    count=review_by_type[fact_type],
                    what=names.get(fact_type, "item(s)"),
                )
            )
    if unknown_identity:
        review.append(
            _notice("identity", "notice.identity", Label.UNCERTAIN, count=unknown_identity)
        )
    if snapshot.mismatch_documents:
        review.append(
            _notice(
                "mismatch", "notice.mismatch", Label.UNCERTAIN, count=snapshot.mismatch_documents
            )
        )
    undated = sum(f.date is None for f in facts if f.usable)
    if undated:
        review.append(_notice("undated", "notice.undated", Label.UNCERTAIN, count=undated))

    gaps = built[SectionKey.GAPS]
    # A section that is empty only because its items await review must not read as "none found"
    # (or, for allergies, as "not documented"). Same counts as the review notices above.
    awaiting = {FACT_SECTION.get(t, SectionKey.EVENTS) for t, n in review_by_type.items() if n}
    for key in (SectionKey.MEDICATIONS, SectionKey.ALLERGIES, SectionKey.EVENTS, SectionKey.LABS):
        if key in request.sections and not built[key]:
            if key in awaiting:
                gaps.append(
                    _notice(f"gap:{key}", "gap.awaiting_review", Label.UNAVAILABLE, what=WHAT[key])
                )
            elif key == SectionKey.ALLERGIES:
                gaps.append(_notice("gap:allergies", "gap.allergy_unknown", Label.UNAVAILABLE))
            else:
                gaps.append(_notice(f"gap:{key}", "gap.none", Label.UNAVAILABLE, what=WHAT[key]))
    built[SectionKey.QUESTIONS] = question_lines(
        request, facts, conflicts, by_id, review_total, unknown_identity
    )

    selected = set(request.sections) | set(ALWAYS_SECTIONS)
    # Excluding a medication fact also removes the status question that names it (that question
    # cites only this fact). The stored exclusions stay exactly what the reviewer chose.
    effective = exclusions | {
        f"question:med_status:{key.removeprefix('fact:')}"
        for key in exclusions
        if key.startswith("fact:")
    }
    sections = []
    for key in SECTION_ORDER:
        if key not in selected:
            continue
        kept = [line for line in built[key] if not (line.excludable and line.key in effective)]
        excluded = len(built[key]) - len(kept)
        if excluded:
            kept.append(
                _notice(f"excluded:{key}", "notice.excluded", Label.DERIVED, count=excluded)
            )
        sections.append(Section(key=key, lines=tuple(kept), excluded=excluded))
    return Draft(
        request=request, sections=tuple(sections), exclusions=exclusions, versions=versions
    )


def excludable_keys(
    snapshot: EvidenceSnapshot, request: PrepRequest, versions: dict[str, str]
) -> frozenset[str]:
    """Every key a reviewer may exclude: the excludable lines of the unexcluded draft."""
    draft = build_draft(snapshot, request, frozenset(), versions)
    return frozenset(line.key for line in draft.lines() if line.excludable)


def fact_inclusion(
    snapshot: EvidenceSnapshot, request: PrepRequest, exclusions: frozenset[str]
) -> dict[str, bool]:
    """In-scope fact id -> included? (A fact is excluded when its own line key is excluded.)"""
    return {f.id: fact_key(f.id) not in exclusions for f in in_scope_facts(snapshot, request)}


__all__ = [
    "CLINICAL",
    "build_draft",
    "excludable_keys",
    "fact_inclusion",
    "in_scope_conflicts",
    "in_scope_documents",
    "in_scope_facts",
]
