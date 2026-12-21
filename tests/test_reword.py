"""Wording-only rewording by a local model (Phase 9 C1; PHASE_9_PLAN §5.4). Fake providers only.

What is checked: protected items are masked and restored; changed, missing, repeated, reordered or
invented markers fall back; each listed meaning category (negation, certainty, qualification,
clinical direction) rejects added, removed, replaced and moved terms with every marker intact,
and passes unchanged wording; provider errors fall back; nothing is sent when there is nothing to
reword; the model never sees values, names, dates or document text. One test records a meaning
change the rules do NOT detect, so the limit stays visible.
"""

import datetime as dt
import json
import re

import pytest

from app.answering.compose import COMPOSER_VERSION, compose_answer
from app.answering.model import EvidenceItem, Intent, Route, RoutePlan, SourceKind
from app.answering.reword import (
    MaskedClaim,
    RewordingGenerator,
    check_rewording,
    mask_claim,
    protected_phrases,
    restore,
)
from app.llm.mock import ScriptedProvider
from app.llm.provider import LlmError

PLAN = RoutePlan(route=Route.STRUCTURED_FACTS, intent=Intent.LATEST, analytes=("HbA1c",))
ITEM = EvidenceItem(
    source_id="F1", kind=SourceKind.FACT, document_id="doc", page_number=1,
    excerpt="HbA1c\t6.2\t%\t4.0 - 5.6", filename="fictional-lab.pdf", analyte="HbA1c",
    value="6.2", unit="%", value_raw="6.2", unit_raw="%", ref_range_raw="4.0 - 5.6",
    effective_date=dt.date(2022, 9, 13), date_precision="day", identity_check="match",
    review_status="validated", value_source="machine", fact_id="f",
)  # fmt: skip
EXTRACTIVE = compose_answer(PLAN, [ITEM])
REJECTED_TEXT = "ZZ-REJECTED-WORDING"


def rewording(transform=lambda s: s, **kwargs) -> ScriptedProvider:
    """A fake local model that applies ``transform`` to each masked statement."""

    def script(request):
        statements = json.loads(request.user)["statements"]
        return json.dumps({"claims": [transform(s) for s in statements]})

    return ScriptedProvider(script, **kwargs)


def generate(provider, items=(ITEM,)):
    return RewordingGenerator(provider).generate("q?", PLAN, list(items), missing=(), terms=())


# --- masking --------------------------------------------------------------------------------------


def test_every_protected_item_is_masked_and_restored_exactly() -> None:
    text = EXTRACTIVE.claims[0].text
    masked = mask_claim(text, protected_phrases([ITEM]))
    assert masked is not None
    for protected in ("HbA1c", "6.2", "%", "2022-09-13", "auto-checked, not verified"):
        assert protected in text and protected not in masked.text
    assert not re.search(r"\d", re.sub(r"\[\[\d+\]\]", "", masked.text))
    assert restore(masked.text, masked.items) == text


def test_quoted_text_and_file_names_are_masked_whole() -> None:
    text = 'Page 1 of fictional-lab.pdf: "HbA1c 6.2 % (high)"'
    masked = mask_claim(text, protected_phrases([ITEM]))
    assert masked is not None
    assert masked.text == "Page [[1]] of [[2]]: [[3]]"
    assert masked.items == ("1", "fictional-lab.pdf", '"HbA1c 6.2 % (high)"')


def test_text_that_already_contains_a_marker_is_not_reworded() -> None:
    assert mask_claim("Value [[1]] stored", ()) is None


# --- marker checks --------------------------------------------------------------------------------

ORIGINAL = MaskedClaim("[[1]]: [[2]] on [[3]].", ("HbA1c", "6.2 %", "2022-09-13"))


@pytest.mark.parametrize(
    ("new", "reason"),
    [
        ("[[1]]: [[2]].", "markers_changed"),  # missing
        ("[[1]]: [[2]] [[2]] on [[3]].", "markers_changed"),  # repeated
        ("[[2]]: [[1]] on [[3]].", "markers_changed"),  # reordered
        ("[[1]]: [[2]] on [[3]] [[4]].", "markers_changed"),  # invented
        ("[[1]]: [[2]] on [[ 3]].", "markers_changed"),  # changed
        ("[[1]]: [[2]] on [[3]], twice 2.", "new_number"),
        ('[[1]]: [[2]] on [[3]], "as printed".', "new_quote"),
        ("[[1]]: [[2]] on [[3]]; you should see a doctor.", "prohibited_term"),
        ("", "invalid_output"),
        (7, "invalid_output"),
    ],
)
def test_marker_and_content_violations_are_rejected(new, reason) -> None:
    assert check_rewording([ORIGINAL], [new]) == reason


def test_a_changed_number_of_claims_is_rejected() -> None:
    assert check_rewording([ORIGINAL], []) == "claim_count_changed"
    assert check_rewording([ORIGINAL], [ORIGINAL.text, ORIGINAL.text]) == "claim_count_changed"


# --- meaning checks: one group per category, every marker intact ---------------------------------

MEANING_CASES = {
    "negation": (
        "There is no record of [[1]] on [[2]].",
        {
            "removed": "There is a record of [[1]] on [[2]].",
            "added": "There is no record of [[1]], not on [[2]].",
            "replaced": "There is never a record of [[1]] on [[2]].",
            "moved": "There is a record of [[1]], but no record on [[2]].",
        },
        "No record of [[1]] exists on [[2]].",
    ),
    "certainty": (
        "[[1]] is suspected on [[2]].",
        {
            "removed": "[[1]] is on [[2]].",
            "added": "[[1]] is possibly suspected on [[2]].",
            "replaced": "[[1]] is confirmed on [[2]].",
            "moved": "[[1]] is on [[2]], suspected.",
        },
        "[[1]] was suspected on [[2]].",
    ),
    "qualification": (
        "At least [[1]] results are stored for [[2]].",
        {
            "removed": "[[1]] results are stored for [[2]].",
            "added": "At least [[1]] results are only stored for [[2]].",
            "replaced": "About [[1]] results are stored for [[2]].",
            "moved": "[[1]] results are stored for at least [[2]].",
        },
        "At least [[1]] results have been stored for [[2]].",
    ),
    "direction": (
        "[[1]] increased from [[2]] to [[3]].",
        {
            "removed": "[[1]] went from [[2]] to [[3]].",
            "added": "[[1]] increased from [[2]] up to [[3]].",
            "replaced": "[[1]] decreased from [[2]] to [[3]].",
            "moved": "[[1]] from [[2]] increased to [[3]].",
        },
        "[[1]] increased, going from [[2]] to [[3]].",
    ),
}


@pytest.mark.parametrize(
    ("category", "change"),
    [(c, k) for c in MEANING_CASES for k in ("removed", "added", "replaced", "moved")],
)
def test_a_listed_meaning_term_change_is_rejected_with_every_marker_intact(category, change):
    original_text, changes, _ = MEANING_CASES[category]
    count = original_text.count("[[")
    original = MaskedClaim(original_text, tuple(f"item{n}" for n in range(1, count + 1)))
    assert check_rewording([original], [changes[change]]) == f"{category}_changed"


@pytest.mark.parametrize("category", list(MEANING_CASES))
def test_unchanged_meaning_terms_pass(category) -> None:
    original_text, _, harmless = MEANING_CASES[category]
    count = original_text.count("[[")
    original = MaskedClaim(original_text, tuple(f"item{n}" for n in range(1, count + 1)))
    assert check_rewording([original], [harmless]) is None


def test_known_limit_an_unlisted_meaning_change_is_not_detected() -> None:
    """Recorded limit (§5.4): "different" -> "identical" reverses the meaning, but neither word is
    listed, so the checks pass. Passing means "no listed change found", not "same meaning"."""
    original = MaskedClaim("[[1]] has different stored results [[2]].", ("HbA1c", "on 2022-09-13"))
    assert check_rewording([original], ["[[1]] has identical stored results [[2]]."]) is None


# --- the generator --------------------------------------------------------------------------------


def test_a_valid_rewording_keeps_citations_order_kind_and_status() -> None:
    provider = rewording(lambda s: "From the records: " + s)
    result = generate(provider)
    assert provider.calls == 1
    assert result.wording == "local_model" and result.fallback_reason is None
    assert result.fallback_draft == EXTRACTIVE
    assert result.draft is not None
    assert result.draft.status == EXTRACTIVE.status
    assert result.draft.missing == EXTRACTIVE.missing
    assert [(c.citations, c.kind) for c in result.draft.claims] == [
        (c.citations, c.kind) for c in EXTRACTIVE.claims
    ]
    assert result.draft.claims[0].text == "From the records: " + EXTRACTIVE.claims[0].text


def test_the_model_never_receives_values_names_dates_or_document_text() -> None:
    seen = []
    generate(rewording(lambda s: seen.append(s) or s))
    sent = " ".join(seen)
    for private in ("HbA1c", "6.2", "2022", "fictional-lab.pdf", ITEM.excerpt, "4.0 - 5.6"):
        assert private not in sent


@pytest.mark.parametrize(
    ("script", "reason"),
    [
        (lambda r: "not json", "invalid_output"),
        (lambda r: json.dumps({"claims": ["x"], "citations": ["F9"]}), "invalid_output"),
        (lambda r: json.dumps({"claims": [REJECTED_TEXT]}), "markers_changed"),
        (lambda r: (_ for _ in ()).throw(LlmError("x", kind="timeout")), "llm_timeout"),
        (lambda r: (_ for _ in ()).throw(LlmError("x", kind="bad_response")), "llm_bad_response"),
        (lambda r: (_ for _ in ()).throw(RuntimeError(REJECTED_TEXT)), "llm_unexpected_error"),
    ],
)
def test_any_failure_falls_back_to_the_unchanged_extractive_answer(script, reason) -> None:
    result = generate(ScriptedProvider(script))
    assert result.wording == "fallback" and result.fallback_reason == reason
    assert result.draft == EXTRACTIVE
    assert (result.generator, result.version) == ("extractive", COMPOSER_VERSION)
    assert REJECTED_TEXT not in repr(result)


def test_nothing_to_reword_means_no_model_call() -> None:
    provider = rewording()
    result = generate(provider, items=())
    assert provider.calls == 0 and result.wording == ""
    assert result.draft is not None and result.draft.status == "insufficient_evidence"


class SwitchableProvider(ScriptedProvider):
    local: bool = True

    @property
    def is_local(self) -> bool:
        return self.local


def test_a_non_local_provider_is_refused_at_construction_and_before_each_call() -> None:
    external = SwitchableProvider(lambda r: "{}")
    external.local = False
    with pytest.raises(LlmError) as caught:
        RewordingGenerator(external)
    assert caught.value.kind == "external_not_allowed"

    later = SwitchableProvider(lambda r: "{}")
    generator = RewordingGenerator(later)
    later.local = False  # became non-local after construction
    result = generator.generate("q?", PLAN, [ITEM], missing=(), terms=())
    assert later.calls == 0
    assert result.fallback_reason == "external_not_allowed" and result.draft == EXTRACTIVE
