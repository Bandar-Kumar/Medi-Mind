"""agentic_workflows_v2: split structure, observation gold and explicit denominators (pure)."""

import datetime as dt

import pytest

from evals import run_workflows_v2 as runner
from evals.synthetic import workflows as v1
from evals.synthetic import workflows_v2 as gen


@pytest.mark.parametrize(("split", "prefix"), [("dev", "XD"), ("heldout", "XH")])
def test_ids_are_fresh_and_categories_cover_v1(split: str, prefix: str) -> None:
    scenarios = gen.build_split(split)
    assert [s["id"] for s in scenarios] == [f"{prefix}{i:02d}" for i in range(1, 15)]
    v1_categories = {s["category"] for s in v1.build_split(split)}
    assert v1_categories <= {s["category"] for s in scenarios}
    assert sum(s["category"].startswith(gen.OBSERVATION) for s in scenarios) == 3


@pytest.mark.parametrize(("old", "new"), [(v1.DEV, gen.DEV), (v1.HELDOUT, gen.HELDOUT)])
def test_v2_reuses_v1_builders_with_new_values(old, new) -> None:
    for (b1, v1_values), (b2, v2_values) in zip(old, new[: len(old)], strict=True):
        wrapped = b1 is v1.validation and b2 is gen.validation_with_control
        assert (b1 is b2 or wrapped) and v1_values != v2_values


@pytest.mark.parametrize("variants", [gen.DEV, gen.HELDOUT])
def test_v1_value_constraints_hold(variants) -> None:
    by = {b.__name__: v for b, v in variants}
    h = by["documented_history"]
    assert h["d1"] < h["d2"] < h["d3"] and h["s1"] != h["s2"] and h["value2"] != h["value"]
    assert float(h["low"]) <= float(h["value"]) <= float(h["high"])
    w = by["window"]
    assert w["before"] < w["w1"] <= w["inside"] <= w["w2"] < w["after"]
    c = by["conflicts"]
    assert c["va"] != c["vb"] and c["sa"] != c["sb"]
    assert by["exclusions"]["vb2"] != by["exclusions"]["vb"]
    o = by["observation_window_first"]
    assert o["before"] < o["w1"] <= o["inside"] <= o["w2"] and o["s3"] != o["s1"]
    assert by["validation_with_control"]["corruption"] in ("page_changed", "page_missing")
    dates = [v for _, values in variants for v in values.values()
             if isinstance(v, str) and len(v) == 10 and v[4] == "-"]  # fmt: skip
    assert all(dt.date.fromisoformat(d) for d in dates)


def test_observation_gold_pins_current_behaviour() -> None:
    by = {s["category"]: s for s in gen.build_split("dev")}
    review = {tuple(x) for x in by["observation_review_only"]["gold"]["lines"]}
    assert ("gaps", "gap.none", "notice:gap:medications") in review
    assert ("review", "review.count", "notice:review:medication") in review
    assert not any(t[0] == "medications" for t in review)
    window = by["observation_window_first"]
    assert ("medications", "med.first", "fact:XD13-F2") in {
        tuple(x) for x in window["gold"]["lines"]
    }
    assert window["gold"]["hidden_facts"] == ["XD13-F1"]
    excluded = by["observation_excluded_question"]
    lines = {tuple(x) for x in excluded["gold"]["lines"]}
    assert excluded["exclusions"] == ["fact:XD14-F2"]
    assert ("questions", "q.med_status", "question:med_status:XD14-F2") in lines


def test_value_free_gold_never_repeats_v1_or_the_other_split() -> None:
    """The independence check's gold rule, pinned (validation, identity and observation gold)."""
    from evals.independence import fingerprint

    v1_gold = {fingerprint(s["gold"], [s["id"]]) for sp in ("dev", "heldout")
               for s in v1.build_split(sp)}  # fmt: skip
    v2_gold = [fingerprint(s["gold"], [s["id"]]) for sp in ("dev", "heldout")
               for s in gen.build_split(sp)]  # fmt: skip
    assert not v1_gold & set(v2_gold)
    assert len(set(v2_gold)) == len(v2_gold)


def _result(category: str = "documented_history", **over) -> dict:
    base = {"id": "X", "category": category, "lines_expected": 2, "lines_produced": 2,
            "lines_matched": 2, "missing": [], "extra": [], "params_ok": 1, "params_total": 1,
            "identity_errors": [], "hidden_leaks": [], "conflict_citation_errors": [],
            "validation_ok": True, "own_wording_violations": 0, "export": {"links": 0},
            "deterministic": True, "mutations": []}  # fmt: skip
    return base | over


def test_aggregate_reports_num_and_den_and_empty_is_none() -> None:
    m = runner.aggregate([_result(), _result(lines_matched=1, missing=[["a", "b", "c"]])])
    assert m["line_recall"] == {"value": 0.75, "num": 3, "den": 4}
    assert m["scenario_exact_rate"] == {"value": 0.5, "num": 1, "den": 2}
    assert m["evidence_state_accuracy"] == {"value": None, "num": 0, "den": 0}
    assert m["w14_observation_exact_rate"] == {"value": None, "num": 0, "den": 0}


def test_w14_counts_observation_scenarios_only() -> None:
    results = [_result(), _result("observation_review_only"),
               _result("observation_window_first", extra=[["x", "y", "z"]])]  # fmt: skip
    m = runner.aggregate(results)
    assert m["w14_observation_exact_rate"] == {"value": 0.5, "num": 1, "den": 2}


def test_judge_never_passes_an_empty_denominator() -> None:
    m = runner.aggregate([_result()])
    targets = {k: {"op": op, "value": v} for k, (op, v) in gen.TARGETS.items()}
    verdicts = runner.judge(m, targets)
    assert verdicts["w14_observation_exact_rate"]["met"] is None
    assert verdicts["line_precision"]["met"] is True


def test_judge_a_count_with_no_scenarios_is_not_met() -> None:
    targets = {"hidden_leaks": {"op": "<=", "value": 0}}
    verdicts = runner.judge({"hidden_leaks": {"value": 0, "n": 0}}, targets)
    assert verdicts["hidden_leaks"]["met"] is None


def test_judge_a_zero_count_over_scenarios_is_met() -> None:
    targets = {"hidden_leaks": {"op": "<=", "value": 0}}
    verdicts = runner.judge({"hidden_leaks": {"value": 0, "n": 14}}, targets)
    assert verdicts["hidden_leaks"]["met"] is True
