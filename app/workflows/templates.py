"""Fixed line templates ``templates-3`` (docs/PHASE_7_PLAN.md §14, D10).

Every sentence MediMind writes in a summary comes from this table. Parameters are stored values
(names, strengths, dates, counts); they are wrapped by the caller (plain text for the UI, inline
code spans for Markdown export) so document text can never become formatting.

Wording rules (tested): no diagnosis, advice, interpretation or claim that a medicine is current;
"not listed" is never "stopped"; questions only point at documented gaps or conflicts.
The special placeholder ``{name}`` is the display name of the line's first document, resolved at
render time (names are display-only and never part of the draft hash).
"""

from collections.abc import Callable, Mapping
from typing import Final

from app.workflows.contracts import Line

TEMPLATES: Final[dict[str, str]] = {
    # documents and chronology
    "doc.item": "{kind}, dated {date}: {name}",
    "chrono.document": "{date}: {kind} ({name})",
    "chrono.event": "{date}: {event_type} documented",
    # medications (documentary history; never "current")
    "med.first": (
        "{medicine}: {strength}, {frequency}. First documented in the records considered for "
        "this summary on {date}"
    ),
    "med.repeated": "{medicine}: {strength}, {frequency}. Documented again {date}, unchanged",
    "med.changed": (
        "{medicine}: {strength}, {frequency}. Documented {date}; differs from the earlier "
        "record in: {fields}"
    ),
    "med.discontinued": "{medicine}: documented as discontinued {date}",
    "med.uncertain_match": "{medicine}: name not in the medicine list; matched by exact text only",
    # allergies
    "allergy.item": "{substance}: {status}{severity}. Documented {date}",
    "allergy.none_known": "No known allergies stated in a document dated {date}",
    # events
    "event.item": "{event_type}: {description}. Documented {date}",
    # labs
    "lab.item": "{analyte}: {value} {unit} on {date}; printed range {range} ({comparison})",
    # conflicts (never resolved)
    "conflict.clinical": "Records disagree ({conflict_type}) on: {fields}",
    "conflict.lab": "Results disagree for {analyte} on {date}",
    # notices (counts only)
    "review.count": "{count} {what} await review and are not included",
    "notice.identity": "{count} document(s) could not be confirmed as this patient's",
    "notice.mismatch": "{count} document(s) did not match this patient and were left out",
    "notice.undated": "{count} item(s) have no date",
    "notice.excluded": "{count} item(s) in this section were excluded by you",
    "gap.none": "No {what} found in the uploaded records for this period",
    "gap.awaiting_review": (
        "No reviewed {what} are included for this period; some items await review "
        "(see Awaiting review and other notices)"
    ),
    "gap.allergy_unknown": (
        "Allergy status is not documented in the uploaded records. This does not mean there "
        "are no allergies"
    ),
    # questions to discuss (derived from documented gaps and conflicts only)
    "q.conflict": (
        "Your records show different {fields} for {subject}. You may wish to ask your clinician "
        "which record is accurate"
    ),
    "q.allergy_unknown": (
        "No allergy status is documented. You may wish to confirm your allergy history with "
        "your clinician"
    ),
    "q.med_status": (
        "{medicine} was last documented in the records considered for this summary on {date}. "
        "You may wish to confirm its status with your clinician"
    ),
    "q.review": "{count} item(s) are awaiting your review and are not included in this summary",
    "q.identity": "{count} document(s) could not be confirmed as yours. You may wish to check them",
}

SECTION_TITLES: Final[dict[str, str]] = {
    "documents": "Documents",
    "chronology": "Chronology",
    "medications": "Medication history (as documented)",
    "allergies": "Allergies (as documented)",
    "events": "Documented diagnoses and events",
    "labs": "Laboratory results",
    "conflicts": "Unresolved conflicts",
    "review": "Awaiting review and other notices",
    "gaps": "Missing or unavailable information",
    "questions": "Questions you may wish to discuss",
}

IDENTITY_SUFFIX: Final = " [Identity not confirmed]"


def plain(value: str) -> str:
    return " ".join(value.split())


def render_line(line: Line, names: Mapping[str, str], wrap: Callable[[str], str] = plain) -> str:
    """The line's sentence with every parameter passed through ``wrap``."""
    template = TEMPLATES[line.template_id]
    params = {k: wrap(v) for k, v in line.params}
    if "{name}" in template:
        first = line.document_ids[0] if line.document_ids else ""
        params["name"] = wrap(names.get(first, "document"))
    text = template.format(**params)
    return text + ("" if line.identity_confirmed else IDENTITY_SUFFIX)
