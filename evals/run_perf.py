"""Performance profile (Phase 8 WS5; PHASE_8_PLAN §8.3 P1-P5). Built now; RUN AT VERIFICATION.

    uv run python -m evals.run_perf [--reparse 5] [--repeat 1]

Measures, on the ``system_v1`` DEV corpus in ``medimind_test`` only (never the held-out split):
- P1 parse seconds per page and P2 per-stage time: from ``StageResult.duration_ms``, which the
  pipeline already records, as saved in ``evals/work/system_v1/ingest_dev.json`` by
  ``evals.run_system dev``. Only ``succeeded`` stages count (``already_done`` takes ~0 ms and would
  bias the percentiles); n is reported;
- P1b (``--reparse N``): N dev PDFs parsed again directly with the configured Docling parser (no
  database write), wall-clock per page and the peak Python heap of each parse;
- P3 copilot latency: every dev copilot question asked ``--repeat`` times (wall clock);
- P4 prep latency: one prep -> approve -> authorize per dev patient (creates new prep runs in
  ``medimind_test``; no other data changes);
- P5 peak Python heap (``tracemalloc``) during P1b, P3 and P4. Native allocations (PyTorch, ONNX,
  Docling's C++ parts) are NOT visible to ``tracemalloc``; the figure is a lower bound.

Percentiles are nearest-rank (``evals.metrics.percentile``). Hardware, versions and the code digest
come from ``evals.repro``. Cost: external API and model-service spend $0.00 (no LLM, offline
models); local compute is not monetized. Single machine, single run, warm caches after the first
call: the numbers describe this machine, not a benchmark.

No new dependency: ``time.perf_counter`` and ``tracemalloc`` are standard library.
"""

import argparse
import datetime as dt
import json
import sys
import time
import tracemalloc
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

from evals import metrics, repro
from evals import run_system as system
from evals.synthetic import system as gen

ROOT = Path(__file__).resolve().parent.parent
OUT_DIR = ROOT / "evals" / "reports" / "phase8"
STAGE_ORDER = ("parse", "classify", "identity", "index", "extract", "clinical_extract")


class PerfError(Exception):
    """A precondition failed; nothing was measured."""


def summary(values: list[float]) -> dict[str, Any]:
    """p50 / p95 / max (nearest rank) and n; ``None`` values when nothing was measured."""
    if not values:
        return {"n": 0, "p50": None, "p95": None, "max": None}
    return {
        "n": len(values),
        "p50": round(metrics.percentile(values, 50), 3),
        "p95": round(metrics.percentile(values, 95), 3),
        "max": round(max(values), 3),
    }


def stage_profile(state: dict[str, Any], page_counts: dict[str, int]) -> dict[str, Any]:
    """P1 and P2 from the recorded stage results. Pure."""
    per_stage: dict[str, list[float]] = {s: [] for s in STAGE_ORDER}
    parse_per_page: list[float] = []
    for doc_key, entry in state["documents"].items():
        for stage in entry["stages"]:
            if stage["status"] != "succeeded":
                continue
            seconds = stage["duration_ms"] / 1000
            per_stage.setdefault(stage["stage"], []).append(seconds)
            pages = page_counts.get(doc_key) or 0
            if stage["stage"] == "parse" and pages:
                parse_per_page.append(seconds / pages)
    return {
        "P1_parse_seconds_per_page": summary(parse_per_page),
        "P2_stage_seconds": {s: summary(v) for s, v in per_stage.items()},
    }


def timed(call: Callable[[], Any]) -> tuple[float, int]:
    """(wall seconds, peak traced Python heap bytes) of one call."""
    tracemalloc.start()
    started = time.perf_counter()
    try:
        call()
    finally:
        elapsed = time.perf_counter() - started
        _, peak = tracemalloc.get_traced_memory()
        tracemalloc.stop()
    return elapsed, peak


def _preconditions() -> tuple[system.Runtime, dict, list[dict], dict, dict]:
    rt = system.Runtime()  # refuses unless medimind_test and llm_provider none; forces offline
    manifest, truth, questions = system.load_dataset()
    hashes = system.verify_dataset(manifest)
    work = system.WORK_DIR / f"ingest_{gen.DEV}.json"
    if not work.is_file():
        raise PerfError("run `python -m evals.run_system dev` first (no dev ingest state)")
    state = json.loads(work.read_text(encoding="utf-8"))
    return rt, state, [p for p in truth if p["split"] == gen.DEV], questions, hashes


def reparse(rt: system.Runtime, patients: list[dict], n: int) -> dict[str, Any]:
    from app.ingestion.validation import validate_pdf_bytes

    docs = [d for p in patients for d in p["documents"] if d["page_count"] > 0][:n]
    per_page, peaks = [], []
    for doc in docs:
        data = (system.DATA_DIR / "pdfs" / f"{doc['doc_key']}.pdf").read_bytes()
        pdf = validate_pdf_bytes(
            data, max_bytes=rt.settings.max_upload_bytes, max_pages=rt.settings.max_pages
        )
        seconds, peak = timed(lambda pdf=pdf: rt.parser.parse(pdf))
        per_page.append(seconds / doc["page_count"])
        peaks.append(peak)
    return {
        "P1b_reparse_seconds_per_page": summary(per_page),
        "P5_reparse_peak_python_heap_mib": summary([p / 2**20 for p in peaks]),
    }


def copilot_latency(rt, state, questions, repeat: int) -> dict[str, Any]:
    from app.services import copilot

    seconds, peaks = [], []
    asked = [q for q in questions[gen.DEV] if q["kind"] != "doc_search"]
    for _ in range(repeat):
        for q in asked:
            pid = uuid.UUID(state["patients"][q["patient_key"]])
            s, peak = timed(
                lambda pid=pid, q=q: copilot.ask_copilot(
                    pid, q["text"], generator=rt.generator, retrieval=rt.retrieval,
                    today=system.AS_OF,
                )
            )  # fmt: skip
            seconds.append(s)
            peaks.append(peak)
    return {
        "P3_copilot_seconds": summary(seconds),
        "P5_copilot_peak_python_heap_mib": summary([p / 2**20 for p in peaks]),
        "retrieval_mode": rt.mode,
    }


def prep_latency(state, patients) -> dict[str, Any]:
    from app.services import appointment_prep, prep_graph

    seconds, peaks, errors = [], [], 0
    for patient in patients:
        pid = uuid.UUID(state["patients"][patient["patient_key"]])

        def run(pid=pid) -> None:
            request = appointment_prep.make_request(
                None, None, tuple(appointment_prep.SECTION_CHOICES)
            )
            outcome = prep_graph.start(pid, request)
            run_record = appointment_prep.view_run(pid, outcome.run_id).run
            prep_graph.decide(pid, outcome.run_id, action="approve",
                              review_round=outcome.review_round,
                              draft_hash=run_record.draft_hash)  # fmt: skip
            appointment_prep.authorize(pid, outcome.run_id, prepared_seq=0)

        try:
            s, peak = timed(run)
        except Exception:  # counted, not retried; the class is not needed for a latency profile
            errors += 1
            continue
        seconds.append(s)
        peaks.append(peak)
    return {
        "P4_prep_seconds": summary(seconds),
        "P4_prep_errors": errors,
        "P5_prep_peak_python_heap_mib": summary([p / 2**20 for p in peaks]),
    }


def markdown(report: dict[str, Any]) -> str:
    h = report["hardware"]
    out = [
        "# Performance profile (Phase 8, P1-P5)",
        "",
        f"- Run at: {report['run_at']}",
        f"- Code digest: `{report['code_digest']}`",
        f"- Database: PostgreSQL {report['database']['postgresql_server']}; "
        f"pgvector {report['database']['pgvector']}",
        f"- Corpus: {gen.DATASET} dev split ({report['corpus']['documents']} documents, "
        f"{report['corpus']['pages']} pages, {report['corpus']['patients']} patients)",
        f"- Hardware: {h['cpu']}; {h['logical_processors']} logical processors; {h['ram_gib']} GiB "
        f"RAM; {h['os']}; Python {h['python']}",
        "- Cost: external $0.00; local compute not monetized",
        "- Method: nearest-rank percentiles; single machine, single run; tracemalloc sees the "
        "Python heap only (native model memory is not included).",
        "",
        "| Measure | n | p50 | p95 | max |",
        "|---|---|---|---|---|",
    ]

    def row(name: str, s: dict[str, Any]) -> None:
        out.append(f"| {name} | {s['n']} | {s['p50']} | {s['p95']} | {s['max']} |")

    m = report["measures"]
    row("P1 parse s/page (recorded)", m["P1_parse_seconds_per_page"])
    for stage, s in m["P2_stage_seconds"].items():
        row(f"P2 {stage} s", s)
    for key in ("P1b_reparse_seconds_per_page", "P5_reparse_peak_python_heap_mib",
                "P3_copilot_seconds", "P5_copilot_peak_python_heap_mib", "P4_prep_seconds",
                "P5_prep_peak_python_heap_mib"):  # fmt: skip
        if key in m:
            row(key, m[key])
    return "\n".join(out) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m evals.run_perf")
    parser.add_argument("--reparse", type=int, default=5, help="PDFs to parse again (0: skip)")
    parser.add_argument("--repeat", type=int, default=1, help="copilot question repetitions")
    args = parser.parse_args(argv)
    try:
        rt, state, patients, questions, hashes = _preconditions()
    except (PerfError, system.EvaluationError) as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 2
    page_counts = {d["doc_key"]: d["page_count"] for p in patients for d in p["documents"]}
    measures = stage_profile(state, page_counts)
    if args.reparse > 0:
        measures |= reparse(rt, patients, args.reparse)
    measures |= copilot_latency(rt, state, questions, max(1, args.repeat))
    measures |= prep_latency(state, patients)
    stamp = dt.datetime.now(dt.UTC)
    report = {
        "run_at": stamp.isoformat(timespec="seconds"),
        "code_digest": repro.code_digest(),
        "git": repro.git_state(),
        "hardware": repro.hardware(),
        "packages": repro.package_versions(),
        "model_revisions": repro.model_revisions(),
        "database": repro.database_versions(rt.settings),
        "dataset_hashes": hashes,
        "corpus": {
            "patients": len(patients),
            "documents": len(page_counts),
            "pages": sum(page_counts.values()),
        },
        "cost": {"external_usd": "0.00", "local_compute": "not monetized"},
        "measures": measures,
    }
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    name = f"perf_{stamp:%Y%m%dT%H%M%SZ}"
    repro.write_json_new(OUT_DIR / f"{name}.json", report)
    md = OUT_DIR / f"{name}.md"
    with md.open("x", encoding="utf-8") as handle:  # exclusive: never overwrites
        handle.write(markdown(report))
    print(f"wrote {md.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
