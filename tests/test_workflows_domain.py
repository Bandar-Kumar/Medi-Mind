"""Pure tests of the Phase 7 workflow domain (docs/PHASE_7_PLAN.md §7.5, §7.6, §8, §14).

No database, no Streamlit. All data is fictional.
"""

import dataclasses
import datetime as dt
import string
import uuid
from decimal import Decimal

import pytest
from markdown_it import MarkdownIt

from app.answering.guardrails import prohibited_output
from app.workflows import compose, fingerprint, render_md, templates, transitions
from app.workflows.contracts import (
    ExclusionRevision,
    PrepRequest,
    SectionKey,
)
from app.workflows.evidence import (
    CLINICAL,
    LAB,
    EvidenceConflict,
    EvidenceDocument,
    EvidenceFact,
    EvidenceSnapshot,
)
from app.workflows.evidence_state import evaluate
from app.workflows.reasons import EvidenceState, RunStatus, WorkflowError
from app.workflows.validate import validate_draft
from app.workflows.versions import code_versions

DOC_A, DOC_B, DOC_C = (str(uuid.UUID(int=i)) for i in (1, 2, 3))
D1, D2, D3 = dt.date(2024, 1, 10), dt.date(2024, 3, 15), dt.date(2024, 6, 1)
VERSIONS = code_versions("ref-test")


def _doc(doc_id, kind, day, *, identity="match", name=None):
    return EvidenceDocument(
        id=doc_id, doc_type="other", clinical_doc_type=kind, document_date=day,
        date_precision="day", identity_check=identity, name=name or f"{kind}-{doc_id[-1]}.pdf",
    )  # fmt: skip


class Pages:
    """Builds page texts so every excerpt is an exact slice of its stored page."""

    def __init__(self) -> None:
        self.texts: dict[tuple[str, int], str] = {}

    def place(self, doc: str, excerpt: str) -> tuple[int, int]:
        text = self.texts.get((doc, 1), "Header line\n")
        start = len(text)
        self.texts[(doc, 1)] = text + excerpt + "\n"
        return start, start + len(excerpt)


def _fact(pages, fid, doc, fact_type, excerpt, values, *, day=D1, status="validated",
          subject="patient", identity="match", source=CLINICAL, decisions=()):  # fmt: skip
    start, end = pages.place(doc, excerpt)
    return EvidenceFact(
        id=fid, source=source, fact_type=fact_type, document_id=doc, page_number=1,
        char_start=start, char_end=end, excerpt=excerpt, review_status=status,
        subject=subject, date=day, date_precision="day" if day else None,
        date_source="document" if day else None, values=values, identity_check=identity,
        decision_ids=tuple(decisions),
    )  # fmt: skip


def _med(name, strength="500", per_day=2, context="prescribed"):
    return {"name_raw": name, "name_norm": name.lower(), "strength_value": Decimal(strength),
            "strength_unit": "mg", "frequency_per_day": per_day, "as_needed": False,
            "dosage_form": "tablet", "route_norm": None, "mention_context": context}  # fmt: skip


def snapshot(**overrides) -> EvidenceSnapshot:
    pages = Pages()
    facts = [
        _fact(pages, "m1", DOC_A, "medication", "Tab. Fictomol 500 mg BD", _med("Fictomol")),
        _fact(pages, "m2", DOC_B, "medication", "Tab. Fictomol 250 mg BD",
              _med("Fictomol", "250"), day=D2),
        _fact(pages, "m3", DOC_B, "medication", "Tab. Mockcillin stopped",
              _med("Mockcillin", context="discontinued"), day=D2),
        _fact(pages, "m4", DOC_B, "medication", "Tab. Zorbaxin ??", _med("Zorbaxin"),
              day=D2, status="needs_review"),
        _fact(pages, "e1", DOC_B, "event", "Admitted 15/03/2024",
              {"event_type": "admission", "event_context": "encounter",
               "description_raw": "Admitted"}, day=D2),
        _fact(pages, "e2", DOC_B, "event", "Father - asthma",
              {"event_type": "diagnosis_documented", "event_context": "history",
               "description_raw": "asthma"}, subject="family"),
        _fact(pages, "l1", DOC_C, "observation", "HbA1c 6.1 %",
              {"analyte_name": "HbA1c", "value": Decimal("6.1"), "unit": "%",
               "ref_low": Decimal("4.0"), "ref_high": Decimal("5.6"),
               "range_comparison": "above"}, day=D3, source=LAB),
    ]  # fmt: skip
    data = {
        "patient_id": str(uuid.UUID(int=99)),
        "documents": (
            _doc(DOC_A, "prescription", D1),
            _doc(DOC_B, "discharge_summary", D2),
            _doc(DOC_C, None, D3),
        ),
        "facts": tuple(facts),
        "conflicts": (),
        "page_texts": dict(pages.texts),
        "lab_needs_review": 1,
        "mismatch_documents": 0,
        "reference_data_version": "ref-test",
    }
    data.update(overrides)
    return EvidenceSnapshot(**data)


def draft_of(snap, request=None, exclusions=frozenset()):
    return compose.build_draft(snap, request or PrepRequest(), frozenset(exclusions), VERSIONS)


def F(snap, request=None, exclusions=frozenset()):  # noqa: N802
    return fingerprint.evidence_hashes(
        snap, request or PrepRequest(), frozenset(exclusions), VERSIONS
    )["evidence_fingerprint"]


def replace_fact(snap, fact_id, **changes):
    facts = tuple(dataclasses.replace(f, **changes) if f.id == fact_id else f for f in snap.facts)
    return dataclasses.replace(snap, facts=facts)


def texts(draft, snap):
    return [templates.render_line(line, snap.names()) for line in draft.lines()]


# --- canonical serialization ----------------------------------------------------------------------


def test_canonical_json_is_deterministic_exact_and_refuses_floats() -> None:
    a = fingerprint.canonical({"b": Decimal("5.00"), "a": {3, 1, 2}, "d": D1})
    b = fingerprint.canonical({"d": D1, "a": {2, 3, 1}, "b": Decimal("5.00")})
    assert a == b == b'{"a":[1,2,3],"b":"5.00","d":"2024-01-10"}'
    assert fingerprint.canonical(Decimal("5.0")) != fingerprint.canonical(Decimal("5.00"))
    with pytest.raises(TypeError):
        fingerprint.canonical({"x": 1.5})


# --- determinism and D29 hash semantics -----------------------------------------------------------


def test_the_same_evidence_always_gives_the_same_draft_hash_and_fingerprint() -> None:
    snap = snapshot()
    assert fingerprint.draft_hash(draft_of(snap)) == fingerprint.draft_hash(draft_of(snapshot()))
    assert F(snap) == F(snapshot())


@pytest.mark.parametrize(
    "changes",
    [
        {"values": _med("Fictomol", "750")},
        {"review_status": "verified"},
        {"review_status": "needs_review"},
        {"decision_ids": ("d-1",)},
        {"date": D3},
        {"identity_check": "unknown"},
        {"char_start": 13},
    ],
)
def test_every_material_change_to_an_included_fact_changes_F(changes) -> None:
    assert F(replace_fact(snapshot(), "m1", **changes)) != F(snapshot())


def test_a_change_to_page_text_or_excerpt_bytes_changes_F() -> None:
    snap = snapshot()
    page = dict(snap.page_texts)
    page[(DOC_A, 1)] = page[(DOC_A, 1)] + "appended"
    assert F(dataclasses.replace(snap, page_texts=page)) != F(snap)
    assert F(replace_fact(snap, "m1", excerpt="Tab. Fictomol 500 mg TDS")) != F(snap)


def test_excluded_evidence_is_fingerprinted_and_a_change_to_it_is_detected() -> None:
    excluded = {"fact:m1"}
    base = snapshot()
    assert F(base, exclusions=excluded) != F(base)  # the inclusion flag is part of F
    changed = replace_fact(base, "m1", values=_med("Fictomol", "750"))
    assert F(changed, exclusions=excluded) != F(base, exclusions=excluded)
    hashes = fingerprint.evidence_hashes(base, PrepRequest(), frozenset(excluded), VERSIONS)
    changed_hashes = fingerprint.evidence_hashes(
        changed, PrepRequest(), frozenset(excluded), VERSIONS
    )
    assert hashes["included_fp"] == changed_hashes["included_fp"]
    assert hashes["excluded_fp"] != changed_hashes["excluded_fp"]
    assert "medications" in fingerprint.changed_sections(
        hashes["section_hashes"], changed_hashes["section_hashes"]
    )


def test_out_of_scope_insertion_changes_neither_F_nor_the_draft_hash() -> None:
    request = PrepRequest(window_start=D1, window_end=D3)
    base = snapshot()
    pages = Pages()
    outside = _fact(pages, "x1", DOC_A, "medication", "Tab. Imaginol", _med("Imaginol"),
                    day=dt.date(2020, 1, 1))  # fmt: skip
    added = dataclasses.replace(base, facts=(*base.facts, outside))
    assert F(added, request) == F(base, request)
    assert fingerprint.draft_hash(draft_of(added, request)) == fingerprint.draft_hash(
        draft_of(base, request)
    )


def test_a_rename_changes_body_and_content_hashes_but_not_F_or_draft_hash() -> None:
    base = snapshot()
    renamed_docs = tuple(
        dataclasses.replace(d, name="renamed.pdf") if d.id == DOC_A else d for d in base.documents
    )
    renamed = dataclasses.replace(base, documents=renamed_docs)
    assert F(renamed) == F(base)
    assert fingerprint.draft_hash(draft_of(renamed)) == fingerprint.draft_hash(draft_of(base))
    body_a = render_md.render_body(draft_of(base), base)
    body_b = render_md.render_body(draft_of(renamed), renamed)
    assert render_md.body_hash(body_a) != render_md.body_hash(body_b)


def test_two_exports_of_the_same_body_have_different_content_hashes() -> None:
    snap = snapshot()
    body = render_md.render_body(draft_of(snap), snap)
    at = dt.datetime(2026, 11, 19, 10, 0, tzinfo=dt.UTC)
    first = render_md.export_bytes(render_md.render_header(uuid.uuid4(), at, "export-md-1"), body)
    second = render_md.export_bytes(render_md.render_header(uuid.uuid4(), at, "export-md-1"), body)
    assert render_md.content_hash(first) != render_md.content_hash(second)
    assert render_md.body_hash(body) == render_md.body_hash(body)


# --- sections -----------------------------------------------------------------------------------


def test_medication_history_is_documentary_and_never_claims_current_or_stopped() -> None:
    snap = snapshot()
    draft = draft_of(snap)
    meds = draft.section(SectionKey.MEDICATIONS)
    templates_used = [line.template_id for line in meds.lines]
    assert templates_used == ["med.first", "med.changed", "med.discontinued"]
    rendered = " ".join(texts(draft, snap)).lower()
    for word in ("current", "currently", "taking", "should", "recommend"):
        assert word not in rendered
    assert "stopped" not in rendered  # only an explicit "discontinued" mention is reported


def test_needs_review_items_are_counted_never_shown_and_family_history_is_left_out() -> None:
    snap = snapshot()
    draft = draft_of(snap)
    keys = {line.key for line in draft.lines()}
    assert "fact:m4" not in keys and "fact:e2" not in keys
    review = draft.section(SectionKey.REVIEW)
    counts = {dict(line.params)["what"]: dict(line.params)["count"] for line in review.lines
              if line.template_id == "review.count"}  # fmt: skip
    assert counts == {"medication item(s)": "1", "laboratory result(s)": "1"}


def test_unknown_allergy_status_is_unavailable_never_none() -> None:
    snap = snapshot()
    draft = draft_of(snap)
    gaps = [line.template_id for line in draft.section(SectionKey.GAPS).lines]
    assert "gap.allergy_unknown" in gaps
    questions = [line.template_id for line in draft.section(SectionKey.QUESTIONS).lines]
    assert "q.allergy_unknown" in questions


def test_conflicts_are_listed_with_both_sources_and_a_question() -> None:
    conflict = EvidenceConflict(
        key="clinical:x", source=CLINICAL, conflict_type="medication_same_date_mismatch",
        fact_ids=("m1", "m2"), differing_fields=("strength_value",),
    )  # fmt: skip
    snap = snapshot(conflicts=(conflict,))
    draft = draft_of(snap)
    (line,) = draft.section(SectionKey.CONFLICTS).lines
    assert {c.fact_id for c in line.citations} == {"m1", "m2"}
    assert any(q.template_id == "q.conflict" for q in draft.section(SectionKey.QUESTIONS).lines)


def test_unconfirmed_identity_is_labelled_on_every_line() -> None:
    snap = replace_fact(snapshot(), "m1", identity_check="unknown")
    draft = draft_of(snap)
    (line,) = [x for x in draft.lines() if x.key == "fact:m1"]
    assert not line.identity_confirmed
    assert templates.render_line(line, snap.names()).endswith(templates.IDENTITY_SUFFIX)


def test_exclusions_remove_lines_keep_a_visible_count_and_never_touch_notices() -> None:
    snap = snapshot()
    excludable = compose.excludable_keys(snap, PrepRequest(), VERSIONS)
    assert "fact:m1" in excludable
    assert not any(k.startswith("notice:") for k in excludable)
    draft = draft_of(snap, exclusions={"fact:m1"})
    meds = draft.section(SectionKey.MEDICATIONS)
    assert meds.excluded == 1
    assert "fact:m1" not in {line.key for line in meds.lines}
    assert meds.lines[-1].template_id == "notice.excluded"


def test_exclusion_revision_algebra() -> None:
    ok = ExclusionRevision(from_round=0, previous=frozenset({"a"}), resulting_set=frozenset({"b"}),
                           added=frozenset({"b"}), removed=frozenset({"a"}))  # fmt: skip
    assert ok.resulting_set == {"b"}
    e, a = frozenset(), frozenset({"a"})
    bad = [
        {"previous": e, "resulting_set": e, "added": e, "removed": e},  # no change
        {"previous": e, "resulting_set": a, "added": a, "removed": a},  # overlap
        {"previous": e, "resulting_set": e, "added": e, "removed": a},  # restore unexcluded
        {"previous": e, "resulting_set": e, "added": a, "removed": e},  # wrong result
    ]
    for kwargs in bad:
        with pytest.raises(ValueError):
            ExclusionRevision(from_round=0, **kwargs)


def test_request_is_controlled() -> None:
    with pytest.raises(ValueError):
        PrepRequest(window_start=D3, window_end=D1)
    with pytest.raises(ValueError):
        PrepRequest(sections=frozenset({"documents"}))
    with pytest.raises(ValueError):
        PrepRequest(topic="free text")  # type: ignore[call-arg]


# --- validation ---------------------------------------------------------------------------------


def test_a_clean_draft_validates() -> None:
    snap = snapshot()
    assert validate_draft(draft_of(snap), snap) == ()


def test_an_excerpt_that_is_not_an_exact_slice_of_the_original_page_is_refused() -> None:
    snap = snapshot()
    draft = draft_of(snap)
    page = dict(snap.page_texts)
    page[(DOC_A, 1)] = page[(DOC_A, 1)].replace("Fictomol 500", "Fictomol 900")
    assert "excerpt_mismatch" in validate_draft(draft, dataclasses.replace(snap, page_texts=page))
    missing = dataclasses.replace(snap, page_texts={})
    assert "source_missing" in validate_draft(draft, missing)


def test_a_missing_identity_label_is_refused() -> None:
    snap = snapshot()
    draft = draft_of(snap)
    unconfirmed = replace_fact(snap, "m1", identity_check="unknown")
    assert "identity_label_missing" in validate_draft(draft, unconfirmed)


def test_every_template_passes_the_frozen_output_gate_and_avoids_forbidden_words() -> None:
    for template_id, template in templates.TEMPLATES.items():
        fields = [f for _, f, _, _ in string.Formatter().parse(template) if f]
        text = template.format(**{f: "X" for f in fields})
        assert not prohibited_output(text), template_id
        lowered = text.lower()
        for word in ("current", "should", "recommend", "diagnos is", "stopped", "normal"):
            assert word not in lowered, (template_id, word)


# --- state machine ------------------------------------------------------------------------------


def test_the_transition_table_is_exhaustive() -> None:
    for status in RunStatus:
        for action in transitions.Action:
            key = (status, action)
            if key in transitions.TRANSITIONS:
                assert transitions.next_status(status, action) == transitions.TRANSITIONS[key]
            else:
                with pytest.raises(WorkflowError):
                    transitions.next_status(status, action)


def test_closed_runs_refuse_every_action_with_run_closed() -> None:
    for status in (RunStatus.REJECTED, RunStatus.CANCELLED, RunStatus.FAILED, RunStatus.STALE):
        with pytest.raises(WorkflowError) as error:
            transitions.next_status(status, transitions.Action.APPROVE)
        assert error.value.kind == "run_closed"


# --- evidence state (§7.6) ------------------------------------------------------------------------


def _state(**kw):
    base = dict(
        mode="display", reference_versions=VERSIONS, current_versions=VERSIONS,
        reference_record_version=10, reference_fingerprint="f" * 64, consistent=True,
        current_record_version=10, current_fingerprint="f" * 64,
    )  # fmt: skip
    base.update(kw)
    return evaluate(**base)


def test_evidence_state_examples_a_to_f() -> None:
    other = {**VERSIONS, "templates": "templates-2"}
    # A: unrelated insert -> version up, F equal -> current
    assert _state(current_record_version=11, mode="locked").state == EvidenceState.CURRENT
    # B and C: included or excluded change -> F differs -> changed
    assert _state(current_record_version=11, current_fingerprint="0" * 64).state == "changed"
    # D: a referenced source is gone -> source_deleted (before changed)
    assert (
        _state(current_record_version=11, current_fingerprint="0" * 64, missing_sources=1).state
        == EvidenceState.SOURCE_DELETED
    )
    # E: template version changed -> version_changed (first rule)
    assert _state(current_versions=other, consistent=False).state == "version_changed"
    # F: no consistent snapshot -> undetermined
    assert _state(consistent=False, current_record_version=None).state == "undetermined"


def test_evidence_state_precedence_and_fast_path() -> None:
    assert _state(current_record_version=9).rule == "regressed"
    assert _state(current_fingerprint="0" * 64).rule == "fast_path"  # display only
    assert _state(current_fingerprint="0" * 64, mode="locked").state == "changed"


# --- export rendering safety ------------------------------------------------------------------

HOSTILE = [
    "[click](https://example.invalid/x)",
    "![pixel](https://example.invalid/p.png)",
    "<img src=x onerror=alert(1)>",
    "<script>alert(1)</script>",
    "https://example.invalid/autolink www.example.invalid",
    "``` closing fence\n# heading\n- list",
    "`code` and ```` runs",
    "**bold** _it_ :red[x] $x^2$",
    "zero​width‮control\x00",
]


def _tokens(markdown: str):
    # CommonMark core (autolinks included). GFM bare-URL linkify needs linkify-it-py, which is
    # not installed; bare URLs are inside code spans/fences anyway, where nothing is parsed.
    for token in MarkdownIt("commonmark").parse(markdown):
        yield token
        yield from token.children or ()


@pytest.mark.parametrize("hostile", HOSTILE)
def test_document_text_cannot_become_links_images_or_html_in_an_export(hostile) -> None:
    pages = Pages()
    fact = _fact(pages, "h1", DOC_A, "event", hostile,
                 {"event_type": "admission", "description_raw": hostile}, day=D1)  # fmt: skip
    snap = EvidenceSnapshot(
        patient_id="p", documents=(_doc(DOC_A, "discharge_summary", D1, name=hostile),),
        facts=(fact,), conflicts=(), page_texts=dict(pages.texts), reference_data_version="r",
    )  # fmt: skip
    body = render_md.render_body(draft_of(snap), snap)
    for token in _tokens(body):
        assert token.type not in ("link_open", "image", "html_inline", "html_block"), token.type
    # validation uses the ORIGINAL excerpt, never the escaped copy
    assert validate_draft(draft_of(snap), snap) == ()


def test_the_header_is_snapshot_wording_with_id_and_time_and_no_currency_claim() -> None:
    export_id = uuid.uuid4()
    header = render_md.render_header(
        export_id, dt.datetime(2026, 11, 19, 10, 0, tzinfo=dt.UTC), "export-md-1"
    )
    assert str(export_id) in header and "snapshot" in header.lower()
    assert "2026-11-19 10:00:00 UTC" in header
    for word in ("current", "latest", "up to date", "downloaded", "delivered"):
        assert word not in header.lower()
