"""Wording-only rewording of the extractive answer by a local model (Phase 9 C1, PHASE_9_PLAN §5.4).

Order of work:
1. The extractive composer builds the whole answer: claims, order, citations, kind and status.
2. Every protected item in each claim (test names, values, comparators, units, dates, page
   numbers, file names, quoted text, review and identity labels) is replaced by a numbered marker
   such as ``[[1]]``. The model never receives raw document text.
3. The model returns only reworded claim texts: ``{"claims": ["...", ...]}``. Its output has no
   field for citations, evidence or status.
4. Code checks each reworded claim (``check_rewording``), restores the protected items and keeps
   the extractive citations, order, kind and status. The copilot's citation validator then runs
   on the result and stays authoritative.
5. Any failure discards the **whole** rewording; the extractive answer is used and labelled.
   Only a fixed reason code is recorded, never the model's text.

What the checks show, and what they do not: the protected items came back once each and in
order, no digits or quotation marks were added, no listed negation, certainty, qualification or
clinical-direction term was added, removed, replaced or moved relative to the markers, and no
listed advice or interpretation term was added. **That is not proof that the meaning is
unchanged.** The term lists are finite; unlisted words, sentence structure and implied meaning can
still change a claim without being detected (``tests/test_reword.py`` records such a case).
Human-labelled review is still required before the option is recommended (C5).
"""

import dataclasses
import json
import re
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from pydantic import ValidationError

from app.answering.generate import ExtractiveGenerator, Generation
from app.answering.model import DraftClaim, EvidenceItem, RoutePlan
from app.llm.provider import LlmError, LlmProvider, LlmRequest

REWORD_VERSION = "reword-1"

_MARKER_RE = re.compile(r"\[\[(\d+)\]\]")
_QUOTED_RE = re.compile(r'"[^"\n]*"|“[^”\n]*”')
# A number with any comparator or sign in front, and dates such as 2026-03-02 or 03/02/2026.
_NUMBER_RE = re.compile(r"[<>≤≥±+\-−]*\d(?:[\d.,:/\-]*\d)?")

# Fixed labels written by app.answering.compose (review, identity and date-precision labels).
PROTECTED_LABELS = (
    "corrected by a reviewer",
    "verified by a reviewer",
    "auto-checked, not verified",
    "identity not confirmed",
    "another record disagrees",
    "with no date in the report",
    "month only",
    "year only",
    "awaiting review",
    "not verified",
    "unverified",
    "corrected",
    "OCR",
)
_MONTHS = (
    "January", "February", "March", "April", "May", "June", "July", "August", "September",
    "October", "November", "December",
)  # fmt: skip

# Meaning checks (§5.4). A listed term that is added, removed, replaced or moved relative to the
# markers rejects the rewording. A harmless synonym may also be rejected: the safe direction.
MEANING_TERMS: dict[str, tuple[str, ...]] = {
    "negation": (
        "not", "no", "never", "without", "denies", "denied", "none", "neither", "nor",
        "absent", "nothing", "nobody",
    ),
    "certainty": (
        "may", "might", "could", "possible", "possibly", "probable", "probably", "likely",
        "unlikely", "suspected", "suspect", "confirmed", "unconfirmed", "unclear", "uncertain",
        "certain", "certainly", "definitely", "apparently", "appears", "seems",
    ),
    "qualification": (
        "only", "at least", "at most", "about", "approximately", "around", "roughly", "some",
        "all", "every", "each", "except", "more than", "less than", "over", "under", "nearly",
        "almost", "just", "both", "either", "most", "few", "several",
    ),
    "direction": (
        "higher", "lower", "increased", "decreased", "increase", "decrease", "increasing",
        "decreasing", "rose", "risen", "rising", "fell", "fallen", "falling", "up", "down",
        "started", "stopped", "start", "stop", "before", "after", "positive", "negative",
        "above", "below", "high", "low", "elevated", "reduced", "improved", "worsened", "better",
        "worse", "previous", "latest", "earlier", "later", "minus", "plus",
    ),
}  # fmt: skip
# Advice or interpretation the model must not introduce (rejected if it appears more often).
PROHIBITED_TERMS = (
    "should", "must", "recommend", "recommended", "advise", "advice", "diagnosis", "diagnosed",
    "diagnose", "treatment", "treat", "prescribe", "medication", "dose", "normal", "abnormal",
    "healthy", "unhealthy", "dangerous", "risk", "worrying", "concerning", "consult", "doctor",
)  # fmt: skip


def _term_pattern(terms: Iterable[str]) -> re.Pattern[str]:
    ordered = sorted(set(terms), key=len, reverse=True)  # longest first: "at least" before "at"
    alternation = "|".join(re.escape(t).replace(r"\ ", r"\s+") for t in ordered)
    return re.compile(rf"(?<![\w-])(?:{alternation})(?![\w-])")


_PATTERNS = {name: _term_pattern(terms) for name, terms in MEANING_TERMS.items()}
_PROHIBITED = _term_pattern(PROHIBITED_TERMS)


@dataclass(frozen=True)
class MaskedClaim:
    text: str  # the claim with markers [[1]], [[2]], ... in place of the protected items
    items: tuple[str, ...]  # the protected items, in marker order


def protected_phrases(items: Sequence[EvidenceItem]) -> tuple[str, ...]:
    """Names, values, units and file names of the evidence, plus the composer's fixed labels."""
    phrases: set[str] = set(PROTECTED_LABELS) | set(_MONTHS)
    for item in items:
        for value in (
            item.analyte, item.value, item.value_raw, item.unit, item.unit_raw, item.comparator,
            item.qualitative, item.ref_range_raw, item.filename,
        ):  # fmt: skip
            if value and value.strip():
                phrases.add(value.strip())
    return tuple(phrases)


def mask_claim(text: str, phrases: Iterable[str]) -> MaskedClaim | None:
    """Replace every protected item with a marker. None if the text already contains a marker."""
    if "[[" in text or "]]" in text:
        return None
    spans: list[tuple[int, int]] = []

    def add(start: int, end: int) -> None:
        if start < end and not any(start < e and s < end for s, e in spans):
            spans.append((start, end))

    for match in _QUOTED_RE.finditer(text):
        add(*match.span())
    for phrase in sorted(set(phrases), key=len, reverse=True):
        pattern = r"(?<!\w)" + re.escape(phrase) + r"(?!\w)"
        for match in re.finditer(pattern, text, flags=re.IGNORECASE):
            add(*match.span())
    for match in _NUMBER_RE.finditer(text):
        add(*match.span())
    spans.sort()
    parts, items, cursor = [], [], 0
    for number, (start, end) in enumerate(spans, start=1):
        parts.append(text[cursor:start])
        parts.append(f"[[{number}]]")
        items.append(text[start:end])
        cursor = end
    parts.append(text[cursor:])
    return MaskedClaim("".join(parts), tuple(items))


def restore(reworded: str, items: Sequence[str]) -> str:
    return _MARKER_RE.sub(lambda m: items[int(m.group(1)) - 1], reworded)


def _normalise(text: str) -> str:
    lowered = text.lower().replace("’", "'")
    return lowered.replace("cannot", "can not").replace("n't", " not")


def _positions(text: str, pattern: re.Pattern[str]) -> list[tuple[int, str]]:
    """Each listed term as (number of markers before it, term): its position relative to markers."""
    text = _normalise(text)
    return [
        (len(_MARKER_RE.findall(text, 0, m.start())), re.sub(r"\s+", " ", m.group(0)))
        for m in pattern.finditer(text)
    ]


def check_rewording(masked: Sequence[MaskedClaim], reworded: Sequence[object]) -> str | None:
    """None if every reworded claim passes; otherwise a fixed reason code (never model text)."""
    if len(reworded) != len(masked):
        return "claim_count_changed"
    for original, new in zip(masked, reworded, strict=True):
        if not isinstance(new, str) or not new.strip():
            return "invalid_output"
        expected = [str(n) for n in range(1, len(original.items) + 1)]
        if _MARKER_RE.findall(new) != expected:
            return "markers_changed"
        rest = _MARKER_RE.sub(" ", new)
        if "[[" in rest or "]]" in rest:
            return "markers_changed"
        if any(ch.isdigit() for ch in rest):
            return "new_number"
        if any(q in rest for q in ('"', "“", "”")):
            return "new_quote"
        for category, pattern in _PATTERNS.items():
            if _positions(new, pattern) != _positions(original.text, pattern):
                return f"{category}_changed"
        before = Counter(t for _, t in _positions(original.text, _PROHIBITED))
        after = Counter(t for _, t in _positions(new, _PROHIBITED))
        if after - before:
            return "prohibited_term"
    return None


SYSTEM_PROMPT = (
    "You reword short statements taken from a patient's own medical records into plain, clear "
    "English. Rules:\n"
    "- Each statement contains markers such as [[1]]. Copy every marker exactly, once each, in "
    "the same order. Never change, add or remove a marker.\n"
    "- Do not add numbers, dates, names, quotation marks, facts, advice, diagnoses or "
    "interpretations.\n"
    "- Do not add, remove or change negations (not, no, never), uncertainty (may, suspected, "
    "confirmed), qualifiers (only, at least, about, all) or directions (higher, lower, before, "
    "after, increased, decreased, previous, latest).\n"
    "- If a statement cannot be made clearer, return it unchanged.\n"
    'Return only a JSON object {"claims": ["...", "..."]} with one string per input statement, '
    "in the same order."
)
REWORD_SCHEMA = {
    "type": "object",
    "properties": {"claims": {"type": "array", "items": {"type": "string"}}},
    "required": ["claims"],
    "additionalProperties": False,
}
_FENCE = re.compile(r"^\s*```(?:json)?\s*(.*?)\s*```\s*$", re.DOTALL)


def build_user_prompt(masked: Sequence[MaskedClaim]) -> str:
    return json.dumps({"statements": [m.text for m in masked]}, ensure_ascii=False)


def parse_reworded(text: str) -> list[object] | None:
    """The reply's claim list, or None. Only ``{"claims": [...]}`` is accepted."""
    match = _FENCE.match(text)
    try:
        data = json.loads(match.group(1) if match else text)
    except (ValueError, TypeError):
        return None
    if not isinstance(data, dict) or set(data) != {"claims"}:
        return None
    if not isinstance(data["claims"], list):
        return None
    return data["claims"]


class RewordingGenerator:
    """The extractive answer, with its claim texts reworded by a local model when every check
    passes. Refuses a non-local provider at construction and again before every call."""

    def __init__(self, provider: LlmProvider, *, max_output_tokens: int = 800) -> None:
        if not provider.is_local:
            raise LlmError("External LLM providers are unavailable", kind="external_not_allowed")
        self.provider = provider
        self.max_output_tokens = max_output_tokens

    @property
    def label(self) -> str:
        return f"llm-wording:{self.provider.name}:{self.provider.model}"

    def generate(
        self,
        question: str,
        plan: RoutePlan,
        items: Sequence[EvidenceItem],
        *,
        missing: Sequence[str],
        terms: Sequence[str],
    ) -> Generation:
        base = ExtractiveGenerator().generate(question, plan, items, missing=missing, terms=terms)
        draft = base.draft
        if draft is None or draft.status == "insufficient_evidence" or not draft.claims:
            return base  # nothing to reword: no model call

        def fallback(reason: str) -> Generation:
            return dataclasses.replace(base, wording="fallback", fallback_reason=reason)

        if not self.provider.is_local:
            return fallback("external_not_allowed")
        phrases = protected_phrases(items)
        masked = [mask_claim(claim.text, phrases) for claim in draft.claims]
        if any(m is None for m in masked):
            return fallback("marker_in_source")
        masked_claims = [m for m in masked if m is not None]
        request = LlmRequest(
            system=SYSTEM_PROMPT,
            user=build_user_prompt(masked_claims),
            json_schema=REWORD_SCHEMA,
            schema_name="reworded",
            max_output_tokens=self.max_output_tokens,
        )
        try:
            response = self.provider.complete(request)
        except LlmError as exc:
            return fallback(f"llm_{exc.kind}")
        except Exception:  # noqa: BLE001 (any provider fault falls back; no message is kept)
            return fallback("llm_unexpected_error")
        reworded = parse_reworded(response.text)
        if reworded is None:
            return fallback("invalid_output")
        reason = check_rewording(masked_claims, reworded)
        if reason is not None:
            return fallback(reason)
        try:
            claims = tuple(
                DraftClaim.model_validate({**claim.model_dump(), "text": restore(new, m.items)})
                for claim, new, m in zip(draft.claims, reworded, masked_claims, strict=True)
                if isinstance(new, str)
            )
        except ValidationError:
            return fallback("invalid_output")
        return Generation(
            draft.model_copy(update={"claims": claims}),
            self.label,
            REWORD_VERSION,
            input_tokens=response.input_tokens,
            output_tokens=response.output_tokens,
            latency_ms=response.latency_ms,
            wording="local_model",
            fallback_draft=draft,
        )
