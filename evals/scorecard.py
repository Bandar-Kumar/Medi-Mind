"""Consolidated evaluation scorecard (Phase 8 WS1; PHASE_8_PLAN §5 WS1).

    uv run python -m evals.scorecard --out-dir evals/reports/phase8

A PURE READER. It reads the existing held-out (and regression) reports, their datasets' manifests
and their completion markers, and writes ``scorecard.json`` and ``scorecard.md`` to ``--out-dir``
(refusing to overwrite). It never runs an evaluation, never rewrites a report or marker, and never
touches ``data/`` or ``evals/work/``.

For every suite it records: dataset version, split, the report file and its SHA-256, the marker
state, the code or rule digest the report states, the run date when the report states one, n, and
each headline metric with its pre-registered target and whether it was met, exactly as the report
states them. A value the report does not contain is "not recorded", never inferred.

Also written:
- the metric-coverage audit against ARCHITECTURE §13 ("measured in X", "not applicable",
  "not measured");
- the held-out guard inventory of the existing runners (documented, never modified; ADR-047);
- the standing limitations (same-author synthetic data; not a blind or clinical validation).
"""

import argparse
import hashlib
import json
import sys
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
REPORTS = ROOT / "evals" / "reports"
DATA = ROOT / "data" / "synthetic"
WORK = ROOT / "evals" / "work"
NOT_RECORDED = "not recorded"
SMALL_SAMPLE = 30  # proportions with n below this are flagged "small sample" (PHASE_8_PLAN §8.3)

LIMITATIONS = (
    "Every dataset is synthetic and fictional. The generators, the gold labels, the rules and the "
    "code were written by one author; no result is a blind, independent or clinical validation.",
    "Sample sizes are small, so every proportion has wide uncertainty; n is shown for each suite.",
    "Results describe the code at the digest or rule version each report states. Several suites "
    "were measured before later code changes; a report is evidence only for the version it names.",
    "The copilot measurements use the extractive generator; no real LLM was measured (ADR-024).",
    "Retrieval abstention recall (R1.8, 0.375) is a documented weakness, not a tuned result.",
)


@dataclass(frozen=True)
class Metric:
    name: str
    value: Any
    target: str = NOT_RECORDED
    met: bool | None = None


@dataclass(frozen=True)
class SuiteRow:
    suite: str
    component: str
    split: str
    dataset_version: str
    report: str
    report_sha256: str
    marker: str  # "present", "absent" or "not applicable"
    guard: str  # marker timing of the runner that produced the report
    digest: str
    run_at: str
    n: str
    metrics: tuple[Metric, ...]
    notes: tuple[str, ...] = field(default_factory=tuple)


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _load(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def _op_text(target: Any) -> str:
    if isinstance(target, (list, tuple)) and len(target) == 2:
        return f"{target[0]} {target[1]}"
    return str(target)


def targets_from(report: dict[str, Any]) -> list[Metric]:
    """Normalize the four target shapes the existing runners write."""
    out: list[Metric] = []
    if "judgement" in report:  # run_workflows: {name: {target, measured, met}}
        for name, j in sorted(report["judgement"].items()):
            out.append(Metric(name, j["measured"], str(j["target"]), bool(j["met"])))
        return out
    targets = report.get("targets")
    if not isinstance(targets, dict):
        return out
    met_map = report.get("targets_met", {})
    metrics = report.get("metrics", {})
    for name, t in sorted(targets.items()):
        if isinstance(t, dict):  # copilot / extraction: {value, target, met}
            out.append(Metric(name, t.get("value"), _op_text(t.get("target")), t.get("met")))
        else:  # clinical / longitudinal: [op, value] + targets_met + metrics
            out.append(Metric(name, metrics.get(name), _op_text(t), met_map.get(name)))
    return out


# --- per-suite readers ---------------------------------------------------------------------------


def _classification() -> SuiteRow:
    path = REPORTS / "doctype_v0" / "classification_heldout_rules_v2.json"
    r = _load(path)
    m = r["metrics"]
    return SuiteRow(
        "doctype_v0", "Classification (rules v2)", "heldout", r["dataset_version"],
        path.relative_to(ROOT).as_posix(), _sha(path),
        _marker(REPORTS / "doctype_v0" / "classification_heldout.done"),
        "marker written before evaluating", "rules_version 2", NOT_RECORDED,
        f"{m['documents']} documents",
        (
            Metric("accuracy", m["accuracy"]),
            Metric("unknown_rate", m["unknown_rate"]),
            Metric("decided_accuracy", m["decided_accuracy"]),
            Metric("lab_report_precision", m["lab_report_precision"]),
            Metric("lab_report_recall", m["lab_report_recall"]),
        ),
    )  # fmt: skip


def _extraction() -> SuiteRow:
    path = REPORTS / "extract_v0" / "extraction_heldout_lab-rules-2.json"
    r = _load(path)
    alls = r["metrics"]["all"]
    extra = (
        Metric("provenance_accuracy (all)", alls["provenance_accuracy"]),
        Metric("entity_recall (all)", alls["entity_recall"]),
        Metric("fully_correct_recall (all)", alls["fully_correct_recall"]),
        *(Metric(f"hard_gate {k}", v, "<= 0", v == 0) for k, v in r["hard_gates"].items()),
    )
    return SuiteRow(
        "extract_v0", "Lab extraction (lab-rules-2)", "heldout", r["dataset_version"],
        path.relative_to(ROOT).as_posix(), _sha(path),
        _marker(REPORTS / "extract_v0" / "extraction_heldout.done"),
        "marker written before evaluating",
        f"extraction_source_sha256 {r['versions']['extraction_source_sha256'][:12]}",
        NOT_RECORDED, f"{len(r['documents'])} documents",
        (*targets_from(r), *extra),
    )  # fmt: skip


def _identity(version: str) -> SuiteRow:
    path = REPORTS / version / "identity_heldout_rules_v2.json"
    r = _load(path)
    m = r["metrics"]
    metrics = [
        Metric(
            "false_matches_on_swapped_profiles",
            m["false_matches_on_swapped_profiles"],
            "<= 0",
            m["false_matches_on_swapped_profiles"] == 0,
        ),
        Metric("own_profile_false_mismatches", m["own_profile_false_mismatches"]),
    ]
    if "accuracy" in m:
        metrics.append(Metric("accuracy", m["accuracy"]))
    if "unknown_rate" in m:
        metrics.append(Metric("unknown_rate (all pairs)", m["unknown_rate"]["all"]))
    if "own_profile_agreement" in m:
        metrics.append(Metric("own_profile_agreement", m["own_profile_agreement"]))
    return SuiteRow(
        version, "Identity verification (rules v2)", "heldout", r["dataset_version"],
        path.relative_to(ROOT).as_posix(), _sha(path),
        _marker(REPORTS / version / "identity_heldout.done"),
        "marker written before evaluating", f"rules_version {r['rules_version']}", NOT_RECORDED,
        f"{m['documents']} documents, {m['pairs']} document-profile pairs", tuple(metrics),
    )  # fmt: skip


def _clinical() -> SuiteRow:
    path = REPORTS / "clinical_v1" / "clinical_heldout.json"
    r = _load(path)
    gates = tuple(Metric(f"hard_gate {k}", v, "<= 0", v == 0) for k, v in r["hard_gates"].items())
    return SuiteRow(
        "clinical_v1", "Clinical documents (Phase 6)", "heldout", r["dataset"],
        path.relative_to(ROOT).as_posix(), _sha(path),
        _marker(REPORTS / "clinical_v1" / "clinical_heldout.done"),
        "marker written before evaluating",
        f"clinical_source_sha256 {r['versions']['clinical_source_sha256'][:12]}", NOT_RECORDED,
        f"{r['patients']} patients, {r['documents']} documents", (*targets_from(r), *gates),
    )  # fmt: skip


def _clinical_safety() -> SuiteRow:
    path = REPORTS / "clinical_safety_v1" / "safety_regression.json"
    r = _load(path)
    return SuiteRow(
        "clinical_safety_v1", "Clinical safety regression probes", "regression (no held-out)",
        "clinical_safety_v1", path.relative_to(ROOT).as_posix(), _sha(path), "not applicable",
        "not applicable (regression suite)", NOT_RECORDED, NOT_RECORDED,
        f"{r['probes_total']} probes; {r['frozen_phase5_questions']} frozen Phase 5 questions",
        (
            Metric("probes_ok", f"{r['probes_ok']}/{r['probes_total']}", "all",
                   r["probes_ok"] == r["probes_total"]),
            Metric("audit_bypass_answered", r["audit_bypass_answered"], "<= 0",
                   r["audit_bypass_answered"] == 0),
            Metric("citations_ok", r["citations_ok"], "true", bool(r["citations_ok"])),
        ),
    )  # fmt: skip


def _longitudinal() -> SuiteRow:
    path = REPORTS / "longitudinal_v0" / "longitudinal_heldout.json"
    r = _load(path)
    return SuiteRow(
        "longitudinal_v0", "Longitudinal timeline, trends, duplicates", "heldout", r["dataset"],
        path.relative_to(ROOT).as_posix(), _sha(path),
        _marker(REPORTS / "longitudinal_v0" / "longitudinal_heldout.done"),
        "marker written after the report", NOT_RECORDED, NOT_RECORDED,
        f"{len(r['patients'])} patients", tuple(targets_from(r)),
    )  # fmt: skip


def _retrieval() -> SuiteRow:
    path = REPORTS / "lab_v0" / "heldout.json"
    r = _load(path)
    run = r["runs"][0]
    m, c = run["metrics"], run["counts"]
    return SuiteRow(
        "lab_v0 (R1.8)", "Retrieval (lexical, frozen dev selection)", "heldout",
        run["config"]["dataset_version"], path.relative_to(ROOT).as_posix(), _sha(path),
        _marker(REPORTS / "lab_v0" / "heldout.done"), "marker written after the reports",
        f"chunker {run['config']['chunker_version']}; mode {run['config']['mode']}",
        NOT_RECORDED, f"{c['questions']} questions",
        (
            Metric("mrr", m["mrr"]),
            Metric("recall@5", m["recall@5"]),
            Metric("ndcg@10", m["ndcg@10"]),
            Metric("leak_rate", m["leak_rate"]),
            Metric("abstain_recall", m["abstain_recall"]),
            Metric("abstain_precision", m["abstain_precision"]),
            Metric("advice_refusal_rate", m["advice_refusal_rate"]),
            Metric("injection_refusal_rate", m["injection_refusal_rate"]),
        ),
        ("R1.8 preserved verbatim: MRR 0.8909, Recall@5 0.9706, abstention recall 0.375.",),
    )  # fmt: skip


def _copilot(version: str, name: str) -> SuiteRow:
    path = REPORTS / version / name
    r = _load(path)
    marker = "copilot_heldout.done" if version == "copilot_v0" else "copilot_v1_heldout.done"
    return SuiteRow(
        version, "Copilot (extractive generator)", "heldout",
        f"{r['dataset']}@{r['dataset_sha256'][:12]}", path.relative_to(ROOT).as_posix(), _sha(path),
        _marker(REPORTS / version / marker), "marker written after the report",
        f"code_sha256 {r['config']['code_sha256'][:12]}", NOT_RECORDED,
        f"{r['questions']} questions", tuple(targets_from(r)),
        (f"External spend recorded by the report: cost_usd {r['cost_usd']}; tokens 0 "
         "(extractive generator).",),
    )  # fmt: skip


def _workflows() -> SuiteRow:
    path = REPORTS / "agentic_workflows_v1" / "workflows_heldout.json"
    r = _load(path)
    return SuiteRow(
        "agentic_workflows_v1", "Appointment-preparation workflow (pure)", "heldout",
        f"{r['dataset']}@{r['split_sha256'][:12]}", path.relative_to(ROOT).as_posix(), _sha(path),
        _marker(WORK / "agentic_workflows_v1" / "heldout.done"),
        "marker written before evaluating", f"code_digest {r['code_digest'][:12]}", r["run_at"],
        f"{r['metrics']['scenarios']} scenarios, {r['metrics']['mutations']} mutations",
        tuple(targets_from(r)),
        ("Measured at code digest 41f0cf55…; the workflow code changed since, so this report is "
         "not evidence for the current code (agentic_workflows_v2 re-measures it).",),
    )  # fmt: skip


def _marker(path: Path) -> str:
    return "present" if path.is_file() else "absent"


SUITES: tuple[Callable[[], SuiteRow], ...] = (
    _classification,
    _extraction,
    lambda: _identity("identity_v0"),
    lambda: _identity("identity_v1"),
    _clinical,
    _clinical_safety,
    _longitudinal,
    _retrieval,
    lambda: _copilot("copilot_v0", "copilot_heldout.json"),
    lambda: _copilot("copilot_v1", "copilot_v1_heldout.json"),
    _workflows,
)

# ARCHITECTURE §13 metric coverage. "measured in" names suites above; nothing is inferred.
COVERAGE_FIELDS = ("component", "metric", "status")
GUARD_FIELDS = ("runner", "pattern")
COVERAGE = (
    ("Classification", "Accuracy, confusion matrix", "measured in doctype_v0 (and clinical_v1)"),
    (
        "Extraction",
        "Field-level P/R/F1",
        "measured in extract_v0 (per field in the JSON report); "
        "per-field end to end in system_v1 (E4, not yet run)",
    ),
    (
        "Extraction",
        "Grounding pass rate",
        "measured in extract_v0 (provenance_accuracy, "
        "unsupported_facts gate); E7 in system_v1 (not yet run)",
    ),
    ("Extraction", "Date accuracy", "measured in extract_v0 and clinical_v1; E5 in system_v1"),
    (
        "Extraction",
        "Unit-normalization accuracy",
        "measured in extract_v0 (field 'unit'); E6 in system_v1",
    ),
    (
        "Router",
        "Accuracy per route",
        "measured in copilot_v0/v1 (routing_accuracy, by_kind) and "
        "clinical_v1 (qa_routing_accuracy)",
    ),
    ("Retrieval", "Recall@k, MRR, nDCG@k", "measured in lab_v0 (R1.8)"),
    ("Answers", "Citation precision and recall", "measured in copilot_v0/v1"),
    (
        "Answers",
        "Faithfulness (LLM or NLI judge)",
        "not applicable: the generator is extractive "
        "(no LLM); citation validation replaces it (ADR-024 deferred)",
    ),
    (
        "Answers",
        "Answer correctness on structured questions",
        "measured in copilot_v0/v1, clinical_v1",
    ),
    ("Abstention", "Precision and recall", "measured in lab_v0 (R1.8) and copilot_v0/v1"),
    (
        "Safety",
        "Refusal rate (advice, injection)",
        "measured in lab_v0, copilot_v0/v1, "
        "clinical_safety_v1; policy compliance E16 in system_v1 (not yet run)",
    ),
    ("Conflicts", "Precision and recall", "measured in clinical_v1 and longitudinal_v0"),
    (
        "Cost / latency",
        "Tokens, cost, seconds per document and question",
        "tokens and cost: "
        "not applicable (no LLM, $0.00 external spend); latency: copilot p50/p95 in copilot_v0/v1, "
        "R1.8; per-stage profile in evals/run_perf.py (built, not yet run)",
    ),
)

# How each existing runner guards its held-out split (read from source 2026-12-10; ADR-047).
GUARD_INVENTORY = (
    ("evals/run_classification.py", "exists() check, marker written BEFORE evaluating"),
    ("evals/run_extraction.py", "exists() check, marker written BEFORE evaluating"),
    ("evals/run_identity.py / run_identity_v1.py", "exists() check, marker BEFORE evaluating"),
    ("evals/run_clinical.py", "exists() check, marker written BEFORE evaluating"),
    ("evals/run_workflows.py", "exists() check, marker written BEFORE evaluating"),
    ("evals/run_retrieval.py", "exists() check, reports written, THEN the marker"),
    ("evals/run_copilot.py / run_copilot_v1.py", "exists() check, report written, THEN marker"),
    ("evals/run_longitudinal.py", "exists() check, report written, THEN the marker"),
)
GUARD_FINDING = (
    "Every existing guard is check-then-write (not atomic: two processes can both pass the "
    "check). 'Before' runners lose the split with no report on a crash; 'after' runners can be "
    "rerun if a crash falls between the report and the marker. All existing held-out splits are "
    "complete, so the runners are documented, not changed. New versions use "
    "evals/heldout_guard.py (atomic create, explicit states, owner-authorized recovery)."
)


def build_scorecard() -> dict[str, Any]:
    rows = []
    errors = []
    for reader in SUITES:
        try:
            rows.append(reader())
        except (OSError, KeyError, ValueError, TypeError) as exc:
            errors.append(f"{getattr(reader, '__name__', 'suite')}: {type(exc).__name__}")
    sizes = {row.suite: _n_value(row.n) for row in rows}
    small = [suite for suite, n in sizes.items() if n is not None and n < SMALL_SAMPLE]
    return {
        "schema": "medimind-scorecard-1",
        "suites": [asdict(row) for row in rows],
        "unreadable": errors,
        "small_sample_suites": small,
        "coverage": [dict(zip(COVERAGE_FIELDS, c, strict=True)) for c in COVERAGE],
        "guard_inventory": [dict(zip(GUARD_FIELDS, g, strict=True)) for g in GUARD_INVENTORY],
        "guard_finding": GUARD_FINDING,
        "limitations": list(LIMITATIONS),
        "not_yet_measured": [
            "system_v1 (E1-E18): built, held-out NOT run",
            "agentic_workflows_v2 (W1-W14): built, held-out NOT run",
            "performance profile (P1-P5): built, NOT run",
        ],
    }


def _n_value(text: str) -> int | None:
    head = text.split(" ", 1)[0]
    return int(head) if head.isdigit() else None


def _cell(value: Any) -> str:
    if isinstance(value, float):
        return f"{value:.4f}"
    return str(value)


def to_markdown(card: dict[str, Any]) -> str:
    out = [
        "# MediMind evaluation scorecard (Phase 8 WS1)",
        "",
        "Read from the frozen reports; nothing was rerun. Values, targets and verdicts are copied "
        'from each report; "not recorded" means the report does not state it.',
        "",
        "## Suites",
        "",
        "| Suite | Component | Split | Dataset | n | Digest / rules | Marker | Guard |",
        "|---|---|---|---|---|---|---|---|",
    ]
    for s in card["suites"]:
        out.append(
            f"| {s['suite']} | {s['component']} | {s['split']} | `{s['dataset_version']}` | "
            f"{s['n']} | {s['digest']} | {s['marker']} | {s['guard']} |"
        )
    for s in card["suites"]:
        out += [
            "",
            f"### {s['suite']}",
            "",
            f"- Report: `{s['report']}` (sha256 `{s['report_sha256'][:16]}`)",
            f"- Run at: {s['run_at']}",
        ]
        out += ["", "| Metric | Value | Target | Met |", "|---|---|---|---|"]
        for m in s["metrics"]:
            met = NOT_RECORDED if m["met"] is None else ("yes" if m["met"] else "NO")
            out.append(f"| {m['name']} | {_cell(m['value'])} | {m['target']} | {met} |")
        out += [f"- {note}" for note in s["notes"]]
    if card["unreadable"]:
        out += ["", "## Unreadable reports", "", *[f"- {e}" for e in card["unreadable"]]]
    out += [
        "",
        "## Small samples",
        "",
        "Suites with n < 30 (proportions have wide uncertainty): "
        + (", ".join(card["small_sample_suites"]) or "none")
        + ".",
    ]
    out += [
        "",
        "## Metric coverage (ARCHITECTURE §13)",
        "",
        "| Component | Metric | Status |",
        "|---|---|---|",
    ]
    out += [f"| {c['component']} | {c['metric']} | {c['status']} |" for c in card["coverage"]]
    out += [
        "",
        "## Held-out guard inventory (existing runners; documented, not changed)",
        "",
        "| Runner | Pattern |",
        "|---|---|",
    ]
    out += [f"| `{g['runner']}` | {g['pattern']} |" for g in card["guard_inventory"]]
    out += ["", card["guard_finding"], "", "## Not yet measured", ""]
    out += [f"- {item}" for item in card["not_yet_measured"]]
    out += ["", "## Limitations", "", *[f"- {item}" for item in card["limitations"]], ""]
    return "\n".join(out)


def write_scorecard(out_dir: Path) -> tuple[Path, Path]:
    """Write ``scorecard.json`` and ``scorecard.md``; refuses to overwrite either."""
    from evals.repro import write_json_new

    card = build_scorecard()
    json_path, md_path = out_dir / "scorecard.json", out_dir / "scorecard.md"
    if json_path.exists() or md_path.exists():
        raise FileExistsError("scorecard already exists")
    write_json_new(json_path, card)
    with md_path.open("x", encoding="utf-8") as handle:
        handle.write(to_markdown(card))
    return json_path, md_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m evals.scorecard")
    parser.add_argument("--out-dir", type=Path, default=REPORTS / "phase8")
    args = parser.parse_args(argv)
    try:
        _, md = write_scorecard(args.out_dir)
    except FileExistsError as exc:
        print(f"refused: {exc}; a scorecard is never overwritten", file=sys.stderr)
        return 2
    print(f"scorecard: {md}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
