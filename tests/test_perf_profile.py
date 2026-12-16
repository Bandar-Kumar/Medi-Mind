"""Performance profile aggregation (Phase 8 WS5): pure; no database, models or timing runs."""

from evals import run_perf


def test_summary_nearest_rank_and_empty() -> None:
    assert run_perf.summary([]) == {"n": 0, "p50": None, "p95": None, "max": None}
    s = run_perf.summary([1.0, 2.0, 3.0, 4.0])
    assert s == {"n": 4, "p50": 2.0, "p95": 4.0, "max": 4.0}


def test_stage_profile_counts_succeeded_stages_only() -> None:
    state = {
        "documents": {
            "S01-CL": {"stages": [
                {"stage": "parse", "status": "succeeded", "duration_ms": 6000},
                {"stage": "index", "status": "succeeded", "duration_ms": 500},
            ]},
            "S01-LN": {"stages": [
                {"stage": "parse", "status": "already_done", "duration_ms": 1},
                {"stage": "index", "status": "blocked", "duration_ms": 2},
            ]},
            "S01-BAD": {"stages": []},
        }
    }  # fmt: skip
    profile = run_perf.stage_profile(state, {"S01-CL": 3, "S01-LN": 1, "S01-BAD": 0})
    assert profile["P1_parse_seconds_per_page"]["n"] == 1
    assert profile["P1_parse_seconds_per_page"]["p50"] == 2.0
    assert profile["P2_stage_seconds"]["index"]["n"] == 1
    assert profile["P2_stage_seconds"]["extract"]["n"] == 0


def test_timed_reports_wall_time_and_heap_peak() -> None:
    seconds, peak = run_perf.timed(lambda: [0] * 10_000)
    assert seconds >= 0 and peak > 0
