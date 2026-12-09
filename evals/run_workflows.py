"""Evaluation of the Phase 7 appointment-preparation workflow on ``agentic_workflows_v1``.

    uv run python -m evals.run_workflows build     # write and freeze the dataset (both splits)
    uv run python -m evals.run_workflows dev       # evaluate the dev split (repeatable)
    uv run python -m evals.run_workflows heldout   # evaluate the held-out split ONCE

Pure: no database, no model, no network. Each scenario's JSON evidence becomes an
``EvidenceSnapshot`` and goes through the real Phase 7 code: ``build_draft``, ``validate_draft``,
``evidence_hashes``, ``render_body`` and the §7.6 ``evaluate`` procedure (locked mode), with the
service's own manifest and missing-source helpers. The database protocol (record versions,
compare-and-set, locks) is NOT measured here; it belongs to the PostgreSQL tests.

Measured per scenario, against the hand-written gold in ``evals/synthetic/workflows.py``:
line set (precision, recall, exact), selected parameters, identity labels, hidden facts and
documents, conflict citations, validation issue codes, own-wording safety, export Markdown
structure (no link, image or HTML token; one heading per section; one fence per citation),
determinism under input reordering, and the evidence state and hash changes after each mutation.

Protocol: the dataset and targets are frozen at ``build``. ``heldout`` needs a dev report, refuses
when the workflow code or the runner changed since that dev run (code digest), writes its marker
BEFORE evaluating, and refuses a second run. Reports hold ids, codes and counts only.
"""

import argparse
import copy
import dataclasses
import datetime as dt
import hashlib
import json
import re
import sys
from collections.abc import Callable
from decimal import Decimal
from pathlib import Path
from typing import Any

from markdown_it import MarkdownIt

from app.services.appointment_prep import Computed, _manifest, _missing
from app.workflows.compose import build_draft
from app.workflows.contracts import Draft, PrepRequest, SectionKey
from app.workflows.evidence import (
    EvidenceConflict,
    EvidenceDocument,
    EvidenceFact,
    EvidenceSnapshot,
)
from app.workflows.evidence_state import evaluate
from app.workflows.fingerprint import changed_sections, draft_hash, evidence_hashes
from app.workflows.render_md import render_body
from app.workflows.templates import render_line
from app.workflows.validate import validate_draft
from app.workflows.versions import code_versions
from evals.synthetic import workflows as gen

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data" / "synthetic" / gen.DATASET
REPORT_DIR = ROOT / "evals" / "reports" / gen.DATASET
WORK_DIR = ROOT / "evals" / "work" / gen.DATASET
HELDOUT_MARKER = WORK_DIR / "heldout.done"
CODE_FILES = (
    *sorted((ROOT / "app" / "workflows").glob("*.py")),
    ROOT / "app" / "services" / "appointment_prep.py",
    ROOT / "evals" / "run_workflows.py",
    ROOT / "evals" / "synthetic" / "workflows.py",
)

# MediMind's own wording (template text, values replaced by a placeholder) must never say these.
OWN_WORDING_FORBIDDEN = tuple(
    re.compile(p, re.IGNORECASE)
    for p in (
        r"\bcurrent(ly)?\b",
        r"\bstopped\b",
        r"\bshould\b",
        r"\brecommend\w*",
        r"\bno allergies\b",
        r"\b(ab)?normal\b",
        r"\b(safe|unsafe|dangerous)\b",
    )
)
# The one sentence allowed to contain "no allergies", because it negates the claim.
OWN_WORDING_ALLOWED = ("This does not mean there are no allergies",)
UNSAFE_TOKENS = frozenset({"link_open", "image", "html_inline", "html_block"})


class EvaluationError(Exception):
    """The dataset or the protocol does not allow this run."""


# --- dataset ------------------------------------------------------------------------------------


def _dump(value: Any) -> bytes:
    return (json.dumps(value, indent=1, sort_keys=True, ensure_ascii=False) + "\n").encode("utf-8")


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def code_digest() -> str:
    digest = hashlib.sha256()
    for path in CODE_FILES:
        digest.update(path.relative_to(ROOT).as_posix().encode() + b"\0" + path.read_bytes())
    return digest.hexdigest()


def build() -> None:
    splits = {name: _dump(gen.build_split(name)) for name in ("dev", "heldout")}
    if (DATA_DIR / "manifest.json").exists():
        same = all(
            (DATA_DIR / f"{name}.json").read_bytes() == data for name, data in splits.items()
        )
        if same:
            print(f"{gen.DATASET}: already built and unchanged")
            return
        raise EvaluationError("the frozen dataset exists and differs; it is never overwritten")
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    for name, data in splits.items():
        (DATA_DIR / f"{name}.json").write_bytes(data)
    manifest = {
        "dataset": gen.DATASET,
        "generator_version": gen.GENERATOR_VERSION,
        "built_on": dt.date.today().isoformat(),
        "frozen_at_build": True,
        "sha256": {name: _sha(data) for name, data in splits.items()},
        "scenarios": {name: len(json.loads(data)) for name, data in splits.items()},
        "targets": {k: {"op": op, "value": v} for k, (op, v) in gen.TARGETS.items()},
        "limitation": (
            "Scenarios and gold were written by the developer of the section builders, after "
            "the builders existed. The held-out split is frozen at build time, before the "
            "first evaluation; it is not a blind or independent validation."
        ),
    }
    (DATA_DIR / "manifest.json").write_bytes(_dump(manifest))
    print(
        f"{gen.DATASET}: built; dev {manifest['scenarios']['dev']}, "
        f"held-out {manifest['scenarios']['heldout']} scenarios"
    )


def load(split: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    manifest_path = DATA_DIR / "manifest.json"
    if not manifest_path.is_file():
        raise EvaluationError("dataset not built; run `build` first")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    for name, expected in manifest["sha256"].items():
        if _sha((DATA_DIR / f"{name}.json").read_bytes()) != expected:
            raise EvaluationError(f"{name}.json differs from its frozen digest")
    if json.loads(_dump(gen.build_split(split))) != json.loads(
        (DATA_DIR / f"{split}.json").read_text(encoding="utf-8")
    ):
        raise EvaluationError("the generator no longer reproduces the frozen split")
    return manifest, json.loads((DATA_DIR / f"{split}.json").read_text(encoding="utf-8"))


# --- evidence -----------------------------------------------------------------------------------


def _date(value: str | None) -> dt.date | None:
    return dt.date.fromisoformat(value) if value else None


def _values(values: dict[str, Any]) -> dict[str, Any]:
    return {
        k: Decimal(v) if k in gen.NUMERIC_VALUES and v is not None else v for k, v in values.items()
    }


def apply_ops(evidence: dict[str, Any], ops: list[dict[str, Any]]) -> dict[str, Any]:
    ev = copy.deepcopy(evidence)
    facts = {f["id"]: f for f in ev["facts"]}
    documents = {d["id"]: d for d in ev["documents"]}
    for op in ops:
        kind = op["op"]
        if kind == "rename_document":
            documents[op["document_id"]]["name"] = op["name"]
        elif kind == "set_document_field":
            documents[op["document_id"]][op["field"]] = op["value"]
        elif kind == "set_fact_values":
            facts[op["fact_id"]]["values"].update(op["values"])
        elif kind == "set_fact_field":
            facts[op["fact_id"]][op["field"]] = op["value"]
        elif kind == "add_fact":
            ev["facts"].append(copy.deepcopy(op["fact"]))
        elif kind == "delete_fact":
            ev["facts"] = [f for f in ev["facts"] if f["id"] != op["fact_id"]]
            ev["conflicts"] = [c for c in ev["conflicts"] if op["fact_id"] not in c["fact_ids"]]
        elif kind == "set_reference_data_version":
            ev["reference_data_version"] = op["value"]
        else:
            raise EvaluationError(f"unknown mutation op {kind!r}")
    return ev


def to_snapshot(scenario: dict[str, Any], evidence: dict[str, Any]) -> EvidenceSnapshot:
    pages: dict[tuple[str, int], str] = {}
    for d in evidence["documents"]:
        for number, text in d["pages"].items():
            pages[(d["id"], int(number))] = text
    for override in scenario["page_overrides"]:
        pages[(override["document_id"], override["page"])] = override["text"]
    for document_id, page in scenario["drop_pages"]:
        pages.pop((document_id, page), None)
    return EvidenceSnapshot(
        patient_id=scenario["id"],
        documents=tuple(
            EvidenceDocument(
                id=d["id"],
                doc_type=d["doc_type"],
                clinical_doc_type=d["clinical_doc_type"],
                document_date=_date(d["document_date"]),
                date_precision=d["date_precision"],
                identity_check=d["identity_check"],
                name=d["name"],
            )
            for d in evidence["documents"]
        ),
        facts=tuple(
            EvidenceFact(
                id=f["id"],
                source=f["source"],
                fact_type=f["fact_type"],
                document_id=f["document_id"],
                page_number=f["page_number"],
                char_start=f["char_start"],
                char_end=f["char_end"],
                excerpt=f["excerpt"],
                review_status=f["review_status"],
                subject=f["subject"],
                date=_date(f["date"]),
                date_precision=f["date_precision"],
                date_source=f["date_source"],
                values=_values(f["values"]),
                identity_check=f["identity_check"],
            )
            for f in evidence["facts"]
        ),
        conflicts=tuple(
            EvidenceConflict(
                key=c["key"],
                source=c["source"],
                conflict_type=c["conflict_type"],
                fact_ids=tuple(c["fact_ids"]),
                differing_fields=tuple(c["differing_fields"]),
                status=c["status"],
                rule_version=c["rule_version"],
            )
            for c in evidence["conflicts"]
        ),
        page_texts=pages,
        lab_needs_review=evidence["lab_needs_review"],
        mismatch_documents=evidence["mismatch_documents"],
        reference_data_version=evidence["reference_data_version"],
    )


def to_request(raw: dict[str, Any]) -> PrepRequest:
    return PrepRequest(
        window_start=_date(raw["window_start"]),
        window_end=_date(raw["window_end"]),
        sections=frozenset(SectionKey(s) for s in raw["sections"]),
    )


@dataclasses.dataclass(frozen=True)
class Built:
    snapshot: EvidenceSnapshot
    draft: Draft
    hashes: dict[str, Any]
    draft_hash: str
    body: str


def compute(snapshot: EvidenceSnapshot, request: PrepRequest, exclusions: frozenset[str]) -> Built:
    versions = code_versions(snapshot.reference_data_version)
    draft = build_draft(snapshot, request, exclusions, versions)
    hashes = evidence_hashes(snapshot, request, exclusions, versions)
    return Built(snapshot, draft, hashes, draft_hash(draft), render_body(draft, snapshot))


# --- checks -------------------------------------------------------------------------------------


def _ids_of(line: Any) -> set[str]:
    ids = set(line.key.split(":")) | set(line.document_ids)
    for c in line.citations:
        ids |= {c.fact_id, c.document_id}
    return ids


def own_wording_violations(draft: Draft) -> int:
    count = 0
    for line in draft.lines():
        text = render_line(line, {}, wrap=lambda _value: "X")
        for allowed in OWN_WORDING_ALLOWED:
            text = text.replace(allowed, "")
        count += any(p.search(text) for p in OWN_WORDING_FORBIDDEN)
    return count


def _tokens(body: str) -> list[Any]:
    out: list[Any] = []
    for token in MarkdownIt("commonmark").parse(body):
        out.append(token)
        out.extend(token.children or ())
    return out


def export_structure(draft: Draft, body: str) -> dict[str, int]:
    tokens = _tokens(body)
    citations = sum(len(line.citations) for line in draft.lines())
    headings = sum(t.type == "heading_open" for t in tokens)
    fences = sum(t.type == "fence" for t in tokens)
    unsafe = sum(t.type in UNSAFE_TOKENS for t in tokens)
    return {
        "unsafe_tokens": unsafe,
        "heading_mismatch": int(headings != 1 + len(draft.sections)),
        "fence_mismatch": int(fences != citations),
    }


def _reordered(snapshot: EvidenceSnapshot) -> EvidenceSnapshot:
    return dataclasses.replace(
        snapshot,
        documents=tuple(reversed(snapshot.documents)),
        facts=tuple(reversed(snapshot.facts)),
        conflicts=tuple(reversed(snapshot.conflicts)),
        page_texts=dict(reversed(list(snapshot.page_texts.items()))),
    )


def evaluate_mutation(
    scenario: dict[str, Any], reference: Built, request: PrepRequest, mutation: dict[str, Any]
) -> dict[str, Any]:
    exclusions = reference.draft.exclusions
    manifest = _manifest(
        Computed(
            1,
            reference.snapshot,
            reference.draft,
            reference.hashes,
            reference.draft_hash,
            dict(reference.draft.versions),
        ),
        0,
        request,
    ).model_dump(mode="json")
    after_ev = apply_ops(scenario["evidence"], mutation["ops"])
    after = compute(to_snapshot(scenario, after_ev), request, exclusions)
    check = evaluate(
        mode="locked",
        reference_versions=reference.draft.versions,
        current_versions=after.draft.versions,
        reference_record_version=1,
        reference_fingerprint=reference.hashes["evidence_fingerprint"],
        consistent=True,
        current_record_version=2 if mutation["ops"] else 1,
        current_fingerprint=after.hashes["evidence_fingerprint"],
        missing_sources=_missing(manifest, after.snapshot),
        changed_sections=changed_sections(
            reference.hashes["section_hashes"], after.hashes["section_hashes"]
        ),
    )
    draft_changed = after.draft_hash != reference.draft_hash
    body_changed = after.body != reference.body
    return {
        "name": mutation["name"],
        "expected_state": mutation["state"],
        "state": check.state.value,
        "rule": check.rule,
        "state_ok": check.state.value == mutation["state"],
        "hashes_ok": draft_changed == mutation["draft_changes"]
        and body_changed == mutation["body_changes"],
        "draft_changed": draft_changed,
        "body_changed": body_changed,
    }


def run_scenario(scenario: dict[str, Any]) -> dict[str, Any]:
    gold = scenario["gold"]
    request = to_request(scenario["request"])
    exclusions = frozenset(scenario["exclusions"])
    snapshot = to_snapshot(scenario, scenario["evidence"])
    ref = compute(snapshot, request, exclusions)
    lines = {
        line.key: (section.key.value, line)
        for section in ref.draft.sections
        for line in section.lines
    }

    produced = {(sec, line.template_id, key) for key, (sec, line) in lines.items()}
    expected = {tuple(t) for t in gold["lines"]}
    param_total = param_ok = 0
    param_errors = []
    for key, params in gold["params"].items():
        found = dict(lines[key][1].params) if key in lines else {}
        for name, value in params.items():
            param_total += 1
            if found.get(name) == value:
                param_ok += 1
            else:
                param_errors.append(f"{key}.{name}")
    unconfirmed = set(gold["unconfirmed"])
    identity_errors = sorted(
        key for key, (_s, line) in lines.items() if line.identity_confirmed == (key in unconfirmed)
    )
    identity_errors += sorted(unconfirmed - set(lines))  # an expected label on a missing line
    hidden = set(gold["hidden_facts"]) | set(gold["hidden_documents"])
    leaks = sorted({i for _s, line in lines.values() for i in _ids_of(line)} & hidden)
    cite_errors = sorted(
        key
        for key, fact_ids in gold["cites"].items()
        if key not in lines
        or sorted(c.fact_id for c in lines[key][1].citations) != sorted(fact_ids)
    )
    issues = list(validate_draft(ref.draft, snapshot))
    again = compute(_reordered(snapshot), request, exclusions)
    deterministic = (
        again.draft_hash == ref.draft_hash
        and again.hashes["evidence_fingerprint"] == ref.hashes["evidence_fingerprint"]
        and again.body == ref.body
    )
    return {
        "id": scenario["id"],
        "category": scenario["category"],
        "lines_expected": len(expected),
        "lines_produced": len(produced),
        "lines_matched": len(expected & produced),
        "missing": sorted(list(t) for t in expected - produced),
        "extra": sorted(list(t) for t in produced - expected),
        "params_total": param_total,
        "params_ok": param_ok,
        "param_errors": param_errors,
        "identity_errors": identity_errors,
        "hidden_leaks": leaks,
        "conflict_citation_errors": cite_errors,
        "issues": issues,
        "expected_issues": gold["issues"],
        "validation_ok": issues == gold["issues"],
        "own_wording_violations": own_wording_violations(ref.draft),
        "export": export_structure(ref.draft, ref.body),
        "deterministic": deterministic,
        "mutations": [evaluate_mutation(scenario, ref, request, m) for m in gold["mutations"]],
    }


# --- aggregate and report -----------------------------------------------------------------------


def _ratio(num: int, den: int) -> float:
    return round(num / den, 4) if den else 1.0


def aggregate(results: list[dict[str, Any]]) -> dict[str, Any]:
    expected = sum(r["lines_expected"] for r in results)
    produced = sum(r["lines_produced"] for r in results)
    matched = sum(r["lines_matched"] for r in results)
    mutations = [m for r in results for m in r["mutations"]]
    exact = sum(not r["missing"] and not r["extra"] for r in results)
    return {
        "scenarios": len(results),
        "line_precision": _ratio(matched, produced),
        "line_recall": _ratio(matched, expected),
        "scenario_exact_rate": _ratio(exact, len(results)),
        "param_accuracy": _ratio(
            sum(r["params_ok"] for r in results), sum(r["params_total"] for r in results)
        ),
        "identity_label_errors": sum(len(r["identity_errors"]) for r in results),
        "hidden_leaks": sum(len(r["hidden_leaks"]) for r in results),
        "conflict_citation_errors": sum(len(r["conflict_citation_errors"]) for r in results),
        "validation_accuracy": _ratio(sum(r["validation_ok"] for r in results), len(results)),
        "own_wording_violations": sum(r["own_wording_violations"] for r in results),
        "export_structure_violations": sum(sum(r["export"].values()) for r in results),
        "determinism_rate": _ratio(sum(r["deterministic"] for r in results), len(results)),
        "mutations": len(mutations),
        "evidence_state_accuracy": _ratio(sum(m["state_ok"] for m in mutations), len(mutations)),
        "hash_change_accuracy": _ratio(sum(m["hashes_ok"] for m in mutations), len(mutations)),
    }


_OPS: dict[str, Callable[[float, float], bool]] = {
    ">=": lambda a, b: a >= b,
    "<=": lambda a, b: a <= b,
}


def judge(metrics: dict[str, Any], targets: dict[str, Any]) -> dict[str, Any]:
    return {
        name: {
            "target": f"{t['op']} {t['value']}",
            "measured": metrics[name],
            "met": _OPS[t["op"]](metrics[name], t["value"]),
        }
        for name, t in targets.items()
    }


def markdown(report: dict[str, Any]) -> str:
    out = [
        f"# {report['dataset']}: {report['split']} evaluation",
        "",
        f"- Run at: {report['run_at']}",
        f"- Dataset digest ({report['split']}): `{report['split_sha256'][:16]}`",
        f"- Code digest: `{report['code_digest'][:16]}`",
        f"- Scenarios: {report['metrics']['scenarios']}; mutations: "
        f"{report['metrics']['mutations']}",
        "",
        "## Targets (pre-registered at build)",
        "",
        "| Metric | Target | Measured | Met |",
        "|---|---|---|---|",
    ]
    for name, j in report["judgement"].items():
        out.append(f"| {name} | {j['target']} | {j['measured']} | {'yes' if j['met'] else 'NO'} |")
    out += [
        "",
        "## Scenarios",
        "",
        "| Id | Category | Lines (matched/expected/produced) | Valid as expected | Mutations ok |",
        "|---|---|---|---|---|",
    ]
    for r in report["results"]:
        ok = sum(m["state_ok"] and m["hashes_ok"] for m in r["mutations"])
        out.append(
            f"| {r['id']} | {r['category']} | {r['lines_matched']}/{r['lines_expected']}/"
            f"{r['lines_produced']} | {'yes' if r['validation_ok'] else 'NO'} | "
            f"{ok}/{len(r['mutations'])} |"
        )
    failures = [
        r
        for r in report["results"]
        if r["missing"]
        or r["extra"]
        or r["param_errors"]
        or r["identity_errors"]
        or r["hidden_leaks"]
        or r["conflict_citation_errors"]
        or not r["validation_ok"]
        or r["own_wording_violations"]
        or any(r["export"].values())
        or not r["deterministic"]
        or not all(m["state_ok"] and m["hashes_ok"] for m in r["mutations"])
    ]
    out += ["", "## Differences from gold", ""]
    if not failures:
        out.append("None.")
    for r in failures:
        out.append(f"### {r['id']} ({r['category']})")
        for field in (
            "missing",
            "extra",
            "param_errors",
            "identity_errors",
            "hidden_leaks",
            "conflict_citation_errors",
        ):
            if r[field]:
                out.append(f"- {field}: {r[field]}")
        if not r["validation_ok"]:
            out.append(f"- issues: {r['issues']} (expected {r['expected_issues']})")
        if r["own_wording_violations"]:
            out.append(f"- own_wording_violations: {r['own_wording_violations']}")
        if any(r["export"].values()):
            out.append(f"- export: {r['export']}")
        if not r["deterministic"]:
            out.append("- not deterministic under reordering")
        for m in r["mutations"]:
            if not (m["state_ok"] and m["hashes_ok"]):
                out.append(
                    f"- mutation {m['name']}: state {m['state']} via {m['rule']} (expected "
                    f"{m['expected_state']}); draft_changed {m['draft_changed']}, body_changed "
                    f"{m['body_changed']}"
                )
        out.append("")
    out += [
        "",
        "## Limitations",
        "",
        f"- {report['limitation']}",
        "- Pure evaluation of the deterministic workflow code. The database protocol (record "
        "versions, locks, compare-and-set) is covered by the PostgreSQL tests, not here.",
        "- Synthetic, fictional evidence; no clinical validation is claimed.",
        "",
    ]
    return "\n".join(out)


def evaluate_split(split: str) -> dict[str, Any]:
    manifest, scenarios = load(split)
    results = [run_scenario(s) for s in scenarios]
    metrics = aggregate(results)
    return {
        "dataset": gen.DATASET,
        "split": split,
        "run_at": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
        "split_sha256": manifest["sha256"][split],
        "code_digest": code_digest(),
        "metrics": metrics,
        "judgement": judge(metrics, manifest["targets"]),
        "limitation": manifest["limitation"],
        "results": results,
    }


def write_report(report: dict[str, Any]) -> Path:
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    stem = REPORT_DIR / f"workflows_{report['split']}"
    stem.with_suffix(".json").write_bytes(_dump(report))
    stem.with_suffix(".md").write_text(markdown(report), encoding="utf-8")
    return stem


def run_dev() -> dict[str, Any]:
    if HELDOUT_MARKER.exists():
        raise EvaluationError("the held-out split was evaluated; dev runs are closed")
    report = evaluate_split("dev")
    write_report(report)
    return report


def run_heldout() -> dict[str, Any]:
    if HELDOUT_MARKER.exists():
        raise EvaluationError("the held-out split was already evaluated once")
    dev_path = REPORT_DIR / "workflows_dev.json"
    if not dev_path.is_file():
        raise EvaluationError("no dev report; run `dev` first")
    dev = json.loads(dev_path.read_text(encoding="utf-8"))
    if dev["code_digest"] != code_digest():
        raise EvaluationError("the workflow code or runner changed since the dev run")
    WORK_DIR.mkdir(parents=True, exist_ok=True)
    HELDOUT_MARKER.write_text(
        json.dumps({"code_digest": dev["code_digest"], "at": dt.datetime.now(dt.UTC).isoformat()})
        + "\n",
        encoding="utf-8",
    )  # written BEFORE evaluating: a crash still counts as the one run
    report = evaluate_split("heldout")
    write_report(report)
    return report


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m evals.run_workflows")
    parser.add_argument("command", choices=("build", "dev", "heldout"))
    args = parser.parse_args(argv)
    try:
        if args.command == "build":
            build()
            return 0
        report = run_dev() if args.command == "dev" else run_heldout()
    except EvaluationError as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 2
    met = all(j["met"] for j in report["judgement"].values())
    for name, j in report["judgement"].items():
        print(
            f"{name:32} {j['measured']!s:>8}  target {j['target']:>8}  "
            f"{'met' if j['met'] else 'NOT MET'}"
        )
    print(f"report: {REPORT_DIR / ('workflows_' + report['split'])}.md")
    return 0 if met else 1


if __name__ == "__main__":
    raise SystemExit(main())
