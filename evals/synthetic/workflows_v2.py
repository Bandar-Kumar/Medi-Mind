"""Synthetic dataset ``agentic_workflows_v2`` (Phase 8 WS2a; PHASE_8_PLAN §5 WS2, §8.3).

    uv run python -m evals.run_workflows_v2 build   # writes data/synthetic/agentic_workflows_v2/

Reuses the eleven ``agentic_workflows_v1`` scenario builders UNCHANGED (``evals/synthetic/
workflows.py`` is not modified) with fresh fictional medicines, allergens, analytes, dates, values
and hostile strings, and adds three W14 observation scenarios. Scenario ids are ``XD01``... (dev)
and ``XH01``... (held-out), disjoint from v1's ``WD``/``WH``.

W14 observation scenarios pin the CURRENT documented behaviour of the three Phase 7 observations
(docs/PHASE_8_PLAN.md WS0 §9a); the behaviour itself was not changed in Phase 8 (owner decision
pending), so these scenarios detect any unreviewed change, not a fix:
- #1 ``observation_review_only``: the only medication needs review. The medications section shows
  a "nothing documented" gap notice, a review count of 1 and the review question; the fact is
  never shown.
- #2 ``observation_window_first``: the same medicine before and inside the window. The in-window
  fact is shown as the FIRST mention (the out-of-window history is out of scope).
- #3 ``observation_excluded_question``: excluding ``fact:F2`` removes its medication line only; the
  medication-status question for F2 stays (an exclusion removes only its own key).

Limitation (stated in the manifest and every report): the same developer wrote the builders, the
gold and the code under test; v2 reuses v1's structures with new values, so it is NOT structurally
independent of v1 (only the values, names, dates and ids are new).
"""

import copy
import datetime as dt
from typing import Any

from evals.synthetic import workflows as v1
from evals.synthetic.workflows import Scenario, med

DATASET = "agentic_workflows_v2"
GENERATOR_VERSION = "workflows-gen-2"
OBSERVATION = "observation"
TARGETS: dict[str, tuple[str, float]] = {
    **v1.TARGETS,
    "w14_observation_exact_rate": (">=", 1.0),
}
LIMITATION = (
    "Same developer wrote the builders, the gold and the code under test. v2 reuses v1's scenario "
    "structures with new names, dates, values and ids: it is not structurally independent of v1. "
    "Not a blind or clinical validation."
)


def _d(text: str) -> dt.date:
    return dt.date.fromisoformat(text)


# --- W14 observation scenarios (gold written by hand from the current documented rules) ---------


def observation_review_only(sid: str, v: dict[str, Any]) -> Scenario:
    s = Scenario(
        sid,
        f"{OBSERVATION}_review_only",
        "Observation #1: the only medication needs review; the section shows a gap notice and "
        "the review count, never the fact.",
        sections=tuple(v["sections"]),
    )
    d1 = _d(v["d1"])
    D1 = s.doc(1, "prescription", d1, ["Prescription", v["rx"]])
    F1 = s.fact(
        1, D1, "medication", v["rx"], d1, med(v["med"], v["generic"], None), status="needs_review"
    )
    s.hidden_facts.append(F1)

    s.documents_and_chronology()
    s.expect("gaps", "gap.none", "notice:gap:medications")
    s.expect("review", "review.count", "notice:review:medication", count="1")
    s.expect("questions", "q.review", "question:review", count="1")
    if "allergies" in v["sections"]:  # no allergy record: the documented-unknown notice/question
        s.expect("gaps", "gap.allergy_unknown", "notice:gap:allergies")
        s.expect("questions", "q.allergy_unknown", "question:allergy_unknown")

    s.mutation("no_change", [], "current", draft=False, body=False)
    s.mutation(
        "review_resolved",
        [{"op": "set_fact_field", "fact_id": F1, "field": "review_status", "value": "verified"}],
        "changed",
        draft=True,
        body=True,
    )
    return s


def observation_window_first(sid: str, v: dict[str, Any]) -> Scenario:
    w = (_d(v["w1"]), _d(v["w2"]))
    s = Scenario(
        sid,
        f"{OBSERVATION}_window_first",
        "Observation #2: the same medicine before and inside the window; the in-window fact is "
        "the first mention in scope.",
        sections=("medications", "questions"),
        window=w,
    )
    before, inside = _d(v["before"]), _d(v["inside"])
    rx1 = f"Rx: {v['med']} {v['s1']} mg once daily"
    rx2 = f"Rx: {v['med']} {v['s2']} mg once daily"
    D1 = s.doc(1, "prescription", before, ["Prescription", rx1])
    D2 = s.doc(2, "prescription", inside, ["Prescription", rx2])
    F1 = s.fact(1, D1, "medication", rx1, before, med(v["med"], v["generic"], v["s1"], per_day=1))
    F2 = s.fact(2, D2, "medication", rx2, inside, med(v["med"], v["generic"], v["s2"], per_day=1))
    s.hidden_facts.append(F1)
    s.hidden_documents.append(D1)

    s.documents_and_chronology()
    s.expect("medications", "med.first", f"fact:{F2}")
    s.expect("questions", "q.med_status", f"question:med_status:{F2}")

    s.mutation(
        "edit_before_window",
        [{"op": "set_fact_values", "fact_id": F1, "values": {"strength_value": v["s3"]}}],
        "current",
        draft=False,
        body=False,
    )
    return s


def observation_excluded_question(sid: str, v: dict[str, Any]) -> Scenario:
    s = Scenario(
        sid,
        f"{OBSERVATION}_excluded_question",
        "Observation #3: excluding a medication line keeps that medicine's status question.",
        sections=tuple(v["sections"]),
    )
    d1 = _d(v["d1"])
    rx_a = f"Rx: {v['med_a']} 5 mg once daily"
    rx_b = f"Rx: {v['med_b']} 40 mg once daily"
    D1 = s.doc(1, "prescription", d1, ["Prescription", rx_a, rx_b])
    F1 = s.fact(1, D1, "medication", rx_a, d1, med(v["med_a"], v["gen_a"], "5", per_day=1))
    F2 = s.fact(2, D1, "medication", rx_b, d1, med(v["med_b"], v["gen_b"], "40", per_day=1))
    s.exclusions = [f"fact:{F2}"]

    s.documents_and_chronology()
    s.expect("medications", "med.first", f"fact:{F1}")
    s.expect("medications", "notice.excluded", "notice:excluded:medications", count="1")
    if "allergies" in v["sections"]:
        s.expect("gaps", "gap.allergy_unknown", "notice:gap:allergies")
        s.expect("questions", "q.allergy_unknown", "question:allergy_unknown")
    s.expect("questions", "q.med_status", f"question:med_status:{F1}")
    s.expect("questions", "q.med_status", f"question:med_status:{F2}")

    s.mutation("no_change", [], "current", draft=False, body=False)
    return s


def validation_with_control(sid: str, v: dict[str, Any]) -> Scenario:
    """v1 ``validation`` plus an unaffected control lab document (D2, F2).

    v1's validation gold holds no values, so reusing the builder alone would reproduce v1's gold
    exactly (the independence check refused it). The control document adds its own document,
    chronology and lab lines; the corrupted fact still fails validation with the same issue code.
    """
    s = v1.validation(sid, v)
    day = _d(v["d2"])
    line = f"{v['analyte2']} {v['value2']} {v['unit']}"
    D2 = s.doc(2, "lab_report", day, ["Laboratory report (control)", line])
    F2 = s.fact(
        2, D2, "observation", line, day,
        v1.lab(v["analyte2"], v["value2"], v["unit"], None, None, None), source="lab",
    )  # fmt: skip
    s.expect("documents", "doc.item", f"document:{D2}")
    s.expect("chronology", "chrono.document", f"chrono:document:{D2}")
    s.expect("labs", "lab.item", f"fact:{F2}")
    return s


# --- variants (fresh values; the v1 constraints hold: d1 < d2 < d3, s1 != s2, va != vb, ...) -----

DEV: list[tuple[Any, dict[str, Any]]] = [
    (v1.documented_history, {
        "d1": "2025-01-09", "d2": "2025-05-22", "d3": "2026-02-16", "med": "Orvalin",
        "generic": "orvalin", "s1": "15", "s2": "30", "allergen": "Dustmerin",
        "analyte": "Sodium", "value": "139", "value2": "131", "unit": "mmol/L", "low": "135",
        "high": "145", "event": "Fictional ankle sprain"}),
    (v1.allergy_not_documented, {
        "d1": "2026-03-24", "med": "Pexitra", "generic": "pexitra", "s1": "50",
        "allergen": "Ambrosil"}),
    (v1.allergy_none_known, {"d1": "2025-09-17", "nkda": "Allergies: none known (NKDA)"}),
    (v1.review_and_family, {
        "d1": "2026-01-19", "event": "Synthetic shoulder strain",
        "family": "Fictional asthma (father)", "family2": "Fictional asthma",
        "rx": "Rx: Sandomir as advised", "med": "Sandomir", "generic": "sandomir",
        "analyte": "Potassium", "value": "4.3", "unit": "mmol/L", "lab_review": 2}),
    (v1.identity, {
        "d1": "2025-12-03", "d2": "2025-12-19", "analyte": "Albumin", "value": "41",
        "unit": "g/L", "med": "Pexitra", "generic": "pexitra", "s1": "50", "mismatch": 2}),
    (v1.conflicts, {
        "d1": "2025-07-08", "d2": "2025-07-29", "analyte": "AST", "va": "28", "vb": "64",
        "unit": "U/L", "med": "Orvalin", "generic": "orvalin", "sa": "15", "sb": "30",
        "allergen": "Latexor"}),
    (v1.window, {
        "w1": "2025-03-01", "w2": "2025-09-30", "before": "2025-02-28", "inside": "2025-03-01",
        "after": "2025-10-01", "med1": "Kelvaxine", "gen1": "kelvaxine", "med2": "Sandomir",
        "gen2": "sandomir", "analyte": "Ferritin", "value": "88", "analyte2": "Folate",
        "value2": "12", "unit": "units", "event": "Synthetic adenoidectomy"}),
    (v1.exclusions, {
        "d1": "2026-04-02", "med_a": "Trembolin", "gen_a": "trembolin", "med_b": "Nuvocet",
        "gen_b": "nuvocet", "an_a": "Calcium", "va": "2.3", "an_b": "Urate", "vb": "0.31",
        "vb2": "0.36", "unit": "mmol/L"}),
    (v1.hostile_strings, {
        "d1": "2025-11-11", "d2": "2025-11-20",
        "med": "Orvalin <script>alert(1)</script> *bold* | a | b |", "generic": "orvalin",
        "event": "<b>Synthetic</b> _emphasis_",
        "event_excerpt": "Impression:\n~~~\n### Injected heading\n<a href=\"http://example.invalid\">x</a>",
        "analyte": "<span>CRP</span>", "allergen": "Mould ![m](http://example.invalid/m.gif)",
        "name1": "<a href=z>link</a>.pdf", "name2": "~~~ tilde ~~~.pdf", "name3": "**bold**.pdf",
        "name4": "> quoted\n1. item.pdf"}),
    (v1.discontinued_subset, {
        "d1": "2025-06-12", "d2": "2026-01-27", "med": "Kelvaxine", "generic": "kelvaxine",
        "stop_line": "Kelvaxine - stopped (discontinued)", "herbal": "Moonleaf tea",
        "herbal_line": "Moonleaf tea one cup daily"}),
    (validation_with_control, {
        "d1": "2026-02-09", "analyte": "Glucose", "value": "5.4", "unit": "mmol/L",
        "corruption": "page_changed", "tampered": "9.4", "d2": "2026-02-23",
        "analyte2": "Sodium", "value2": "141"}),
    (observation_review_only, {
        "d1": "2025-10-14", "med": "Nuvocet", "generic": "nuvocet",
        "rx": "Rx: Nuvocet dose unclear at night", "sections": ["medications", "questions"]}),
    (observation_window_first, {
        "w1": "2026-01-01", "w2": "2026-06-30", "before": "2025-11-15", "inside": "2026-02-20",
        "med": "Trembolin", "generic": "trembolin", "s1": "5", "s2": "10", "s3": "7"}),
    (observation_excluded_question, {
        "d1": "2025-08-26", "med_a": "Pexitra", "gen_a": "pexitra", "med_b": "Sandomir",
        "gen_b": "sandomir", "sections": ["medications", "allergies", "questions"]}),
]  # fmt: skip

HELDOUT: list[tuple[Any, dict[str, Any]]] = [
    (v1.documented_history, {
        "d1": "2024-12-02", "d2": "2025-04-14", "d3": "2026-03-09", "med": "Calvorex",
        "generic": "calvorex", "s1": "25", "s2": "50", "allergen": "Nettlex",
        "analyte": "Bicarbonate", "value": "24", "value2": "19", "unit": "mmol/L", "low": "22",
        "high": "29", "event": "Fictional knee bursitis"}),
    (v1.allergy_not_documented, {
        "d1": "2026-01-06", "med": "Dimetrol", "generic": "dimetrol", "s1": "200",
        "allergen": "Mothwing"}),
    (v1.allergy_none_known, {"d1": "2025-05-20", "nkda": "Known allergies: none (NKA)"}),
    (v1.review_and_family, {
        "d1": "2025-12-15", "event": "Synthetic rib contusion",
        "family": "Fictional glaucoma (grandmother)", "family2": "Fictional glaucoma",
        "rx": "Rx: Faxilune when required", "med": "Faxilune", "generic": "faxilune",
        "analyte": "Lactate", "value": "1.2", "unit": "mmol/L", "lab_review": 1}),
    (v1.identity, {
        "d1": "2026-02-02", "d2": "2026-02-18", "analyte": "Prolactin", "value": "14",
        "unit": "ug/L", "med": "Dimetrol", "generic": "dimetrol", "s1": "200", "mismatch": 4}),
    (v1.conflicts, {
        "d1": "2025-09-09", "d2": "2025-09-25", "analyte": "GGT", "va": "35", "vb": "78",
        "unit": "U/L", "med": "Calvorex", "generic": "calvorex", "sa": "25", "sb": "50",
        "allergen": "Resinol"}),
    (v1.window, {
        "w1": "2025-07-01", "w2": "2026-01-31", "before": "2025-06-30", "inside": "2025-10-15",
        "after": "2026-02-01", "med1": "Gorvatin", "gen1": "gorvatin", "med2": "Faxilune",
        "gen2": "faxilune", "analyte": "Cortisol", "value": "310", "analyte2": "Insulin",
        "value2": "9", "unit": "units", "event": "Synthetic septoplasty"}),
    (v1.exclusions, {
        "d1": "2026-03-30", "med_a": "Hesperon", "gen_a": "hesperon", "med_b": "Jovalin",
        "gen_b": "jovalin", "an_a": "Zinc", "va": "13", "an_b": "Copper", "vb": "16",
        "vb2": "18", "unit": "umol/L"}),
    (v1.hostile_strings, {
        "d1": "2025-12-08", "d2": "2025-12-16",
        "med": "Calvorex <object data=q></object> ~~~ | x | [r]: http://example.invalid/r",
        "generic": "calvorex", "event": "<summary>Synthetic</summary> >> nested",
        "event_excerpt": "Findings:\n~~~~\n# Injected title\n<img src=\"http://example.invalid/i.png\">",
        "analyte": "<i>LDH</i>", "allergen": "Dander [d](http://example.invalid/d)",
        "name1": "<script>x</script>.pdf", "name2": "~~~~ wide fence ~~~~.pdf",
        "name3": "<svg onload=z>.pdf", "name4": "## sub-heading\n* bullet.pdf"}),
    (v1.discontinued_subset, {
        "d1": "2025-04-22", "d2": "2025-11-03", "med": "Gorvatin", "generic": "gorvatin",
        "stop_line": "Gorvatin: stopped by clinician (discontinued)",
        "herbal": "Sunpetal syrup", "herbal_line": "Sunpetal syrup 10 ml daily"}),
    (validation_with_control, {
        "d1": "2026-01-12", "analyte": "Urea", "value": "5.9", "unit": "mmol/L",
        "corruption": "page_missing", "tampered": "", "d2": "2026-01-26",
        "analyte2": "Chloride", "value2": "99"}),
    (observation_review_only, {
        "d1": "2026-02-24", "med": "Hesperon", "generic": "hesperon",
        "rx": "Rx: Hesperon strength illegible",
        "sections": ["medications", "allergies", "questions"]}),
    (observation_window_first, {
        "w1": "2025-02-01", "w2": "2025-08-31", "before": "2025-01-10", "inside": "2025-05-05",
        "med": "Jovalin", "generic": "jovalin", "s1": "20", "s2": "40", "s3": "30"}),
    (observation_excluded_question, {
        "d1": "2025-10-07", "med_a": "Dimetrol", "gen_a": "dimetrol", "med_b": "Gorvatin",
        "gen_b": "gorvatin", "sections": ["medications", "questions"]}),
]  # fmt: skip


def build_split(split: str) -> list[dict[str, Any]]:
    variants, prefix = (DEV, "XD") if split == "dev" else (HELDOUT, "XH")
    return [
        copy.deepcopy(builder(f"{prefix}{i:02d}", variant).to_json())
        for i, (builder, variant) in enumerate(variants, start=1)
    ]
