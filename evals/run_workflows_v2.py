"""``agentic_workflows_v2`` runner (Phase 8 WS2a; PHASE_8_PLAN §8.1-§8.3, ADR-047).

    uv run python -m evals.run_workflows_v2 build
    uv run python -m evals.run_workflows_v2 dev
    uv run python -m evals.run_workflows_v2 approve-review --reviewer NAME
    uv run python -m evals.run_workflows_v2 heldout [--recover ATTEMPT_ID]
    uv run python -m evals.run_workflows_v2 status

Scores each scenario with the UNCHANGED v1 scorer (``evals.run_workflows.run_scenario``: in
memory, no database) and aggregates W1-W13 with explicit numerators and denominators (v1 printed
1.0 for an empty denominator; v2 prints ``n/a``), plus W14 (observation scenarios: exact line set).
The v1 runner, dataset and reports are not changed.

Lifecycle: ``build`` writes the dataset read-only after the independence check; ``approve-review``
locks the reviewed hashes and code digest; ``heldout`` runs once under ``evals.heldout_guard``
(atomic lock, ``failed`` recorded, never twice, recovery only with the owner's authorization file).
"""

import argparse
import datetime as dt
import json
import sys
from pathlib import Path
from typing import Any

from evals import independence, repro
from evals.heldout_guard import GuardError, HeldoutGuard
from evals.run_workflows import run_scenario
from evals.synthetic import workflows_v2 as gen

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data" / "synthetic" / gen.DATASET
REPORT_DIR = ROOT / "evals" / "reports" / gen.DATASET
WORK_DIR = ROOT / "evals" / "work" / gen.DATASET
REVIEW_FILE = WORK_DIR / "review.json"
SPLITS = ("dev", "heldout")
SMALL_SAMPLE = 30


class EvaluationError(Exception):
    """A precondition failed; nothing was evaluated."""


def _dump(value: Any) -> bytes:
    return (json.dumps(value, indent=1, sort_keys=True, ensure_ascii=False) + "\n").encode("utf-8")


def _ratio(num: int, den: int) -> dict[str, Any]:
    return {"value": round(num / den, 4) if den else None, "num": num, "den": den}


def _count(value: int, n: int) -> dict[str, Any]:
    return {"value": value, "n": n}


# --- metrics (pure) -------------------------------------------------------------------------------


def aggregate(results: list[dict[str, Any]]) -> dict[str, Any]:
    """W1-W14 from v1 scenario results, every proportion as value (num / den)."""
    expected = sum(r["lines_expected"] for r in results)
    produced = sum(r["lines_produced"] for r in results)
    matched = sum(r["lines_matched"] for r in results)
    mutations = [m for r in results for m in r["mutations"]]
    exact = [not r["missing"] and not r["extra"] for r in results]
    observations = [e for r, e in zip(results, exact, strict=True)
                    if r["category"].startswith(gen.OBSERVATION)]  # fmt: skip
    n = len(results)
    return {
        "line_precision": _ratio(matched, produced),
        "line_recall": _ratio(matched, expected),
        "scenario_exact_rate": _ratio(sum(exact), n),
        "param_accuracy": _ratio(
            sum(r["params_ok"] for r in results), sum(r["params_total"] for r in results)
        ),  # fmt: skip
        "identity_label_errors": _count(sum(len(r["identity_errors"]) for r in results), n),
        "hidden_leaks": _count(sum(len(r["hidden_leaks"]) for r in results), n),
        "conflict_citation_errors": _count(
            sum(len(r["conflict_citation_errors"]) for r in results), n
        ),
        "validation_accuracy": _ratio(sum(r["validation_ok"] for r in results), n),
        "own_wording_violations": _count(sum(r["own_wording_violations"] for r in results), n),
        "export_structure_violations": _count(sum(sum(r["export"].values()) for r in results), n),
        "determinism_rate": _ratio(sum(r["deterministic"] for r in results), n),
        "evidence_state_accuracy": _ratio(sum(m["state_ok"] for m in mutations), len(mutations)),
        "hash_change_accuracy": _ratio(sum(m["hashes_ok"] for m in mutations), len(mutations)),
        "w14_observation_exact_rate": _ratio(sum(observations), len(observations)),
    }


def judge(metrics: dict[str, Any], targets: dict[str, Any]) -> dict[str, Any]:
    """``met`` is None when the denominator or a count's n is empty (never counted as passed)."""
    out = {}
    for name, t in targets.items():
        value = metrics[name]["value"]
        if metrics[name].get("n") == 0:
            value = None
        if value is None:
            met = None
        elif t["op"] == ">=":
            met = value >= t["value"]
        else:
            met = value <= t["value"]
        out[name] = {"target": f"{t['op']} {t['value']}", "measured": metrics[name], "met": met}
    return out


def _cell(m: dict[str, Any]) -> str:
    if "den" in m:
        shown = "n/a" if m["value"] is None else f"{m['value']:.4f}"
        small = " (small sample)" if m["den"] and m["den"] < SMALL_SAMPLE else ""
        return f"{shown} ({m['num']} / {m['den']}){small}"
    return f"{m['value']} (n = {m['n']} scenarios)"


def markdown(report: dict[str, Any]) -> str:
    out = [
        f"# {report['dataset']} — {report['split']}",
        "",
        f"- Run at: {report['run_at']}",
        f"- Code digest: `{report['code_digest']}`",
        f"- Split SHA-256: `{report['split_sha256']}`",
        f"- Database: PostgreSQL {report['database']['postgresql_server']}; "
        f"pgvector {report['database']['pgvector']}",
        f"- Scenarios: {report['scenarios']} (observation: {report['observation_scenarios']})",
        "- Cost: external $0.00; local compute not monetized",
        f"- Limitation: {report['limitation']}",
        "",
        "| Metric | Value (num / den) | Target | Met |",
        "|---|---|---|---|",
    ]
    for name, j in report["judgement"].items():
        met = "n/a" if j["met"] is None else ("met" if j["met"] else "NOT MET")
        out.append(f"| {name} | {_cell(j['measured'])} | {j['target']} | {met} |")
    failing = [r for r in report["results"] if r["missing"] or r["extra"]]
    out += ["", "## Scenarios that are not exact", ""]
    out += [f"- {r['id']} ({r['category']}): missing {len(r['missing'])}, extra {len(r['extra'])}"
            for r in failing] or ["- none"]  # fmt: skip
    if report.get("attempts"):
        out += ["", "## Held-out attempts", ""]
        for a in report["attempts"]:
            out.append(
                f"- attempt {a['attempt']}: {a['status']}, partial items {a['partial_items']}, "
                f"authorization {a['authorization_sha256'] or 'none'}"
            )
    return "\n".join(out) + "\n"


# --- dataset ----------------------------------------------------------------------------------


def build() -> dict[str, Any]:
    if DATA_DIR.exists():
        raise EvaluationError("the dataset already exists; it is never rebuilt")
    staging = WORK_DIR / "staging" / gen.DATASET
    if staging.exists():
        raise EvaluationError("a staging directory from an earlier build exists")
    staging.mkdir(parents=True)
    splits = {name: _dump(gen.build_split(name)) for name in SPLITS}
    for name, data in splits.items():
        (staging / f"{name}.json").write_bytes(data)
    observations = {
        name: sum(s["category"].startswith(gen.OBSERVATION) for s in json.loads(data))
        for name, data in splits.items()
    }
    manifest = {
        "dataset": gen.DATASET,
        "generator_version": gen.GENERATOR_VERSION,
        "built_on": dt.date.today().isoformat(),
        "frozen_at_build": True,
        "sha256": {name: repro.sha256_bytes(data) for name, data in splits.items()},
        "scenarios": {name: len(json.loads(data)) for name, data in splits.items()},
        "observation_scenarios": observations,
        "targets": {k: {"op": op, "value": v} for k, (op, v) in gen.TARGETS.items()},
        "limitation": gen.LIMITATION,
    }
    (staging / "manifest.json").write_bytes(_dump(manifest))
    result = independence.check(staging, DATA_DIR.parent)
    (staging / "independence.json").write_bytes(_dump(result))
    if not result["passed"]:
        raise EvaluationError("independence collisions (see the staging independence.json)")
    staging.rename(DATA_DIR)
    for path in DATA_DIR.iterdir():
        path.chmod(0o444)
    return {"scenarios": manifest["scenarios"], "observation_scenarios": observations,
            "independence": result["counts"]}  # fmt: skip


def load(split: str) -> tuple[dict[str, Any], list[dict[str, Any]], dict[str, str]]:
    """The verified manifest and split, and the dataset hashes for the report."""
    if not (DATA_DIR / "manifest.json").is_file():
        raise EvaluationError("dataset not built; run `build` first")
    manifest = json.loads((DATA_DIR / "manifest.json").read_text(encoding="utf-8"))
    for name, expected in manifest["sha256"].items():
        if repro.sha256_file(DATA_DIR / f"{name}.json") != expected:
            raise EvaluationError(f"{name}.json differs from its frozen digest")
    scenarios = json.loads((DATA_DIR / f"{split}.json").read_text(encoding="utf-8"))
    if json.loads(_dump(gen.build_split(split))) != scenarios:
        raise EvaluationError("the generator no longer reproduces the frozen split")
    recorded = json.loads((DATA_DIR / "independence.json").read_text(encoding="utf-8"))
    if not (recorded.get("passed") and independence.check(DATA_DIR, DATA_DIR.parent)["passed"]):
        raise EvaluationError("the independence check does not pass")
    hashes = {
        "manifest_sha256": repro.sha256_file(DATA_DIR / "manifest.json"),
        "dev_sha256": manifest["sha256"]["dev"],
        "heldout_sha256": manifest["sha256"]["heldout"],
        "independence_sha256": repro.sha256_file(DATA_DIR / "independence.json"),
    }
    return manifest, scenarios, hashes


def evaluate_split(split: str, emit=lambda item: None, attempts=None) -> dict[str, Any]:
    manifest, scenarios, hashes = load(split)
    results = []
    for scenario in scenarios:
        result = run_scenario(scenario)
        results.append(result)
        emit({"item": "scenario", "id": result["id"],
              "exact": not result["missing"] and not result["extra"]})  # fmt: skip
    metrics = aggregate(results)
    return {
        "dataset": gen.DATASET,
        "split": split,
        "run_at": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
        "split_sha256": manifest["sha256"][split],
        "dataset_hashes": hashes,
        "code_digest": repro.code_digest(),
        "git": repro.git_state(),
        "versions": repro.version_constants(),
        "database": repro.database_not_connected(),
        "scenarios": len(results),
        "observation_scenarios": manifest["observation_scenarios"][split],
        "metrics": metrics,
        "judgement": judge(metrics, manifest["targets"]),
        "limitation": manifest["limitation"],
        "attempts": attempts,
        "results": results,
    }


# --- commands ---------------------------------------------------------------------------------


def guard() -> HeldoutGuard:
    return HeldoutGuard(WORK_DIR, gen.DATASET)


def dev() -> Path:
    if not guard().dev_allowed():
        raise EvaluationError("a held-out attempt exists; dev runs are closed")
    report = evaluate_split("dev")
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    (REPORT_DIR / "dev.json").write_bytes(_dump(report))
    (REPORT_DIR / "dev.md").write_text(markdown(report), encoding="utf-8")
    return REPORT_DIR / "dev.md"


def approve_review(reviewer: str) -> Path:
    _, _, hashes = load("dev")
    if not (REPORT_DIR / "dev.json").is_file():
        raise EvaluationError("run the dev split before the review")
    payload = {
        "dataset": gen.DATASET,
        **hashes,
        "code_digest": repro.code_digest(),
        "dev_report_sha256": repro.sha256_file(REPORT_DIR / "dev.json"),
        "reviewer": reviewer,
        "date": dt.date.today().isoformat(),
    }
    WORK_DIR.mkdir(parents=True, exist_ok=True)
    return repro.write_json_new(REVIEW_FILE, payload)


def heldout_preconditions() -> dict[str, str]:
    _, _, hashes = load("heldout")
    if not REVIEW_FILE.is_file():
        raise EvaluationError("no owner review (run approve-review after dev)")
    review = json.loads(REVIEW_FILE.read_text(encoding="utf-8"))
    for name, value in hashes.items():
        if review.get(name) != value:
            raise EvaluationError(f"{name} differs from the reviewed value")
    digest = repro.code_digest()
    if review.get("code_digest") != digest:
        raise EvaluationError("the code changed after the review")
    return {**hashes, "code_digest": digest, "review_sha256": repro.sha256_file(REVIEW_FILE)}


def heldout(recover: str | None = None) -> Path:
    pre = heldout_preconditions()
    g = guard()
    attempt = g.recover(recover, preconditions=pre) if recover else g.acquire(preconditions=pre)
    with g.failing_on_error(attempt):
        report = evaluate_split("heldout", lambda item: g.record(attempt, item), g.history())
        reports = {
            REPORT_DIR / "heldout.json": _dump(report),
            REPORT_DIR / "heldout.md": markdown(report).encode("utf-8"),
        }
        g.complete(attempt, reports)
    return REPORT_DIR / "heldout.md"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m evals.run_workflows_v2")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("build")
    sub.add_parser("dev")
    review = sub.add_parser("approve-review")
    review.add_argument("--reviewer", required=True)
    held = sub.add_parser("heldout")
    held.add_argument("--recover", default=None, metavar="ATTEMPT_ID")
    sub.add_parser("status")
    args = parser.parse_args(argv)
    try:
        if args.command == "build":
            print(json.dumps(build(), indent=2))
        elif args.command == "dev":
            print(f"wrote {dev().relative_to(ROOT)}")
        elif args.command == "approve-review":
            print(f"wrote {approve_review(args.reviewer).relative_to(ROOT)}")
        elif args.command == "heldout":
            print(f"wrote {heldout(args.recover).relative_to(ROOT)}")
        else:
            print(guard().describe())
    except (EvaluationError, GuardError, FileExistsError) as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
