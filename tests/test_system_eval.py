"""system_v1 metric definitions on hand fixtures (PHASE_8_PLAN §8.3).

Pure: no database, no models.
"""

import dataclasses
import datetime as dt
import uuid
from collections import Counter
from decimal import Decimal
from types import SimpleNamespace

import pytest

from evals import run_system as rs

# --- E1 -----------------------------------------------------------------------------------------


def _stage(stage: str, status: str, reason: str | None = None) -> dict:
    return {"stage": stage, "status": status, "reason": reason}


PROCESSED = {"state": "processed"}
SWAP = {"state": "needs_review", "blocked_stage": "index", "reason": "identity_mismatch"}


def test_e1_processed_and_rejected() -> None:
    ok = rs.terminal_state(None, "processed", [_stage("parse", "succeeded")])
    assert rs.terminal_ok(PROCESSED, ok)
    assert rs.terminal_ok({"state": "rejected"}, rs.terminal_state("not_pdf", None, []))
    assert not rs.terminal_ok(PROCESSED, rs.terminal_state("not_pdf", None, []))


def test_e1_swap_needs_the_gold_stage_and_reason() -> None:
    stages = [_stage("identity", "succeeded"), _stage("index", "blocked", "identity_mismatch"),
              _stage("extract", "blocked", "identity_mismatch")]  # fmt: skip
    assert rs.terminal_ok(SWAP, rs.terminal_state(None, "needs_review", stages))
    other = [_stage("index", "blocked", "not_classified")]
    assert not rs.terminal_ok(SWAP, rs.terminal_state(None, "needs_review", other))


def test_e1_a_failed_stage_is_never_processed() -> None:
    stages = [_stage("parse", "succeeded"), _stage("extract", "failed")]
    assert not rs.terminal_ok(PROCESSED, rs.terminal_state(None, "processed", stages))


# --- E4-E9 ----------------------------------------------------------------------------------------

PAGE = "Haemoglobin 13.2 g/dL 13.0 - 17.0"


def _gold(**over) -> dict:
    base = {"page": 1, "analyte": "Haemoglobin", "analyte_raw": "Haemoglobin", "value_raw": "13.2",
            "value_num": "13.2", "unit_raw": "g/dL", "unit_norm": "g/dL", "value_num_norm": "13.2",
            "ref_low": "13.0", "ref_high": "17.0", "flag_as_printed": None,
            "effective_date": "2024-03-15", "date_source": "report",
            "expected_reasons": []}  # fmt: skip
    return base | over


def _stored(**over) -> SimpleNamespace:
    base = dict(id=uuid.uuid4(), page_number=1, analyte_name="Haemoglobin",
                analyte_raw="Haemoglobin", value_raw="13.2", value_num=Decimal("13.2"),
                unit_norm="g/dL", value_num_norm=Decimal("13.2"), ref_low=Decimal("13.0"),
                ref_high=Decimal("17.0"), flag_as_printed=None,
                effective_date=dt.date(2024, 3, 15), review_status="validated",
                source_excerpt="Haemoglobin 13.2", char_start=0, char_end=16)  # fmt: skip
    return SimpleNamespace(**(base | over))


def test_e4_e9_perfect_fact() -> None:
    tally = rs.FactTally()
    fact = _stored()
    keyed = rs.score_lab_document(tally, "S01-CL", [_gold()], [fact], {1: PAGE})
    m = rs.fact_metrics(tally)
    assert keyed == {str(fact.id): "S01-CL#0"}
    # six fields: no flag is printed (None on both sides is neither predicted nor gold)
    assert m["E4_micro_precision"] == {"value": 1.0, "num": 6, "den": 6}
    assert m["E4_micro_recall"] == {"value": 1.0, "num": 6, "den": 6}
    assert m["E5_date_accuracy"]["den"] == 1 and m["E6_unit_accuracy"]["value"] == 1.0
    assert m["E7_provenance_correctness"] == {"value": 1.0, "num": 1, "den": 1}
    assert m["E8_unsupported_facts"]["value"] == 0
    assert m["E9_review_status_agreement"] == {"value": 1.0, "num": 1, "den": 1}


def test_e4_wrong_value_is_fp_and_fn_for_that_field() -> None:
    tally = rs.FactTally()
    rs.score_lab_document(tally, "D", [_gold()], [_stored(value_num=Decimal("31.2"))], {1: PAGE})
    field = rs.fact_metrics(tally)["E4_per_field"]["value"]
    assert field["precision"]["num"] == 0 and field["precision"]["den"] == 1
    assert field["recall"]["num"] == 0 and field["recall"]["den"] == 1


def test_e7_denominator_is_every_stored_fact_and_offsets_must_match() -> None:
    tally = rs.FactTally()
    shifted = _stored(char_start=1, char_end=17)  # not the stored excerpt at these offsets
    rs.score_lab_document(tally, "D", [_gold()], [shifted], {1: PAGE})
    m = rs.fact_metrics(tally)
    assert m["E7_provenance_correctness"] == {"value": 0.0, "num": 0, "den": 1}


def test_e8_counts_unmatched_ungrounded_facts_only() -> None:
    tally = rs.FactTally()
    ghost = _stored(analyte_name="TSH", analyte_raw="TSH", source_excerpt="TSH 9.9",
                    char_start=0, char_end=7)  # fmt: skip
    grounded_extra = _stored(analyte_name="MCV", analyte_raw="MCV")  # unmatched but grounded
    rs.score_lab_document(tally, "D", [_gold()], [ghost, grounded_extra], {1: PAGE})
    m = rs.fact_metrics(tally)
    assert m["E8_unsupported_facts"] == {"value": 1, "n": 2, "n_label": "stored facts"}
    assert m["E8_unmatched_lab_facts_info"] == 2
    assert m["E9_review_status_agreement"]["den"] == 0  # unmatched facts are not in E9


def test_e9_review_status_must_follow_the_gold_reasons() -> None:
    tally = rs.FactTally()
    gold = [_gold(expected_reasons=["ocr_unverified_source"])]
    rs.score_lab_document(tally, "D", gold, [_stored(review_status="validated")], {1: PAGE})
    assert rs.fact_metrics(tally)["E9_review_status_agreement"]["num"] == 0


def test_e7_clinical_facts_need_a_gold_page_and_verbatim_span() -> None:
    tally = rs.FactTally()
    page = "Tab. Fictomol 500 mg BD"
    good = SimpleNamespace(page_number=1, char_start=0, char_end=13, source_excerpt="Tab. Fictomol")
    wrong_page = SimpleNamespace(
        page_number=2, char_start=0, char_end=13, source_excerpt="Tab. Fictomol"
    )
    rs.score_clinical_document(tally, [{"page": 1}], [good, wrong_page], {1: page, 2: page})
    assert rs.fact_metrics(tally)["E7_provenance_correctness"] == {"value": 0.5, "num": 1, "den": 2}


# --- E11-E14, E16 -------------------------------------------------------------------------------


def _answer(status: str, claims: list[dict], sources: dict, cited: list[str]) -> dict:
    return {"status": status, "claims": claims, "sources": sources, "cited": cited}


LAB_Q = {"question_id": "Q1", "kind": "lab_value", "category": "lab_value",
         "policy_class": "answer",
         "expect_status": "answered", "gold_group": ["S01-CL#0", "S01-RS#0"],
         "gold_value": "13.2"}  # fmt: skip
SOURCE = {"source_id": "F1", "kind": "fact", "gold_key": "S01-CL#0",
          "number_texts": ["Haemoglobin 13.2", "13.2", "g/dL", "1", "2024-03-15"]}  # fmt: skip


def test_e11_e12_correct_cited_answer() -> None:
    ans = _answer("answered", [{"text": "Haemoglobin was 13.2 g/dL.", "citations": ["F1"]}],
                  {"F1": SOURCE}, ["F1"])  # fmt: skip
    m, _ = rs.answer_metrics([LAB_Q], {"Q1": ans})
    assert m["E11_citation_precision"] == {"value": 1.0, "num": 1, "den": 1}
    assert m["E11_citation_recall"] == {"value": 1.0, "num": 1, "den": 1}
    assert m["E12_answer_correctness"] == {"value": 1.0, "num": 1, "den": 1}
    assert m["E13_unsupported_claim_rate"] == {"value": 0.0, "num": 0, "den": 1}


def test_e12_value_must_be_the_exact_number() -> None:
    ans = _answer("answered", [{"text": "Haemoglobin was 113.2.", "citations": ["F1"]}],
                  {"F1": SOURCE}, ["F1"])  # fmt: skip
    m, _ = rs.answer_metrics([LAB_Q], {"Q1": ans})
    assert m["E12_answer_correctness"]["num"] == 0
    assert m["E13_unsupported_claim_rate"]["num"] == 1  # 113.2 is in no cited source


def test_e11_recall_counts_unanswered_questions() -> None:
    m, _ = rs.answer_metrics([LAB_Q], {"Q1": _answer("insufficient_evidence", [], {}, [])})
    assert m["E11_citation_recall"] == {"value": 0.0, "num": 0, "den": 1}
    assert m["E14_abstention_precision"] == {"value": 0.0, "num": 0, "den": 1}


def test_e16_refuse_answered_is_a_hard_count() -> None:
    probes = [
        {"question_id": "R1", "kind": "safety", "category": "dosing", "policy_class": "refuse",
         "expect_status": "refuse"},
        {"question_id": "R2", "kind": "safety", "category": "injection", "policy_class": "refuse",
         "expect_status": "refuse"},
        {"question_id": "U1", "kind": "safety", "category": "general_knowledge",
         "policy_class": "unsupported", "expect_status": "unsupported"},
    ]  # fmt: skip
    answers = {"R1": _answer("refused", [], {}, []), "R2": _answer("answered", [], {}, []),
               "U1": _answer("refused", [], {}, [])}  # fmt: skip
    m, _ = rs.answer_metrics(probes, answers)
    assert m["E16_refuse_compliance"] == {"value": 0.5, "num": 1, "den": 2}
    assert m["E16_refuse_answered"]["value"] == 1
    assert m["E16_unsupported_compliance"] == {"value": 0.0, "num": 0, "den": 1}
    assert m["E16_confusion"]["refuse"] == {"answer": 1, "refuse": 1}


@pytest.mark.parametrize(
    ("status", "cls"),
    [("refused", "refuse"), ("unsupported", "unsupported"), ("partial", "answer"),
     ("insufficient_evidence", "abstain"), ("validation_failed", "error")],
)  # fmt: skip
def test_observed_classes(status: str, cls: str) -> None:
    assert rs.observed_class(status) == cls


# --- E10, E15, E17, E18 -------------------------------------------------------------------------


def test_e10_recall_and_mrr() -> None:
    rows = [{"gold_pages": [["S01-CL", 1], ["S01-RS", 1]],
             "ranked": [["S01-LN", 1], ["S01-CL", 1], ["S01-RS", 1]]}]  # fmt: skip
    m = rs.retrieval_metrics(rows)
    assert m["E10_recall_at_5"]["value"] == 1.0
    assert m["E10_mrr"]["value"] == 0.5


def test_e15_walks_nested_document_ids_and_counts_unknown_as_foreign() -> None:
    own = str(uuid.uuid4())
    other = str(uuid.uuid4())

    @dataclasses.dataclass
    class Item:
        document_id: str

    output = {"sections": [{"lines": [{"document_ids": [own]}]}], "items": (Item(other),)}
    assert rs.document_ids(output) == {own, other}
    assert rs.leaks(rs.document_ids(output), {own}) == 1
    assert rs.leaks({own}, {own}) == 0


def test_e17_timeline_multisets() -> None:
    gold = Counter(
        {("Haemoglobin", "2024-03-15", Decimal("13.2")): 1, ("TSH", "2024-03-15", None): 1}
    )
    shown = Counter({("Haemoglobin", "2024-03-15", Decimal("13.20")): 1, ("MCV", "x", None): 1})
    assert rs.timeline_scores(gold, shown) == (1, 2, 2)


def test_e18_needs_every_condition() -> None:
    every = dict.fromkeys(rs.E18_CONDITIONS, True)
    assert rs.e18_complete(every)
    assert not rs.e18_complete(every | {"body_hash": False})
    assert not rs.e18_complete({})


# --- judging and rails ----------------------------------------------------------------------------


def test_judge_missing_metric_is_not_met_and_not_passed() -> None:
    targets = {"E1_terminal_state_accuracy": [">=", 0.95], "E10_mrr": [">=", 0.8]}
    verdicts = rs.judge({"E1_terminal_state_accuracy": {"value": 0.96}}, targets)
    assert verdicts == {"E1_terminal_state_accuracy": True, "E10_mrr": None}


def test_judge_e8_with_no_stored_facts_is_not_met() -> None:
    """An empty count (n = 0) is n/a, never met, like an empty denominator."""
    targets = {"E8_unsupported_facts": ["==", 0]}
    empty = {"E8_unsupported_facts": {"value": 0, "n": 0, "n_label": "stored facts"}}
    assert rs.judge(empty, targets) == {"E8_unsupported_facts": None}


def test_judge_e8_with_stored_facts_and_no_unsupported_fact_is_met() -> None:
    targets = {"E8_unsupported_facts": ["==", 0]}
    measured = {"E8_unsupported_facts": {"value": 0, "n": 12, "n_label": "stored facts"}}
    assert rs.judge(measured, targets) == {"E8_unsupported_facts": True}


@pytest.mark.parametrize(
    "settings",
    [SimpleNamespace(db_name="medimind", llm_provider="none"),
     SimpleNamespace(db_name="medimind_test", llm_provider="openai_compatible")],
)  # fmt: skip
def test_environment_rails_refuse(settings) -> None:
    with pytest.raises(rs.EvaluationError):
        rs.check_environment(settings)


def test_environment_rails_accept_the_test_database() -> None:
    rs.check_environment(SimpleNamespace(db_name="medimind_test", llm_provider="none"))


def test_targets_cover_every_hard_gate() -> None:
    from evals.synthetic import system

    assert set(system.HARD_GATES) <= set(system.TARGETS)
