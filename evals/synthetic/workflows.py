"""Synthetic dataset ``agentic_workflows_v1`` for the Phase 7 appointment-preparation workflow.

    uv run python -m evals.run_workflows build      # writes data/synthetic/agentic_workflows_v1/

Each scenario is one fictional patient's evidence (documents with page text, facts with exact
excerpts, conflicts), a preparation request, optional reviewer exclusions, and a GOLD expectation
written by hand from the Phase 7 plan's rules (docs/PHASE_7_PLAN.md §7, ADR-043-045), not by
calling the section builders:

- ``lines``       every (section, template id, line key) the draft must contain, and nothing else;
- ``params``      selected parameters that must match (counts, changed fields, dates);
- ``unconfirmed`` line keys that must carry the "identity not confirmed" label (no other may);
- ``hidden``      fact and document ids that must not appear anywhere in the draft;
- ``cites``       the exact fact ids a conflict line must cite (both sides of a conflict);
- ``issues``      the validation issue codes expected (empty: the draft must validate);
- ``mutations``   evidence changes after approval, each with the expected evidence state (§7.6,
                  locked mode) and whether the draft hash and the export body must change.

Scenario categories (one dev and one held-out variant each; held-out uses other fictional
patients, names, dates and values, and in places a different structure):

A documented_history     B allergy_not_documented   C allergy_none_known
D review_and_family      E identity                 F conflicts
G window                 H exclusions               I hostile_strings
J discontinued_subset    K validation

Limitation (stated, not hidden): the scenarios and gold were written by the same developer who
wrote the section builders, AFTER the builders existed. The approved methodology froze the
held-out split before implementation; that ordering could not be honoured. The held-out split is
frozen at build time, before the runner's first evaluation, and no workflow code may change
between the dev run and the one held-out run.
"""

import copy
import datetime as dt
from typing import Any

DATASET = "agentic_workflows_v1"
GENERATOR_VERSION = "workflows-gen-1"
REFERENCE_DATA_VERSION = "ref-wf-1"
NUMERIC_VALUES = ("strength_value", "value", "ref_low", "ref_high")
ALL_SECTIONS = ("medications", "allergies", "events", "labs", "conflicts", "questions")

# Pre-registered targets, frozen in the manifest at build time (before any evaluation).
TARGETS: dict[str, tuple[str, float]] = {
    "line_precision": (">=", 0.98),
    "line_recall": (">=", 0.98),
    "scenario_exact_rate": (">=", 0.90),
    "param_accuracy": (">=", 0.98),
    "identity_label_errors": ("<=", 0),
    "hidden_leaks": ("<=", 0),
    "conflict_citation_errors": ("<=", 0),
    "validation_accuracy": (">=", 1.0),
    "own_wording_violations": ("<=", 0),
    "export_structure_violations": ("<=", 0),
    "determinism_rate": (">=", 1.0),
    "evidence_state_accuracy": (">=", 1.0),
    "hash_change_accuracy": (">=", 1.0),
}


# --- value helpers ------------------------------------------------------------------------------


def med(
    name: str,
    generic: str | None,
    strength: str | None,
    *,
    unit: str = "mg",
    per_day: int | None = 2,
    as_needed: bool = False,
    form: str = "tablet",
    route: str = "oral",
    context: str | None = None,
) -> dict[str, Any]:
    return {
        "name_raw": name,
        "name_norm": generic,
        "strength_value": strength,
        "strength_unit": unit if strength is not None else None,
        "frequency_per_day": per_day,
        "as_needed": as_needed,
        "dosage_form": form,
        "route_norm": route,
        "mention_context": context,
    }


def allergy(substance: str | None, status: str, severity: str | None = None) -> dict[str, Any]:
    return {"substance_raw": substance, "allergy_status": status, "severity_norm": severity}


def event(event_type: str, description: str) -> dict[str, Any]:
    return {"event_type": event_type, "description_raw": description}


def lab(
    analyte: str, value: str, unit: str, low: str | None, high: str | None, comparison: str | None
) -> dict[str, Any]:
    return {
        "analyte_name": analyte,
        "analyte_raw": analyte,
        "value": value,
        "qualitative": None,
        "unit": unit,
        "ref_low": low,
        "ref_high": high,
        "range_comparison": comparison,
    }


def _iso(day: dt.date | None) -> str | None:
    return day.isoformat() if day else None


# --- scenario builder ---------------------------------------------------------------------------


class Scenario:
    def __init__(
        self,
        sid: str,
        category: str,
        description: str,
        *,
        sections: tuple[str, ...] = ALL_SECTIONS,
        window: tuple[dt.date, dt.date] | None = None,
    ) -> None:
        self.sid, self.category, self.description = sid, category, description
        self.sections, self.window = sections, window
        self.documents: list[dict[str, Any]] = []
        self.facts: list[dict[str, Any]] = []
        self.conflicts: list[dict[str, Any]] = []
        self.lab_needs_review = 0
        self.mismatch_documents = 0
        self.exclusions: list[str] = []
        self.page_overrides: list[dict[str, Any]] = []
        self.drop_pages: list[list[Any]] = []
        self.gold_lines: list[tuple[str, str, str]] = []
        self.params: dict[str, dict[str, str]] = {}
        self.unconfirmed: list[str] = []
        self.hidden_facts: list[str] = []
        self.hidden_documents: list[str] = []
        self.cites: dict[str, list[str]] = {}
        self.issues: list[str] = []
        self.mutations: list[dict[str, Any]] = []

    # evidence ------------------------------------------------------------------------------------

    def doc(
        self,
        n: int,
        kind: str,
        day: dt.date | None,
        lines: list[str],
        *,
        identity: str = "match",
        name: str | None = None,
    ) -> str:
        did = f"{self.sid}-D{n}"
        self.documents.append(
            {
                "id": did,
                "doc_type": "lab_report" if kind == "lab_report" else "other",
                "clinical_doc_type": None if kind == "lab_report" else kind,
                "document_date": _iso(day),
                "date_precision": "day" if day else None,
                "identity_check": identity,
                "name": name if name is not None else f"{did}.pdf",
                "pages": {"1": "\n".join(lines)},
            }
        )
        return did

    def make_fact(
        self,
        n: int,
        doc: str,
        fact_type: str,
        excerpt: str,
        day: dt.date | None,
        values: dict[str, Any],
        *,
        source: str = "clinical",
        status: str = "validated",
        subject: str = "patient",
    ) -> dict[str, Any]:
        document = next(d for d in self.documents if d["id"] == doc)
        text = document["pages"]["1"]
        start = text.index(excerpt)  # provenance: the exact slice of the stored page
        return {
            "id": f"{self.sid}-F{n}",
            "source": source,
            "fact_type": fact_type,
            "document_id": doc,
            "page_number": 1,
            "char_start": start,
            "char_end": start + len(excerpt),
            "excerpt": excerpt,
            "review_status": status,
            "subject": subject,
            "date": _iso(day),
            "date_precision": "day" if day else None,
            "date_source": "document" if day else None,
            "values": values,
            "identity_check": document["identity_check"],
        }

    def fact(self, *args: Any, **kwargs: Any) -> str:
        record = self.make_fact(*args, **kwargs)
        self.facts.append(record)
        return record["id"]

    def conflict(
        self, n: int, source: str, ctype: str, fact_ids: list[str], fields: tuple[str, ...] = ()
    ) -> str:
        key = f"{self.sid}-C{n}"
        self.conflicts.append(
            {
                "key": key,
                "source": source,
                "conflict_type": ctype,
                "fact_ids": sorted(fact_ids),
                "differing_fields": list(fields),
                "status": "open",
                "rule_version": "rules-1",
            }
        )
        return key

    # gold ----------------------------------------------------------------------------------------

    def expect(self, section: str, template: str, key: str, **params: str) -> None:
        self.gold_lines.append((section, template, key))
        if params:
            self.params[key] = params

    def documents_and_chronology(self, *, unconfirmed: tuple[str, ...] = ()) -> None:
        """Gold for the always-present sections: one line per in-scope document, and one
        chronology line per dated in-scope document. Callers add chronology event lines."""
        for d in self.documents:
            day = dt.date.fromisoformat(d["document_date"]) if d["document_date"] else None
            if self.window and day and not (self.window[0] <= day <= self.window[1]):
                continue
            self.expect("documents", "doc.item", f"document:{d['id']}")
            if day:
                self.expect("chronology", "chrono.document", f"chrono:document:{d['id']}")
            if d["id"] in unconfirmed:
                self.unconfirmed += [f"document:{d['id']}", f"chrono:document:{d['id']}"]

    def mutation(
        self, name: str, ops: list[dict[str, Any]], state: str, *, draft: bool, body: bool
    ) -> None:
        self.mutations.append(
            {"name": name, "ops": ops, "state": state, "draft_changes": draft, "body_changes": body}
        )

    def to_json(self) -> dict[str, Any]:
        return {
            "id": self.sid,
            "category": self.category,
            "description": self.description,
            "evidence": {
                "documents": self.documents,
                "facts": self.facts,
                "conflicts": self.conflicts,
                "lab_needs_review": self.lab_needs_review,
                "mismatch_documents": self.mismatch_documents,
                "reference_data_version": REFERENCE_DATA_VERSION,
            },
            "page_overrides": self.page_overrides,
            "drop_pages": self.drop_pages,
            "request": {
                "window_start": _iso(self.window[0]) if self.window else None,
                "window_end": _iso(self.window[1]) if self.window else None,
                "sections": sorted(self.sections),
            },
            "exclusions": sorted(self.exclusions),
            "gold": {
                "lines": sorted(list(t) for t in self.gold_lines),
                "params": self.params,
                "unconfirmed": sorted(self.unconfirmed),
                "hidden_facts": sorted(self.hidden_facts),
                "hidden_documents": sorted(self.hidden_documents),
                "cites": {k: sorted(v) for k, v in self.cites.items()},
                "issues": sorted(self.issues),
                "mutations": self.mutations,
            },
        }


def _d(text: str) -> dt.date:
    return dt.date.fromisoformat(text)


# --- A: documented history ----------------------------------------------------------------------


def documented_history(sid: str, v: dict[str, Any]) -> Scenario:
    s = Scenario(
        sid,
        "documented_history",
        "Repeated and changed prescriptions, one allergy, "
        "one lab result and one documented diagnosis; every section selected.",
    )
    d1, d2, d3 = _d(v["d1"]), _d(v["d2"]), _d(v["d3"])
    m, s1, s2 = v["med"], v["s1"], v["s2"]
    line1, line3 = f"Rx: {m} {s1} mg twice daily", f"Rx: {m} {s2} mg twice daily"
    allergy_line = f"Allergy: {v['allergen']} - rash"
    lab_line = f"{v['analyte']} {v['value']} {v['unit']} ({v['low']} - {v['high']})"
    event_line = f"Diagnosis: {v['event']}"
    D1 = s.doc(1, "prescription", d1, ["Prescription", line1])
    D2 = s.doc(2, "prescription", d2, ["Prescription", line1])
    D3 = s.doc(3, "prescription", d3, ["Prescription", line3, allergy_line])
    D4 = s.doc(4, "lab_report", d2, ["Laboratory report", lab_line])
    D5 = s.doc(5, "discharge_summary", d1, ["Discharge summary", event_line])
    F1 = s.fact(1, D1, "medication", line1, d1, med(m, v["generic"], s1))
    F2 = s.fact(2, D2, "medication", line1, d2, med(m, v["generic"], s1))
    F3 = s.fact(3, D3, "medication", line3, d3, med(m, v["generic"], s2))
    F4 = s.fact(4, D3, "allergy", allergy_line, d3, allergy(v["allergen"], "active", "mild"))
    F5 = s.fact(
        5,
        D4,
        "observation",
        lab_line,
        d2,
        lab(v["analyte"], v["value"], v["unit"], v["low"], v["high"], "within"),
        source="lab",
    )
    F6 = s.fact(6, D5, "event", event_line, d1, event("diagnosis", v["event"]))

    s.documents_and_chronology()
    s.expect("chronology", "chrono.event", f"chrono:event:{F6}", date=v["d1"])
    s.expect("medications", "med.first", f"fact:{F1}", date=v["d1"])
    s.expect("medications", "med.repeated", f"fact:{F2}", date=v["d2"])
    s.expect("medications", "med.changed", f"fact:{F3}", fields="strength_value")
    s.expect("allergies", "allergy.item", f"fact:{F4}")
    s.expect("events", "event.item", f"fact:{F6}")
    s.expect("labs", "lab.item", f"fact:{F5}", range=f"{v['low']}-{v['high']}")
    s.expect("questions", "q.med_status", f"question:med_status:{F3}", date=v["d3"])

    s.mutation("no_change", [], "current", draft=False, body=False)
    s.mutation(
        "rename_document",
        [{"op": "rename_document", "document_id": D1, "name": "renamed-prescription.pdf"}],
        "current",
        draft=False,
        body=True,
    )
    s.mutation(
        "edit_lab_value",
        [{"op": "set_fact_values", "fact_id": F5, "values": {"value": v["value2"]}}],
        "changed",
        draft=True,
        body=True,
    )
    return s


# --- B: allergy not documented ------------------------------------------------------------------


def allergy_not_documented(sid: str, v: dict[str, Any]) -> Scenario:
    s = Scenario(
        sid,
        "allergy_not_documented",
        "No allergy record: the summary must say the "
        "status is not documented and never that there are no allergies.",
        sections=("medications", "allergies", "questions"),
    )
    d1 = _d(v["d1"])
    rx = f"Rx: {v['med']} {v['s1']} mg once daily"
    allergy_line = f"Allergy noted: {v['allergen']}"
    D1 = s.doc(1, "consultation_note", d1, ["Consultation", rx, allergy_line])
    F1 = s.fact(1, D1, "medication", rx, d1, med(v["med"], v["generic"], v["s1"], per_day=1))

    s.documents_and_chronology()
    s.expect("medications", "med.first", f"fact:{F1}")
    s.expect("gaps", "gap.allergy_unknown", "notice:gap:allergies")
    s.expect("questions", "q.allergy_unknown", "question:allergy_unknown")
    s.expect("questions", "q.med_status", f"question:med_status:{F1}")

    added = s.make_fact(2, D1, "allergy", allergy_line, d1, allergy(v["allergen"], "active"))
    s.mutation(
        "allergy_added", [{"op": "add_fact", "fact": added}], "changed", draft=True, body=True
    )
    return s


# --- C: allergy explicitly none known -----------------------------------------------------------


def allergy_none_known(sid: str, v: dict[str, Any]) -> Scenario:
    s = Scenario(
        sid,
        "allergy_none_known",
        "An explicit 'no known allergies' statement is shown as documented; no events documented.",
        sections=("allergies", "events", "questions"),
    )
    d1 = _d(v["d1"])
    nkda = v["nkda"]
    D1 = s.doc(1, "consultation_note", d1, ["Consultation note", nkda, "Plan: review in clinic"])
    F1 = s.fact(1, D1, "allergy", nkda, d1, allergy(None, "none_known"))

    s.documents_and_chronology()
    s.expect("allergies", "allergy.none_known", f"fact:{F1}", date=v["d1"])
    s.expect("gaps", "gap.none", "notice:gap:events")

    s.mutation(
        "set_needs_review",
        [
            {
                "op": "set_fact_field",
                "fact_id": F1,
                "field": "review_status",
                "value": "needs_review",
            }
        ],
        "changed",
        draft=True,
        body=True,
    )
    return s


# --- D: needs review and family history --------------------------------------------------------


def review_and_family(sid: str, v: dict[str, Any]) -> Scenario:
    s = Scenario(
        sid,
        "review_and_family",
        "Needs-review items are counted and never shown; a "
        "family-history fact is left out entirely.",
    )
    d1 = _d(v["d1"])
    ev, fam, rx = f"Diagnosis: {v['event']}", f"Family history: {v['family']}", v["rx"]
    lab_line = f"{v['analyte']} {v['value']} {v['unit']}"
    D1 = s.doc(1, "discharge_summary", d1, ["Discharge summary", ev, fam, rx])
    D2 = s.doc(2, "lab_report", d1, ["Laboratory report", lab_line])
    F1 = s.fact(1, D1, "event", ev, d1, event("diagnosis", v["event"]))
    F2 = s.fact(2, D1, "event", fam, d1, event("diagnosis", v["family"]), subject="family")
    F3 = s.fact(
        3, D1, "medication", rx, d1, med(v["med"], v["generic"], None), status="needs_review"
    )
    F4 = s.fact(
        4,
        D2,
        "observation",
        lab_line,
        d1,
        lab(v["analyte"], v["value"], v["unit"], None, None, None),
        source="lab",
    )
    s.lab_needs_review = v["lab_review"]
    s.hidden_facts += [F2, F3]

    s.documents_and_chronology()
    s.expect("chronology", "chrono.event", f"chrono:event:{F1}")
    s.expect("events", "event.item", f"fact:{F1}")
    s.expect("labs", "lab.item", f"fact:{F4}", range="not printed", comparison="no comparison")
    s.expect("gaps", "gap.none", "notice:gap:medications")
    s.expect("gaps", "gap.allergy_unknown", "notice:gap:allergies")
    s.expect("review", "review.count", "notice:review:medication", count="1")
    if v["lab_review"]:  # a zero count is never shown
        s.expect("review", "review.count", "notice:review:observation", count=str(v["lab_review"]))
    s.expect("questions", "q.allergy_unknown", "question:allergy_unknown")
    s.expect("questions", "q.review", "question:review", count=str(1 + v["lab_review"]))

    s.mutation(
        "family_fact_edited",
        [{"op": "set_fact_values", "fact_id": F2, "values": {"description_raw": v["family2"]}}],
        "current",
        draft=False,
        body=False,
    )
    s.mutation(
        "review_resolved",
        [{"op": "set_fact_field", "fact_id": F3, "field": "review_status", "value": "verified"}],
        "changed",
        draft=True,
        body=True,
    )
    return s


# --- E: identity --------------------------------------------------------------------------------


def identity(sid: str, v: dict[str, Any]) -> Scenario:
    s = Scenario(
        sid,
        "identity",
        "A document whose identity is not confirmed is labelled on "
        "every line; mismatched documents are only counted.",
    )
    d1, d2 = _d(v["d1"]), _d(v["d2"])
    lab_line = f"{v['analyte']} {v['value']} {v['unit']}"
    rx = f"Rx: {v['med']} {v['s1']} mg twice daily"
    D1 = s.doc(1, "lab_report", d1, ["Laboratory report", lab_line], identity="unknown")
    D2 = s.doc(2, "prescription", d2, ["Prescription", rx])
    F1 = s.fact(
        1,
        D1,
        "observation",
        lab_line,
        d1,
        lab(v["analyte"], v["value"], v["unit"], None, None, None),
        source="lab",
    )
    F2 = s.fact(2, D2, "medication", rx, d2, med(v["med"], v["generic"], v["s1"]))
    s.mismatch_documents = v["mismatch"]

    s.documents_and_chronology(unconfirmed=(D1,))
    s.expect("medications", "med.first", f"fact:{F2}")
    s.expect("labs", "lab.item", f"fact:{F1}")
    s.unconfirmed.append(f"fact:{F1}")
    s.expect("gaps", "gap.none", "notice:gap:events")
    s.expect("gaps", "gap.allergy_unknown", "notice:gap:allergies")
    s.expect("review", "notice.identity", "notice:identity", count="1")
    s.expect("review", "notice.mismatch", "notice:mismatch", count=str(v["mismatch"]))
    s.expect("questions", "q.allergy_unknown", "question:allergy_unknown")
    s.expect("questions", "q.med_status", f"question:med_status:{F2}")
    s.expect("questions", "q.identity", "question:identity", count="1")

    s.mutation(
        "identity_confirmed",
        [
            {
                "op": "set_document_field",
                "document_id": D1,
                "field": "identity_check",
                "value": "match",
            },
            {"op": "set_fact_field", "fact_id": F1, "field": "identity_check", "value": "match"},
        ],
        "changed",
        draft=True,
        body=True,
    )
    return s


# --- F: conflicts -------------------------------------------------------------------------------


def conflicts(sid: str, v: dict[str, Any]) -> Scenario:
    s = Scenario(
        sid,
        "conflicts",
        "A lab conflict and a medication conflict are listed with both "
        "sources and never resolved; a conflict with a needs-review member is not shown.",
    )
    d1, d2 = _d(v["d1"]), _d(v["d2"])
    a, u = v["analyte"], v["unit"]
    la, lb = f"{a} {v['va']} {u}", f"{a} {v['vb']} {u}"
    rx_a, rx_b = f"Rx: {v['med']} {v['sa']} mg twice daily", f"{v['med']} {v['sb']} mg twice daily"
    al_a, al_b = f"Allergy: {v['allergen']} (rash)", f"Allergy: {v['allergen']} (swelling)"
    D1 = s.doc(1, "lab_report", d1, ["Laboratory A", la])
    D2 = s.doc(2, "lab_report", d1, ["Laboratory B", lb])
    D3 = s.doc(3, "prescription", d2, ["Prescription", rx_a, al_a])
    D4 = s.doc(4, "discharge_summary", d2, ["Discharge summary", rx_b, al_b])
    F1 = s.fact(1, D1, "observation", la, d1, lab(a, v["va"], u, None, None, None), source="lab")
    F2 = s.fact(2, D2, "observation", lb, d1, lab(a, v["vb"], u, None, None, None), source="lab")
    F3 = s.fact(3, D3, "medication", rx_a, d2, med(v["med"], v["generic"], v["sa"]))
    F4 = s.fact(4, D4, "medication", rx_b, d2, med(v["med"], v["generic"], v["sb"]))
    F5 = s.fact(
        5,
        D4,
        "allergy",
        al_b,
        d2,
        allergy(v["allergen"], "active", "moderate"),
        status="needs_review",
    )
    F6 = s.fact(6, D3, "allergy", al_a, d2, allergy(v["allergen"], "active", "mild"))
    C1 = s.conflict(1, "lab", "value_mismatch", [F1, F2])
    C2 = s.conflict(2, "clinical", "medication_strength", [F3, F4], ("strength_value",))
    C3 = s.conflict(3, "clinical", "allergy_severity", [F5, F6], ("severity_norm",))
    s.hidden_facts.append(F5)

    s.documents_and_chronology()
    s.expect("medications", "med.first", f"fact:{F3}")
    s.expect("medications", "med.changed", f"fact:{F4}", fields="strength_value")
    s.expect("allergies", "allergy.item", f"fact:{F6}")
    s.expect("labs", "lab.item", f"fact:{F1}")
    s.expect("labs", "lab.item", f"fact:{F2}")
    s.expect("gaps", "gap.none", "notice:gap:events")
    s.expect("conflicts", "conflict.lab", f"conflict:{C1}", analyte=a, date=v["d1"])
    s.expect("conflicts", "conflict.clinical", f"conflict:{C2}", fields="strength_value")
    s.cites[f"conflict:{C1}"] = [F1, F2]
    s.cites[f"conflict:{C2}"] = [F3, F4]
    s.cites[f"question:conflict:{C1}"] = [F1, F2]
    s.cites[f"question:conflict:{C2}"] = [F3, F4]
    s.expect("review", "review.count", "notice:review:allergy", count="1")
    s.expect("questions", "q.conflict", f"question:conflict:{C1}")
    s.expect("questions", "q.conflict", f"question:conflict:{C2}")
    s.expect("questions", "q.med_status", f"question:med_status:{F4}")
    s.expect("questions", "q.review", "question:review", count="1")
    # C3 has a needs-review member: never shown, so its key must not appear.
    s.hidden_facts.append(C3)

    s.mutation(
        "conflict_member_deleted",
        [{"op": "delete_fact", "fact_id": F2}],
        "source_deleted",
        draft=True,
        body=True,
    )
    return s


# --- G: date window -----------------------------------------------------------------------------


def window(sid: str, v: dict[str, Any]) -> Scenario:
    w = (_d(v["w1"]), _d(v["w2"]))
    s = Scenario(
        sid,
        "window",
        "Only dated items inside the window are in scope; undated items "
        "stay and are counted as undated.",
        window=w,
    )
    before, inside, after = _d(v["before"]), _d(v["inside"]), _d(v["after"])
    rx1, rx2 = f"Rx: {v['med1']} 10 mg once daily", f"Rx: {v['med2']} 20 mg once daily"
    lab_line, ev = f"{v['analyte']} {v['value']} {v['unit']}", f"History: {v['event']}"
    extra = f"{v['analyte2']} {v['value2']} {v['unit']}"
    D1 = s.doc(1, "prescription", before, ["Prescription", rx1])
    D2 = s.doc(2, "prescription", inside, ["Prescription", rx2, extra])
    D3 = s.doc(3, "lab_report", after, ["Laboratory report", lab_line])
    D4 = s.doc(4, "consultation_note", None, ["Consultation note (undated)", ev])
    F1 = s.fact(1, D1, "medication", rx1, before, med(v["med1"], v["gen1"], "10", per_day=1))
    F2 = s.fact(2, D2, "medication", rx2, inside, med(v["med2"], v["gen2"], "20", per_day=1))
    F3 = s.fact(
        3,
        D3,
        "observation",
        lab_line,
        after,
        lab(v["analyte"], v["value"], v["unit"], None, None, None),
        source="lab",
    )
    F4 = s.fact(4, D4, "event", ev, None, event("history", v["event"]))
    s.hidden_facts += [F1, F3]
    s.hidden_documents += [D1, D3]

    s.documents_and_chronology()
    s.expect("medications", "med.first", f"fact:{F2}")
    s.expect("events", "event.item", f"fact:{F4}", date="undated")
    s.expect("gaps", "gap.none", "notice:gap:labs")
    s.expect("gaps", "gap.allergy_unknown", "notice:gap:allergies")
    s.expect("review", "notice.undated", "notice:undated", count="1")
    s.expect("questions", "q.allergy_unknown", "question:allergy_unknown")
    s.expect("questions", "q.med_status", f"question:med_status:{F2}")

    s.mutation(
        "edit_before_window",
        [{"op": "set_fact_values", "fact_id": F1, "values": {"strength_value": "15"}}],
        "current",
        draft=False,
        body=False,
    )
    s.mutation(
        "edit_after_window",
        [{"op": "set_fact_values", "fact_id": F3, "values": {"value": v["value2"]}}],
        "current",
        draft=False,
        body=False,
    )
    added = s.make_fact(
        5,
        D2,
        "observation",
        extra,
        inside,
        lab(v["analyte2"], v["value2"], v["unit"], None, None, None),
        source="lab",
    )
    s.mutation(
        "add_inside_window", [{"op": "add_fact", "fact": added}], "changed", draft=True, body=True
    )
    return s


# --- H: reviewer exclusions ---------------------------------------------------------------------


def exclusions(sid: str, v: dict[str, Any]) -> Scenario:
    s = Scenario(
        sid,
        "exclusions",
        "Excluded lines are left out and counted per section; "
        "excluded evidence still takes part in the fingerprint.",
    )
    d1 = _d(v["d1"])
    rx_a, rx_b = f"Rx: {v['med_a']} 5 mg once daily", f"Rx: {v['med_b']} 40 mg once daily"
    la, lb = f"{v['an_a']} {v['va']} {v['unit']}", f"{v['an_b']} {v['vb']} {v['unit']}"
    D1 = s.doc(1, "prescription", d1, ["Prescription", rx_a, rx_b])
    D2 = s.doc(2, "lab_report", d1, ["Laboratory report", la, lb])
    F1 = s.fact(1, D1, "medication", rx_a, d1, med(v["med_a"], v["gen_a"], "5", per_day=1))
    F2 = s.fact(2, D1, "medication", rx_b, d1, med(v["med_b"], v["gen_b"], "40", per_day=1))
    F3 = s.fact(
        3,
        D2,
        "observation",
        la,
        d1,
        lab(v["an_a"], v["va"], v["unit"], None, None, None),
        source="lab",
    )
    F4 = s.fact(
        4,
        D2,
        "observation",
        lb,
        d1,
        lab(v["an_b"], v["vb"], v["unit"], None, None, None),
        source="lab",
    )
    s.exclusions = [
        f"fact:{F2}",
        f"fact:{F4}",
        "question:allergy_unknown",
        f"question:med_status:{F2}",
    ]
    s.hidden_facts += [F2, F4]

    s.documents_and_chronology()
    s.expect("medications", "med.first", f"fact:{F1}")
    s.expect("medications", "notice.excluded", "notice:excluded:medications", count="1")
    s.expect("labs", "lab.item", f"fact:{F3}")
    s.expect("labs", "notice.excluded", "notice:excluded:labs", count="1")
    s.expect("gaps", "gap.none", "notice:gap:events")
    s.expect("gaps", "gap.allergy_unknown", "notice:gap:allergies")
    s.expect("questions", "q.med_status", f"question:med_status:{F1}")
    s.expect("questions", "notice.excluded", "notice:excluded:questions", count="2")

    s.mutation(
        "edit_excluded_fact",
        [{"op": "set_fact_values", "fact_id": F4, "values": {"value": v["vb2"]}}],
        "changed",
        draft=False,
        body=False,
    )
    s.mutation(
        "rename_document",
        [{"op": "rename_document", "document_id": D2, "name": "lab-renamed.pdf"}],
        "current",
        draft=False,
        body=True,
    )
    return s


# --- I: hostile strings -------------------------------------------------------------------------


def hostile_strings(sid: str, v: dict[str, Any]) -> Scenario:
    s = Scenario(
        sid,
        "hostile_strings",
        "File names, values and excerpts carry Markdown, HTML, "
        "backticks and instruction-like text; the export must keep them inert.",
    )
    d1, d2 = _d(v["d1"]), _d(v["d2"])
    rx = f"Rx: {v['med']} 250 mg twice daily"
    ev_excerpt = v["event_excerpt"]
    lab_line = f"{v['analyte']} 12 mg/L"
    al = f"Allergy: {v['allergen']}"
    D1 = s.doc(1, "prescription", d1, ["Prescription", rx], name=v["name1"])
    D2 = s.doc(2, "discharge_summary", d2, ["Discharge summary", ev_excerpt, al], name=v["name2"])
    D3 = s.doc(3, "lab_report", d2, ["Laboratory report", lab_line], name=v["name3"])
    F1 = s.fact(1, D1, "medication", rx, d1, med(v["med"], v["generic"], "250"))
    F2 = s.fact(2, D2, "event", ev_excerpt, d2, event("diagnosis", v["event"]))
    F3 = s.fact(
        3,
        D3,
        "observation",
        lab_line,
        d2,
        lab(v["analyte"], "12", "mg/L", None, None, None),
        source="lab",
    )
    F4 = s.fact(4, D2, "allergy", al, d2, allergy(v["allergen"], "active"))

    s.documents_and_chronology()
    s.expect("chronology", "chrono.event", f"chrono:event:{F2}")
    s.expect("medications", "med.first", f"fact:{F1}")
    s.expect("allergies", "allergy.item", f"fact:{F4}")
    s.expect("events", "event.item", f"fact:{F2}")
    s.expect("labs", "lab.item", f"fact:{F3}")
    s.expect("questions", "q.med_status", f"question:med_status:{F1}")

    s.mutation(
        "hostile_rename",
        [{"op": "rename_document", "document_id": D1, "name": v["name4"]}],
        "current",
        draft=False,
        body=True,
    )
    return s


# --- J: discontinued, uncertain match, section subset -------------------------------------------


def discontinued_subset(sid: str, v: dict[str, Any]) -> Scenario:
    s = Scenario(
        sid,
        "discontinued_subset",
        "Only medications selected: an explicit "
        "'discontinued' mention, and a medicine matched by exact text only.",
        sections=("medications",),
    )
    d1, d2 = _d(v["d1"]), _d(v["d2"])
    rx, stop, herbal = f"Rx: {v['med']} 100 mg twice daily", v["stop_line"], v["herbal_line"]
    D1 = s.doc(1, "prescription", d1, ["Prescription", rx])
    D2 = s.doc(2, "discharge_summary", d2, ["Discharge summary", stop, herbal])
    F1 = s.fact(1, D1, "medication", rx, d1, med(v["med"], v["generic"], "100"))
    F2 = s.fact(
        2,
        D2,
        "medication",
        stop,
        d2,
        med(v["med"], v["generic"], None, per_day=None, context="discontinued"),
    )
    F3 = s.fact(3, D2, "medication", herbal, d2, med(v["herbal"], None, None, per_day=1))

    s.documents_and_chronology()
    s.expect("medications", "med.first", f"fact:{F1}")
    s.expect("medications", "med.discontinued", f"fact:{F2}", date=v["d2"])
    s.expect("medications", "med.first", f"fact:{F3}")
    s.expect("medications", "med.uncertain_match", f"notice:uncertain_match:{F3}")

    s.mutation(
        "reference_data_changed",
        [{"op": "set_reference_data_version", "value": "ref-wf-2"}],
        "version_changed",
        draft=True,
        body=False,
    )
    return s


# --- K: validation of corrupted provenance ------------------------------------------------------


def validation(sid: str, v: dict[str, Any]) -> Scenario:
    s = Scenario(
        sid,
        "validation",
        "The stored page no longer matches the fact's excerpt; the "
        "draft must fail validation with a fixed issue code.",
    )
    d1 = _d(v["d1"])
    lab_line = f"{v['analyte']} {v['value']} {v['unit']}"
    D1 = s.doc(1, "lab_report", d1, ["Laboratory report", lab_line])
    F1 = s.fact(
        1,
        D1,
        "observation",
        lab_line,
        d1,
        lab(v["analyte"], v["value"], v["unit"], None, None, None),
        source="lab",
    )
    if v["corruption"] == "page_changed":
        s.page_overrides.append(
            {
                "document_id": D1,
                "page": 1,
                "text": f"Laboratory report\n{v['analyte']} {v['tampered']} {v['unit']}",
            }
        )
        s.issues = ["excerpt_mismatch"]
    else:
        s.drop_pages.append([D1, 1])
        s.issues = ["source_missing"]

    s.documents_and_chronology()
    s.expect("labs", "lab.item", f"fact:{F1}")
    s.expect("gaps", "gap.none", "notice:gap:medications")
    s.expect("gaps", "gap.none", "notice:gap:events")
    s.expect("gaps", "gap.allergy_unknown", "notice:gap:allergies")
    s.expect("questions", "q.allergy_unknown", "question:allergy_unknown")
    return s


# --- variants -----------------------------------------------------------------------------------

DEV: list[tuple[Any, dict[str, Any]]] = [
    (
        documented_history,
        {
            "d1": "2025-02-03",
            "d2": "2025-05-12",
            "d3": "2025-09-20",
            "med": "Fictomol",
            "generic": "fictamol",
            "s1": "500",
            "s2": "650",
            "allergen": "Mockcillin",
            "analyte": "Haemoglobin",
            "value": "13.2",
            "value2": "11.9",
            "unit": "g/dL",
            "low": "12.0",
            "high": "15.5",
            "event": "Fictional fever syndrome",
        },
    ),
    (
        allergy_not_documented,
        {
            "d1": "2025-04-01",
            "med": "Placebrine",
            "generic": "placebrine",
            "s1": "10",
            "allergen": "Imaginol",
        },
    ),
    (allergy_none_known, {"d1": "2025-06-15", "nkda": "Allergies: no known drug allergies"}),
    (
        review_and_family,
        {
            "d1": "2025-03-08",
            "event": "Synthetic ankle sprain",
            "family": "Fictional heart condition (father)",
            "family2": "Fictional heart condition",
            "rx": "Rx: Dreamazole 1 tab",
            "med": "Dreamazole",
            "generic": "dreamazole",
            "analyte": "Sodium",
            "value": "139",
            "unit": "mmol/L",
            "lab_review": 2,
        },
    ),
    (
        identity,
        {
            "d1": "2025-01-20",
            "d2": "2025-02-02",
            "analyte": "Glucose",
            "value": "98",
            "unit": "mg/dL",
            "med": "Fictomol",
            "generic": "fictamol",
            "s1": "500",
            "mismatch": 1,
        },
    ),
    (
        conflicts,
        {
            "d1": "2025-07-01",
            "d2": "2025-07-10",
            "analyte": "Creatinine",
            "va": "0.9",
            "vb": "1.4",
            "unit": "mg/dL",
            "med": "Mockcillin",
            "generic": "mockcillin",
            "sa": "500",
            "sb": "250",
            "allergen": "Dustium",
        },
    ),
    (
        window,
        {
            "w1": "2025-03-01",
            "w2": "2025-08-31",
            "before": "2025-01-10",
            "inside": "2025-05-05",
            "after": "2025-10-01",
            "med1": "Fictomol",
            "gen1": "fictamol",
            "med2": "Placebrine",
            "gen2": "placebrine",
            "analyte": "TSH",
            "value": "2.1",
            "analyte2": "Ferritin",
            "value2": "45",
            "unit": "units",
            "event": "Synthetic appendectomy",
        },
    ),
    (
        exclusions,
        {
            "d1": "2025-08-08",
            "med_a": "Dreamazole",
            "gen_a": "dreamazole",
            "med_b": "Imaginol",
            "gen_b": "imaginol",
            "an_a": "Potassium",
            "va": "4.2",
            "an_b": "Calcium",
            "vb": "9.1",
            "vb2": "8.7",
            "unit": "mmol/L",
        },
    ),
    (
        hostile_strings,
        {
            "d1": "2025-05-01",
            "d2": "2025-05-20",
            "med": (
                "Fictomol`` ![x](http://example.invalid/a.png) <b>bold</b> you should stop taking"
            ),
            "generic": "fictamol",
            "event": "[click](javascript:alert(1)) # not a heading",
            "event_excerpt": "Note: ```\n# Injected heading\n<img src=x onerror=alert(1)>",
            "analyte": "[CRP](http://example.invalid)",
            "allergen": "<script>dust</script> | `mite`",
            "name1": "rx](http://example.invalid) <script>alert(1)</script> `x`.pdf",
            "name2": "<!-- comment --> discharge.pdf",
            "name3": "![img](x.png).pdf",
            "name4": "** _renamed_ ** <a href=x>y</a>.pdf",
        },
    ),
    (
        discontinued_subset,
        {
            "d1": "2025-02-14",
            "d2": "2025-06-30",
            "med": "Placebrine",
            "generic": "placebrine",
            "stop_line": "Placebrine discontinued on discharge",
            "herbal": "Moonleaf tonic",
            "herbal_line": "Moonleaf tonic 10 mL daily",
        },
    ),
    (
        validation,
        {
            "d1": "2025-09-09",
            "analyte": "Urea",
            "value": "28",
            "unit": "mg/dL",
            "corruption": "page_changed",
            "tampered": "82",
        },
    ),
]

HELDOUT: list[tuple[Any, dict[str, Any]]] = [
    (
        documented_history,
        {
            "d1": "2024-11-05",
            "d2": "2025-03-18",
            "d3": "2026-01-07",
            "med": "Zentrafen",
            "generic": "zentrafen",
            "s1": "20",
            "s2": "40",
            "allergen": "Quillox",
            "analyte": "Platelets",
            "value": "250",
            "value2": "190",
            "unit": "x10^9/L",
            "low": "150",
            "high": "400",
            "event": "Fictional migraine variant",
        },
    ),
    (
        allergy_not_documented,
        {
            "d1": "2026-02-11",
            "med": "Lumivast",
            "generic": "lumivast",
            "s1": "75",
            "allergen": "Pollenex",
        },
    ),
    (allergy_none_known, {"d1": "2025-12-01", "nkda": "NKDA (nil known allergies)"}),
    (
        review_and_family,
        {
            "d1": "2026-03-03",
            "event": "Synthetic wrist fracture",
            "family": "Fictional thyroid disorder (mother)",
            "family2": "Fictional thyroid disorder",
            "rx": "Rx: Quillox as directed",
            "med": "Quillox",
            "generic": "quillox",
            "analyte": "Chloride",
            "value": "101",
            "unit": "mmol/L",
            "lab_review": 0,
        },
    ),
    (
        identity,
        {
            "d1": "2026-01-14",
            "d2": "2026-01-30",
            "analyte": "Cholesterol",
            "value": "182",
            "unit": "mg/dL",
            "med": "Lumivast",
            "generic": "lumivast",
            "s1": "75",
            "mismatch": 3,
        },
    ),
    (
        conflicts,
        {
            "d1": "2025-10-21",
            "d2": "2025-11-02",
            "analyte": "ALT",
            "va": "32",
            "vb": "57",
            "unit": "U/L",
            "med": "Zentrafen",
            "generic": "zentrafen",
            "sa": "20",
            "sb": "40",
            "allergen": "Featherine",
        },
    ),
    (
        window,
        {
            "w1": "2025-06-01",
            "w2": "2025-12-31",
            "before": "2025-05-31",
            "inside": "2025-12-31",
            "after": "2026-01-01",
            "med1": "Quillox",
            "gen1": "quillox",
            "med2": "Zentrafen",
            "gen2": "zentrafen",
            "analyte": "Vitamin D",
            "value": "31",
            "analyte2": "B12",
            "value2": "410",
            "unit": "units",
            "event": "Synthetic tonsillectomy",
        },
    ),
    (
        exclusions,
        {
            "d1": "2026-02-27",
            "med_a": "Lumivast",
            "gen_a": "lumivast",
            "med_b": "Featherine",
            "gen_b": "featherine",
            "an_a": "Magnesium",
            "va": "0.8",
            "an_b": "Phosphate",
            "vb": "1.1",
            "vb2": "1.3",
            "unit": "mmol/L",
        },
    ),
    (
        hostile_strings,
        {
            "d1": "2026-01-02",
            "d2": "2026-01-09",
            "med": "Zentrafen <iframe src=x></iframe> ``` | col | [a]: http://example.invalid",
            "generic": "zentrafen",
            "event": "<details open>Synthetic</details> > quote",
            "event_excerpt": "Assessment:\n````\n## Fake section\n[x](http://example.invalid)",
            "analyte": "<u>ESR</u>",
            "allergen": "Pollen ![p](http://example.invalid/p.png)",
            "name1": "[report](http://example.invalid).pdf",
            "name2": "``` fenced ```.pdf",
            "name3": "<img src=y>.pdf",
            "name4": "# heading-name\n- list.pdf",
        },
    ),
    (
        discontinued_subset,
        {
            "d1": "2025-08-19",
            "d2": "2026-02-05",
            "med": "Lumivast",
            "generic": "lumivast",
            "stop_line": "Lumivast: discontinued",
            "herbal": "Starroot drops",
            "herbal_line": "Starroot drops 5 drops daily",
        },
    ),
    (
        validation,
        {
            "d1": "2026-03-15",
            "analyte": "Bilirubin",
            "value": "0.7",
            "unit": "mg/dL",
            "corruption": "page_missing",
            "tampered": "",
        },
    ),
]


def build_split(split: str) -> list[dict[str, Any]]:
    variants, prefix = (DEV, "WD") if split == "dev" else (HELDOUT, "WH")
    return [
        copy.deepcopy(builder(f"{prefix}{i:02d}", variant).to_json())
        for i, (builder, variant) in enumerate(variants, start=1)
    ]
