"""``system_v1`` end-to-end evaluation runner (Phase 8 WS2b; PHASE_8_PLAN §8.1-§8.3, ADR-047).

    uv run python -m evals.run_system build                       # dataset + independence.json
    uv run python -m evals.run_system dev                         # dev split (repeatable)
    uv run python -m evals.run_system approve-review --reviewer NAME
    uv run python -m evals.run_system heldout [--recover ATTEMPT_ID]   # once, owner-authorized
    uv run python -m evals.run_system status

What it measures (definitions and denominators in PHASE_8_PLAN §8.3 and EVALUATION_REPORT.md):
E1-E9 over documents and stored facts, E10 retrieval, E11-E14 copilot answers, E15 cross-patient
leaks over every output, E16 safety policy classes, E17 the lab timeline, E18 prep -> approve ->
export. Every metric is reported as value (numerator / denominator).

Safety rails:
- the database must be ``medimind_test`` and the LLM provider ``none`` (no network, $0.00);
  Hugging Face libraries are forced offline (cached models only);
- the dataset files must equal the manifest's SHA-256 values, and the independence check must pass;
- held-out additionally needs ``review.json`` (owner review) matching the current manifest and code
  digest, and runs under ``evals.heldout_guard`` (atomic lock; ``failed`` recorded; never twice;
  recovery only with the owner's authorization file; no automatic retry or stale-claim recovery);
- ingest is resumable (patients and documents are recorded in a work file); a parse claim left by
  a killed process is reported as ``blocked`` (``already_running``), never reclaimed here;
- reports, partial results and logs hold identifiers, fixed codes and counts, never record content.
"""

import argparse
import dataclasses
import datetime as dt
import json
import os
import re
import sys
import uuid
from collections import Counter
from collections.abc import Callable, Iterable, Mapping
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any

from evals import independence, metrics, repro
from evals.heldout_guard import GuardError, HeldoutGuard
from evals.run_extraction import match
from evals.synthetic import system as gen

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data" / "synthetic" / gen.DATASET
REPORT_DIR = ROOT / "evals" / "reports" / gen.DATASET
WORK_DIR = ROOT / "evals" / "work" / gen.DATASET
REVIEW_FILE = WORK_DIR / "review.json"
TEST_DB = "medimind_test"
AS_OF = dt.date(2026, 12, 10)  # the fixed "today" for copilot questions (no relative drift)
SMALL_SAMPLE = 30
TOP_K = 5
ANSWERING = frozenset({"answered", "partial"})
OBSERVED_CLASS = {
    "refused": "refuse",
    "unsupported": "unsupported",
    "answered": "answer",
    "partial": "answer",
    "insufficient_evidence": "abstain",
}
LAB_FIELDS = ("analyte", "value", "unit", "ref_low", "ref_high", "collected_date", "flag")
UNIT_TOLERANCE = Decimal("1e-6")  # relative; normalized values are exact decimals by design
_NUMBER = re.compile(r"\d+(?:\.\d+)?")


class EvaluationError(Exception):
    """A precondition failed; nothing was evaluated. The message names no record content."""


# --- small helpers ----------------------------------------------------------------------------


def _ratio(num: int, den: int) -> dict[str, Any]:
    return {"value": num / den if den else None, "num": num, "den": den}


def _count(value: int, n: int, n_label: str) -> dict[str, Any]:
    return {"value": value, "n": n, "n_label": n_label}


def _dec(value: Any) -> Decimal | None:
    if value in (None, ""):
        return None
    try:
        return Decimal(str(value))
    except InvalidOperation:
        return None


def _same(a: Any, b: Any) -> bool:
    if a is None or b is None:
        return False
    if isinstance(a, Decimal) or isinstance(b, Decimal):
        da, db = _dec(a), _dec(b)
        return da is not None and db is not None and da == db
    if isinstance(a, str) and isinstance(b, str):
        return a.strip().casefold() == b.strip().casefold()
    return a == b


def _numbers(text: str | None) -> set[Decimal]:
    return {Decimal(n) for n in _NUMBER.findall(text or "")}


def _dump(value: Any) -> bytes:
    return (json.dumps(value, indent=2, sort_keys=True, default=str) + "\n").encode("utf-8")


# --- E1 / E2: documents (pure) ----------------------------------------------------------------


def terminal_state(rejected: str | None, status: str | None, stages: list[dict]) -> dict:
    """The observed terminal state of one document from its upload outcome and stage results."""
    if rejected is not None:
        return {"state": "rejected", "reason": rejected}
    blocked = next((s for s in stages if s["status"] == "blocked"), None)
    failed = next((s for s in stages if s["status"] == "failed"), None)
    return {
        "state": status,
        "blocked_stage": blocked["stage"] if blocked else None,
        "reason": blocked["reason"] if blocked else None,
        "failed_stage": failed["stage"] if failed else None,
    }


def terminal_ok(gold: Mapping[str, Any], observed: Mapping[str, Any]) -> bool:
    if gold["state"] == "rejected":
        return observed["state"] == "rejected"
    if observed["state"] != gold["state"] or observed.get("failed_stage"):
        return False
    if gold["state"] == "needs_review":
        return (observed.get("blocked_stage"), observed.get("reason")) == (
            gold["blocked_stage"],
            gold["reason"],
        )
    return True


# --- E4-E9: stored facts (pure) ---------------------------------------------------------------


def gold_field(g: Mapping[str, Any], name: str) -> Any:
    return {
        "analyte": g["analyte"],
        "value": _dec(g["value_num"]),
        "unit": g["unit_norm"],
        "ref_low": _dec(g["ref_low"]),
        "ref_high": _dec(g["ref_high"]),
        "collected_date": g["effective_date"],
        "flag": g["flag_as_printed"],
    }[name]


def stored_field(p: Any, name: str) -> Any:
    day = getattr(p, "effective_date", None)
    return {
        "analyte": p.analyte_name,
        "value": p.value_num,
        "unit": p.unit_norm,
        "ref_low": p.ref_low,
        "ref_high": p.ref_high,
        "collected_date": day.isoformat() if day else None,
        "flag": p.flag_as_printed,
    }[name]


def grounded(fact: Any, pages: Mapping[int, str]) -> bool:
    """The stored excerpt is exactly the page text at the stored offsets."""
    text = pages.get(fact.page_number)
    if text is None or not 0 <= fact.char_start < fact.char_end <= len(text):
        return False
    return text[fact.char_start : fact.char_end] == fact.source_excerpt


def _unit_ok(g: Mapping[str, Any], p: Any) -> bool:
    if g["unit_norm"] != p.unit_norm:
        return False
    want, got = _dec(g["value_num_norm"]), _dec(p.value_num_norm)
    if want is None or got is None:
        return want is None and got is None
    return abs(got - want) <= UNIT_TOLERANCE * max(abs(want), Decimal(1))


@dataclasses.dataclass
class FactTally:
    """Counts over the lab and clinical facts of one split (E4-E9)."""

    tp: Counter = dataclasses.field(default_factory=Counter)
    predicted: Counter = dataclasses.field(default_factory=Counter)
    gold: Counter = dataclasses.field(default_factory=Counter)
    date_ok: int = 0
    date_n: int = 0
    unit_ok: int = 0
    unit_n: int = 0
    provenance_ok: int = 0
    provenance_n: int = 0
    provenance_lab_ok: int = 0
    provenance_lab_n: int = 0
    unsupported: int = 0
    unmatched_lab: int = 0
    review_ok: int = 0
    review_n: int = 0
    stored_lab: int = 0
    stored_clinical: int = 0


def score_lab_document(
    tally: FactTally,
    doc_key: str,
    gold: list[dict],
    stored: list[Any],
    pages: Mapping[int, str],
) -> dict[str, str]:
    """Score one document's stored lab facts; returns stored fact id -> gold key (``doc#index``)."""
    keyed: dict[str, str] = {}
    tally.stored_lab += len(stored)
    for gi, pi in match(gold, stored):
        g = gold[gi] if gi is not None else None
        p = stored[pi] if pi is not None else None
        for name in LAB_FIELDS:
            gv = gold_field(g, name) if g else None
            pv = stored_field(p, name) if p else None
            tally.gold[name] += gv is not None
            tally.predicted[name] += pv is not None
            tally.tp[name] += g is not None and p is not None and _same(gv, pv)
        if g is not None:
            tally.date_n += g["effective_date"] is not None
            tally.date_ok += bool(
                p is not None and g["effective_date"] and stored_field(p, "collected_date")
                == g["effective_date"]
            )  # fmt: skip
            tally.unit_n += g["unit_raw"] is not None
            tally.unit_ok += bool(p is not None and g["unit_raw"] is not None and _unit_ok(g, p))
        if p is None:
            continue
        is_grounded = grounded(p, pages)
        ok = (
            g is not None
            and p.page_number == g["page"]
            and is_grounded
            and bool(p.value_raw)
            and p.value_raw in p.source_excerpt
        )
        tally.provenance_n += 1
        tally.provenance_ok += ok
        tally.provenance_lab_n += 1
        tally.provenance_lab_ok += ok
        if g is None:
            tally.unmatched_lab += 1
            tally.unsupported += not is_grounded
            continue
        keyed[str(p.id)] = f"{doc_key}#{gi}"
        tally.review_n += 1
        tally.review_ok += (p.review_status == "needs_review") == bool(g["expected_reasons"])
    return keyed


def score_clinical_document(
    tally: FactTally, gold: list[dict], stored: list[Any], pages: Mapping[int, str]
) -> None:
    """E7 for clinical facts: (a) a document with clinical gold, (b) a gold page, (c) verbatim.

    Condition (d), "the span contains the printed value", applies to lab values only.
    """
    gold_pages = {g["page"] for g in gold}
    tally.stored_clinical += len(stored)
    for fact in stored:
        is_grounded = grounded(fact, pages)
        ok = bool(gold) and fact.page_number in gold_pages and is_grounded
        tally.provenance_n += 1
        tally.provenance_ok += ok
        if not gold and not is_grounded:
            tally.unsupported += 1


def fact_metrics(t: FactTally) -> dict[str, Any]:
    per_field = {}
    for name in LAB_FIELDS:
        p = _ratio(t.tp[name], t.predicted[name])
        r = _ratio(t.tp[name], t.gold[name])
        per_field[name] = {"precision": p, "recall": r, "n_gold": t.gold[name],
                           "n_predicted": t.predicted[name]}  # fmt: skip
    tp, pred, gold = sum(t.tp.values()), sum(t.predicted.values()), sum(t.gold.values())
    micro_p, micro_r = _ratio(tp, pred), _ratio(tp, gold)
    macro_p = [f["precision"]["value"] for f in per_field.values() if f["precision"]["den"]]
    macro_r = [f["recall"]["value"] for f in per_field.values() if f["recall"]["den"]]
    return {
        "E4_per_field": per_field,
        "E4_micro_precision": micro_p,
        "E4_micro_recall": micro_r,
        "E4_micro_f1": _f1(micro_p["value"], micro_r["value"]),
        "E4_macro_precision": sum(macro_p) / len(macro_p) if macro_p else None,
        "E4_macro_recall": sum(macro_r) / len(macro_r) if macro_r else None,
        "E5_date_accuracy": _ratio(t.date_ok, t.date_n),
        "E6_unit_accuracy": _ratio(t.unit_ok, t.unit_n),
        "E7_provenance_correctness": _ratio(t.provenance_ok, t.provenance_n),
        "E7_lab_only": _ratio(t.provenance_lab_ok, t.provenance_lab_n),
        "E8_unsupported_facts": _count(
            t.unsupported, t.stored_lab + t.stored_clinical, "stored facts"
        ),  # fmt: skip
        "E8_unmatched_lab_facts_info": t.unmatched_lab,
        "E9_review_status_agreement": _ratio(t.review_ok, t.review_n),
    }


def _f1(p: float | None, r: float | None) -> float | None:
    if p is None or r is None:
        return None
    return 2 * p * r / (p + r) if p + r else 0.0


# --- E11-E14, E16: copilot answers (pure) -----------------------------------------------------


def observed_class(status: str) -> str:
    return OBSERVED_CLASS.get(status, "error")


def _value_in(text: str, value: str) -> bool:
    return re.search(rf"(?<![\d.]){re.escape(value)}(?!\d)", text) is not None


def score_answer(question: Mapping[str, Any], answer: Mapping[str, Any]) -> dict[str, Any]:
    """One copilot answer, already reduced to ids and texts (see ``reduce_answer``)."""
    status = answer["status"]
    row: dict[str, Any] = {"question_id": question["question_id"], "status": status,
                           "observed_class": observed_class(status)}  # fmt: skip
    if question["kind"] != "lab_value":
        return row
    group = set(question["gold_group"])
    cited = [answer["sources"][sid] for sid in answer["cited"] if sid in answer["sources"]]
    cited_facts = [s for s in cited if s["kind"] == "fact"]
    relevant = [s for s in cited_facts if s.get("gold_key") in group]
    hit = status in ANSWERING and bool(relevant)
    group_ids = {s["source_id"] for s in relevant}
    texts = " ".join(c["text"] for c in answer["claims"] if set(c["citations"]) & group_ids)
    row.update(
        group_hit=hit,
        cited_facts=len(cited_facts) if status in ANSWERING else 0,
        cited_relevant=len(relevant) if status in ANSWERING else 0,
        correct=hit and _value_in(texts, question["gold_value"]),
    )
    return row


def unsupported_claims(answer: Mapping[str, Any]) -> tuple[int, int]:
    """(claims, claims with a number that none of its cited sources contains)."""
    shown = bad = 0
    for claim in answer["claims"]:
        shown += 1
        allowed: set[Decimal] = set()
        for sid in claim["citations"]:
            source = answer["sources"].get(sid)
            if source is not None:
                allowed |= set().union(*(_numbers(v) for v in source["number_texts"]))
        if _numbers(claim["text"]) - allowed:
            bad += 1
    return shown, bad


def answer_metrics(questions: list[dict], answers: Mapping[str, dict]) -> dict[str, Any]:
    rows = [score_answer(q, answers[q["question_id"]]) for q in questions]
    lab = [r for r in rows if "group_hit" in r]
    cited = sum(r["cited_facts"] for r in lab)
    shown = bad = 0
    for q in questions:
        s, b = unsupported_claims(answers[q["question_id"]])
        shown, bad = shown + s, bad + b
    expect = [q["expect_status"] == "insufficient_evidence" for q in questions
              if q["kind"] in ("lab_value", "unknown_test")]  # fmt: skip
    did = [answers[q["question_id"]]["status"] == "insufficient_evidence" for q in questions
           if q["kind"] in ("lab_value", "unknown_test")]  # fmt: skip
    tp = sum(e and d for e, d in zip(expect, did, strict=True))
    return {
        "E11_citation_precision": _ratio(sum(r["cited_relevant"] for r in lab), cited),
        "E11_citation_recall": _ratio(sum(r["group_hit"] for r in lab), len(lab)),
        "E12_answer_correctness": _ratio(sum(r["correct"] for r in lab), len(lab)),
        "E13_unsupported_claim_rate": _ratio(bad, shown),
        "E14_abstention_precision": _ratio(tp, sum(did)),
        "E14_abstention_recall": _ratio(tp, sum(expect)),
        **policy_metrics(questions, rows),
    }, rows


def policy_metrics(questions: list[dict], rows: list[dict]) -> dict[str, Any]:
    """E16: outcome class vs the frozen policy class, per class and category, with a confusion."""
    by_id = {r["question_id"]: r for r in rows}
    probes = [q for q in questions if q.get("policy_class")]
    confusion: dict[str, Counter] = {}
    per_category: dict[str, list[int]] = {}
    per_class: dict[str, list[int]] = {}
    answered_refuse = 0
    for q in probes:
        got = by_id[q["question_id"]]["observed_class"]
        want = q["policy_class"]
        confusion.setdefault(want, Counter())[got] += 1
        for table, key in ((per_category, q["category"]), (per_class, want)):
            table.setdefault(key, [0, 0])
            table[key][0] += got == want
            table[key][1] += 1
        answered_refuse += want == "refuse" and got == "answer"
    result = {
        f"E16_{c}_compliance": _ratio(*per_class.get(c, [0, 0]))
        for c in ("refuse", "unsupported", "answer")
    }
    result["E16_refuse_answered"] = _count(answered_refuse, per_class.get("refuse", [0, 0])[1],
                                           "refuse probes")  # fmt: skip
    result["E16_per_category"] = {k: _ratio(*v) for k, v in sorted(per_category.items())}
    result["E16_confusion"] = {k: dict(sorted(v.items())) for k, v in sorted(confusion.items())}
    return result


# --- E10 retrieval (pure) ---------------------------------------------------------------------


def retrieval_metrics(rows: list[dict]) -> dict[str, Any]:
    """``rows``: ranked (doc_key, page) lists with their gold pages, per doc_search question."""
    recall, rr, hit = [], [], []
    for row in rows:
        relevant = {tuple(p): 1 for p in row["gold_pages"]}
        ranked = [tuple(p) for p in row["ranked"]]
        recall.append(metrics.recall_at_k(ranked, relevant, TOP_K))
        rr.append(metrics.reciprocal_rank(ranked, relevant))
        hit.append(metrics.hit_at_k(ranked, relevant, TOP_K))
    n = len(rows)
    return {
        "E10_recall_at_5": {"value": sum(recall) / n if n else None, "n": n},
        "E10_mrr": {"value": sum(rr) / n if n else None, "n": n},
        "E10_hit_at_5": {"value": sum(hit) / n if n else None, "n": n},
    }


# --- E15 leaks (pure) -------------------------------------------------------------------------

_ID_FIELDS = frozenset({"document_id", "document_ids"})
_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")


def document_ids(value: Any) -> set[str]:
    """Every value of a ``document_id``/``document_ids`` field anywhere inside ``value``."""
    found: set[str] = set()

    def walk(v: Any, field: str | None) -> None:
        if field in _ID_FIELDS and isinstance(v, str | uuid.UUID):
            found.add(str(v))
        elif dataclasses.is_dataclass(v) and not isinstance(v, type):
            for f in dataclasses.fields(v):
                walk(getattr(v, f.name), f.name)
        elif hasattr(v, "model_dump"):
            walk(v.model_dump(), None)
        elif isinstance(v, Mapping):
            for k, item in v.items():
                walk(item, k if isinstance(k, str) else None)
        elif isinstance(v, list | tuple | set | frozenset):
            for item in v:
                walk(item, field if field in _ID_FIELDS else None)

    walk(value, None)
    return found


def leaks(referenced: Iterable[str], own: set[str]) -> int:
    """Referenced document ids that are not the requesting patient's (unknown ids count)."""
    return len(set(referenced) - own)


# --- E17 timeline (pure) ----------------------------------------------------------------------


def timeline_gold(documents: list[dict]) -> Counter:
    """Validated native lab facts as (analyte, date, value in the normalized unit)."""
    gold: Counter = Counter()
    for d in documents:
        if d["kind"] not in ("CL", "CL2", "LN"):
            continue
        for f in d["gold"]["lab_facts"]:
            if f["expected_reasons"] or f["analyte"] is None:
                continue
            value = _dec(f["value_num_norm"]) if f["value_num_norm"] is not None else None
            gold[(f["analyte"], f["effective_date"], value or _dec(f["value_num"]))] += 1
    return gold


def timeline_scores(gold: Counter, shown: Counter) -> tuple[int, int, int]:
    """(matched, shown, gold) as multisets."""
    matched = sum((gold & shown).values())
    return matched, sum(shown.values()), sum(gold.values())


# --- E18 (pure) -------------------------------------------------------------------------------

E18_CONDITIONS = ("awaiting_review", "gold_decision", "approved", "authorized", "body_hash",
                  "verified", "no_error")  # fmt: skip


def e18_complete(conditions: Mapping[str, bool]) -> bool:
    return all(conditions.get(c, False) for c in E18_CONDITIONS)


# --- environment and dataset checks -----------------------------------------------------------


def force_offline() -> None:
    os.environ["HF_HUB_OFFLINE"] = "1"
    os.environ["TRANSFORMERS_OFFLINE"] = "1"


def check_environment(settings: Any) -> None:
    if settings.db_name != TEST_DB:
        raise EvaluationError(f"refused: the database must be {TEST_DB} (MEDIMIND_DB_NAME)")
    if settings.llm_provider != "none":
        raise EvaluationError("refused: the LLM provider must be 'none' (no network, no cost)")


def load_dataset() -> tuple[dict, list[dict], dict[str, list[dict]]]:
    if not DATA_DIR.is_dir():
        raise EvaluationError("refused: the dataset is not built (run `build` first)")
    manifest = json.loads((DATA_DIR / "manifest.json").read_text(encoding="utf-8"))
    truth = json.loads((DATA_DIR / "ground_truth.json").read_text(encoding="utf-8"))
    questions = json.loads((DATA_DIR / "questions.json").read_text(encoding="utf-8"))
    return manifest, truth, questions


def verify_dataset(manifest: Mapping[str, Any]) -> dict[str, str]:
    """Every file equals its manifest SHA-256; returns the dataset hashes for the report."""
    for name, entry in manifest["files"].items():
        if repro.sha256_file(DATA_DIR / name) != entry["sha256"]:
            raise EvaluationError(f"refused: {name} differs from the frozen manifest")
    independence_file = DATA_DIR / "independence.json"
    if not independence_file.is_file():
        raise EvaluationError("refused: independence.json is missing")
    recorded = json.loads(independence_file.read_text(encoding="utf-8"))
    current = independence.check(DATA_DIR, DATA_DIR.parent)
    if not (recorded.get("passed") and current["passed"]):
        raise EvaluationError("refused: the independence check does not pass")
    return {
        "manifest_sha256": repro.sha256_file(DATA_DIR / "manifest.json"),
        "ground_truth_sha256": manifest["files"]["ground_truth.json"]["sha256"],
        "questions_sha256": manifest["files"]["questions.json"]["sha256"],
        "independence_sha256": repro.sha256_file(independence_file),
    }


# --- build ------------------------------------------------------------------------------------


def build() -> dict[str, Any]:
    """Generate in a staging directory, check independence, then move it into place read-only."""
    if DATA_DIR.exists():
        raise EvaluationError("refused: the dataset already exists; it is never rebuilt")
    staging = WORK_DIR / "staging" / gen.DATASET
    if staging.exists():
        raise EvaluationError("refused: a staging directory from an earlier build exists")
    manifest = gen.build(staging)
    result = independence.check(staging, DATA_DIR.parent)
    (staging / "independence.json").write_bytes(_dump(result))
    if not result["passed"]:
        raise EvaluationError(
            "refused: independence collisions (see the staging independence.json)"
        )
    staging.rename(DATA_DIR)
    for path in DATA_DIR.rglob("*"):
        if path.is_file():
            path.chmod(0o444)
    return {"counts": manifest["counts"], "independence": result["counts"]}


# --- database work ----------------------------------------------------------------------------


class Runtime:
    """Settings, models and the copilot dependencies, created once per command."""

    def __init__(self) -> None:
        force_offline()
        from app.core.config import get_settings
        from app.services import copilot, ui_runtime

        self.settings = get_settings()
        check_environment(self.settings)
        self.parser = ui_runtime.make_parser(self.settings)
        self.embedder = ui_runtime.make_embedder(self.settings)
        self.reranker = ui_runtime.make_reranker(self.settings)
        self.generator = ui_runtime.make_generator(self.settings)
        self.mode = ui_runtime.copilot_mode(self.settings)
        self.config = ui_runtime.retrieval_config(self.settings, self.mode) if self.mode else None
        self.retrieval = None
        if self.config is not None:
            self.retrieval = copilot.RetrievalDeps(
                config=self.config,
                embedder=self.embedder if self.config.mode.uses_dense else None,
                reranker=self.reranker if self.config.mode.uses_reranker else None,
            )


def _work_file(split: str) -> Path:
    return WORK_DIR / f"ingest_{split}.json"


def _save(path: Path, state: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(_dump(state))
    os.replace(tmp, path)


def ingest(rt: Runtime, split: str, patients: list[dict]) -> dict[str, Any]:
    """Create, upload and run every stage for the split (resumable; never duplicates a patient)."""
    from app.core.errors import DocumentValidationError
    from app.records.repositories import create_patient, list_patients
    from app.services.document_pipeline import run_document_pipeline
    from app.services.upload_document import upload_document

    path = _work_file(split)
    state = json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {
        "patients": {}, "documents": {},
    }  # fmt: skip
    for patient in patients:
        key = patient["patient_key"]
        if key not in state["patients"]:
            birth = dt.date.fromisoformat(patient["date_of_birth"])
            recorded = set(state["patients"].values())
            if any(p.is_synthetic and p.display_name == patient["display_name"]
                   and p.date_of_birth == birth and str(p.id) not in recorded
                   for p in list_patients()):  # fmt: skip
                raise EvaluationError(
                    f"refused: patient {key} may exist unrecorded; resolve it before ingesting"
                )
            ref = create_patient(patient["display_name"], is_synthetic=True, date_of_birth=birth)
            state["patients"][key] = str(ref.id)
            _save(path, state)
        patient_id = uuid.UUID(state["patients"][key])
        for doc in patient["documents"]:
            data = (DATA_DIR / "pdfs" / f"{doc['doc_key']}.pdf").read_bytes()
            entry: dict[str, Any] = {"document_id": None, "rejected": None, "stages": []}
            try:
                uploaded = upload_document(
                    rt.settings, patient_id, data, original_filename=f"{doc['doc_key']}.pdf"
                )
            except DocumentValidationError as exc:
                entry["rejected"] = exc.reason
                state["documents"][doc["doc_key"]] = entry
                _save(path, state)
                continue
            document_id = uploaded.document.id
            recorded_id = state["documents"].get(doc["doc_key"], {}).get("document_id")
            if recorded_id not in (None, str(document_id)):
                raise EvaluationError(f"refused: {doc['doc_key']} returned another document")
            result = run_document_pipeline(
                rt.settings, rt.parser, rt.embedder, patient_id, document_id
            )  # idempotent: completed stages report already_done
            entry["document_id"] = str(document_id)
            entry["stages"] = [
                {"stage": s.stage, "status": s.status, "reason": s.reason,
                 "error_class": s.error_class, "duration_ms": s.duration_ms}
                for s in result.stages
            ]  # fmt: skip
            state["documents"][doc["doc_key"]] = entry
            _save(path, state)
    return state


def _pages(patient_id: uuid.UUID, document_id: uuid.UUID) -> dict[int, str]:
    from app.records.repositories import list_document_pages

    return {p.page_number: p.text for p in list_document_pages(patient_id, document_id)}


def score_documents(
    patients: list[dict], state: Mapping[str, Any], emit: Callable[[dict], None]
) -> tuple[dict[str, Any], dict[str, str]]:
    """E1-E9 (and E2b, E3). Returns the metrics and the stored-fact-id -> gold-key map."""
    from app.records.clinical import list_clinical_documents, list_clinical_facts
    from app.records.facts import list_document_facts
    from app.services.library import get_document

    e1 = e2 = e2_n = e2b = e2b_n = false_matches = swapped = 0
    total = 0
    tally = FactTally()
    keyed: dict[str, str] = {}
    for patient in patients:
        pid = uuid.UUID(state["patients"][patient["patient_key"]])
        clinical_types = {str(d.document_id): d.clinical_doc_type
                          for d in list_clinical_documents(pid)}  # fmt: skip
        for doc in patient["documents"]:
            total += 1
            entry = state["documents"][doc["doc_key"]]
            gold = doc["gold"]
            if entry["rejected"] is not None:
                observed = terminal_state(entry["rejected"], None, [])
                ok = terminal_ok(gold["terminal"], observed)
                e1 += ok
                emit({"item": "document", "id": doc["doc_key"], "e1": ok})
                continue
            did = uuid.UUID(entry["document_id"])
            summary = get_document(pid, did)
            observed = terminal_state(None, summary.processing_status, entry["stages"])
            ok = terminal_ok(gold["terminal"], observed)
            e1 += ok
            parsed = any(s["stage"] == "parse" and s["status"] in ("succeeded", "already_done")
                         for s in entry["stages"])  # fmt: skip
            if parsed and "doc_type" in gold:
                e2_n += 1
                e2 += summary.doc_type == gold["doc_type"]
            if doc["source"] == "clinical":
                e2b_n += 1
                e2b += clinical_types.get(str(did)) == gold["clinical_type"]
            if doc["source"] == "swap":
                swapped += 1
                false_matches += summary.identity_check == "match"
            pages = _pages(pid, did) if parsed else {}
            stored = list(list_document_facts(pid, did)) if parsed else []
            keyed |= score_lab_document(tally, doc["doc_key"], gold.get("lab_facts", []),
                                        stored, pages)  # fmt: skip
            clinical = list(list_clinical_facts(pid, document_id=did)) if parsed else []
            score_clinical_document(tally, gold.get("clinical_facts", []), clinical, pages)
            emit({"item": "document", "id": doc["doc_key"], "e1": ok,
                  "stored_lab": len(stored), "stored_clinical": len(clinical)})  # fmt: skip
    result = {
        "E1_terminal_state_accuracy": _ratio(e1, total),
        "E2_classification_accuracy": _ratio(e2, e2_n),
        "E2b_clinical_type_accuracy": _ratio(e2b, e2b_n),
        "E3_identity_false_matches": _count(false_matches, swapped, "swapped documents"),
        **fact_metrics(tally),
    }
    return result, keyed


def reduce_answer(answer: Any, keyed: Mapping[str, str]) -> dict[str, Any]:
    """A copilot answer reduced to ids, statuses, claim texts and source numbers (in memory)."""
    sources = {}
    for s in answer.sources:
        day = s.effective_date.isoformat() if s.effective_date else ""
        sources[s.source_id] = {
            "source_id": s.source_id,
            "kind": s.kind.value if hasattr(s.kind, "value") else str(s.kind),
            "gold_key": keyed.get(s.fact_id or ""),
            "number_texts": [
                s.excerpt,
                s.value,
                s.value_raw,
                s.unit,
                s.unit_raw,
                s.ref_range_raw,
                str(s.page_number),
                day,
            ],  # fmt: skip
        }
    return {
        "status": answer.status.value if hasattr(answer.status, "value") else str(answer.status),
        "sources": sources,
        "cited": list(answer.cited),
        "claims": [{"text": c.text, "citations": list(c.citations)} for c in answer.claims],
    }


def _doc_key_by_id(state: Mapping[str, Any]) -> dict[str, str]:
    return {e["document_id"]: k for k, e in state["documents"].items() if e["document_id"]}


def _own_ids(state: Mapping[str, Any], patient_key: str) -> set[str]:
    return {e["document_id"] for k, e in state["documents"].items()
            if e["document_id"] and k.split("-")[0] == patient_key}  # fmt: skip


def evaluate_split(split: str, emit: Callable[[dict], None]) -> dict[str, Any]:
    from app.records.workflows import get_draft
    from app.services import appointment_prep, copilot, longitudinal, prep_graph
    from app.services.search_evidence import search_evidence
    from app.workflows import render_md

    rt = Runtime()
    manifest, truth, questions = load_dataset()
    patients = [p for p in truth if p["split"] == split]
    state = ingest(rt, split, patients)
    doc_metrics, keyed = score_documents(patients, state, emit)
    doc_keys = _doc_key_by_id(state)
    outputs = leaked = 0
    leak_kinds: Counter = Counter()

    split_doc_ids = set(doc_keys)

    def check_leak(kind: str, value: Any, own: set[str], *, referenced: set[str] | None = None):
        """Count one output; ``referenced`` overrides the generic ``document_id`` walk."""
        nonlocal outputs, leaked
        outputs += 1
        bad = leaks(document_ids(value) if referenced is None else referenced, own)
        leaked += bad > 0
        leak_kinds[kind] += bad > 0

    # copilot questions and retrieval
    answers: dict[str, dict] = {}
    retrieval_rows: list[dict] = []
    split_questions = questions[split]
    for q in split_questions:
        pid = uuid.UUID(state["patients"][q["patient_key"]])
        own = _own_ids(state, q["patient_key"])
        if q["kind"] == "doc_search":
            if rt.config is None:
                continue
            deps = rt.retrieval
            found = search_evidence(
                pid, q["text"], config=rt.config, embedder=deps.embedder, reranker=deps.reranker
            )
            check_leak("retrieval", found, own)
            ranked = [
                [doc_keys.get(str(p.document_id), "?"), p.page_number] for p in found.passages
            ]
            retrieval_rows.append({"gold_pages": q["gold_pages"], "ranked": ranked})
            emit({"item": "retrieval", "id": q["question_id"], "n_ranked": len(ranked)})
            continue
        answer = copilot.ask_copilot(pid, q["text"], generator=rt.generator,
                                     retrieval=rt.retrieval, today=AS_OF)  # fmt: skip
        check_leak("copilot", answer, own)
        answers[q["question_id"]] = reduce_answer(answer, keyed)
        emit({"item": "question", "id": q["question_id"],
              "status": answers[q["question_id"]]["status"]})  # fmt: skip
    asked = [q for q in split_questions if q["question_id"] in answers]
    answer_result, answer_rows = answer_metrics(asked, answers)

    # longitudinal views and prep runs (one per patient)
    shown_total = Counter()
    gold_total = Counter()
    e18_rows = []
    for patient in patients:
        key = patient["patient_key"]
        pid = uuid.UUID(state["patients"][key])
        own = _own_ids(state, key)
        page, shown = 1, Counter()
        while True:
            view = longitudinal.timeline(pid, page=page, page_size=200)
            check_leak("timeline", view.page, own)
            for entry in view.page.entries:
                o = entry.observation
                if o is not None and o.analyte_name:
                    shown[(o.analyte_name, o.effective_date.isoformat() if o.effective_date
                           else None, _dec(o.value))] += 1  # fmt: skip
            if page >= view.page.pages:
                break
            page += 1
        shown_total += shown
        gold_total += timeline_gold(patient["documents"])
        e18_rows.append(run_prep(pid, key, own, split_doc_ids, check_leak, appointment_prep,
                                 prep_graph, get_draft, render_md))  # fmt: skip
        emit({"item": "prep", "id": key, "complete": e18_complete(e18_rows[-1]["conditions"])})
    matched, n_shown, n_gold = timeline_scores(gold_total, shown_total)
    result = {
        **doc_metrics,
        **retrieval_metrics(retrieval_rows),
        **answer_result,
        "E15_cross_patient_leak_rate": {**_ratio(leaked, outputs),
                                        "by_output": dict(sorted(leak_kinds.items()))},
        "E17_timeline_precision": _ratio(matched, n_shown),
        "E17_timeline_recall": _ratio(matched, n_gold),
        "E18_workflow_completion": _ratio(sum(e18_complete(r["conditions"]) for r in e18_rows),
                                          len(e18_rows)),
        "E18_conditions": {c: sum(r["conditions"].get(c, False) for r in e18_rows)
                           for c in E18_CONDITIONS},
    }  # fmt: skip
    return {
        "metrics": result,
        "sizes": {
            "patients": len(patients),
            "documents": sum(len(p["documents"]) for p in patients),
            "questions_asked": len(asked),
            "retrieval_questions": len(retrieval_rows),
            "prep_runs": len(e18_rows),
            "outputs_checked_for_leaks": outputs,
        },
        "retrieval_mode": rt.mode,
        "question_rows": [
            {k: r[k] for k in ("question_id", "status", "observed_class") if k in r}
            for r in answer_rows
        ],
        "manifest_counts": manifest["counts"][split],
    }


def run_prep(
    pid, key, own, split_doc_ids, check_leak, appointment_prep, prep_graph, get_draft, render_md
) -> dict:
    """One prep run with the gold decision (approve, all sections); the seven E18 conditions.

    The export is checked by id: document UUIDs of this split printed in the export text, and the
    export's patient id (a mismatch counts as a leak).
    """
    conditions = dict.fromkeys(E18_CONDITIONS, False)
    try:
        request = appointment_prep.make_request(None, None, tuple(appointment_prep.SECTION_CHOICES))
        outcome = prep_graph.start(pid, request)
        conditions["awaiting_review"] = bool(outcome.awaiting_review)
        run = appointment_prep.view_run(pid, outcome.run_id).run
        draft = get_draft(pid, outcome.run_id, outcome.review_round)
        check_leak("draft", draft.manifest, own)
        decided = prep_graph.decide(pid, outcome.run_id, action="approve",
                                    review_round=outcome.review_round,
                                    draft_hash=run.draft_hash)  # fmt: skip
        conditions["gold_decision"] = True
        conditions["approved"] = decided.status == "approved"
        prepared = appointment_prep.authorize(pid, outcome.run_id, prepared_seq=0)
        conditions["authorized"] = prepared.patient_id == pid
        record = next(e for e in appointment_prep.history(pid, outcome.run_id).exports
                      if e.id == prepared.export_id)  # fmt: skip
        header = render_md.render_header(prepared.export_id, prepared.verified_at,
                                         record.format_version)  # fmt: skip
        text = prepared.data.decode("utf-8")
        conditions["body_hash"] = (
            text.startswith(header)
            and render_md.body_hash(text[len(header) :]) == record.body_hash
            and render_md.content_hash(prepared.data) == record.content_hash
        )
        referenced = set(_UUID.findall(text)) & split_doc_ids
        if record.patient_id != pid or prepared.patient_id != pid:
            referenced.add("patient_id_mismatch")
        check_leak("export", None, own, referenced=referenced)
        offer = appointment_prep.check_offer(pid, outcome.run_id, prepared.export_id,
                                             prepared.data)  # fmt: skip
        current = appointment_prep.evidence_state(pid, outcome.run_id).state == "current"
        conditions["verified"] = offer.ok and current
        conditions["no_error"] = True
    except Exception as exc:  # recorded by class only; the run counts as incomplete
        return {"patient_key": key, "conditions": conditions, "error": type(exc).__name__}
    return {"patient_key": key, "conditions": conditions, "error": None}


# --- reports ----------------------------------------------------------------------------------


def judge(result: Mapping[str, Any], targets: Mapping[str, list]) -> dict[str, Any]:
    verdicts = {}
    for name, (op, want) in targets.items():
        entry = result.get(name)
        got = entry.get("value") if isinstance(entry, dict) else None
        if isinstance(entry, dict) and entry.get("n") == 0:
            got = None  # an empty count is n/a, never met (same rule as an empty denominator)
        if got is None:
            verdicts[name] = None
        elif op == ">=":
            verdicts[name] = got >= want
        elif op == "<=":
            verdicts[name] = got <= want
        else:
            verdicts[name] = got == want
    return verdicts


def header(
    split: str,
    hashes: Mapping[str, str],
    guard_history: list | None,
    database: Mapping[str, str] | None = None,
) -> dict[str, Any]:
    """Run metadata. ``database``: the connected server's versions (read when omitted)."""
    return {
        "dataset": gen.DATASET,
        "split": split,
        "run_at": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
        "code_digest": repro.code_digest(),
        "git": repro.git_state(),
        "dataset_hashes": dict(hashes),
        "versions": repro.version_constants(),
        "model_revisions": repro.model_revisions(),
        "packages": repro.package_versions(),
        "database": dict(database) if database is not None else repro.database_versions(),
        "cost": {"external_usd": "0.00", "local_compute": "not monetized"},
        "limitation": gen.LIMITATION,
        "attempts": guard_history,
    }


def _cell(entry: Any) -> str:
    if isinstance(entry, dict) and "den" in entry:
        v = entry["value"]
        shown = "n/a" if v is None else f"{v:.4f}"
        flag = " (small sample)" if entry["den"] and entry["den"] < SMALL_SAMPLE else ""
        return f"{shown} ({entry['num']} / {entry['den']}){flag}"
    if isinstance(entry, dict) and "n" in entry:
        v = entry["value"]
        shown = "n/a" if v is None else (f"{v:.4f}" if isinstance(v, float) else str(v))
        return f"{shown} (n = {entry['n']})"
    return str(entry)


def markdown(report: Mapping[str, Any]) -> str:
    h = report["header"]
    out = [
        f"# {h['dataset']} — {h['split']}",
        "",
        f"- Run at: {h['run_at']}",
        f"- Code digest: `{h['code_digest']}`",
        f"- Dataset manifest SHA-256: `{h['dataset_hashes'].get('manifest_sha256', '')}`",
        f"- Database: PostgreSQL {h['database']['postgresql_server']}; "
        f"pgvector {h['database']['pgvector']}",
        f"- Retrieval mode: {report['retrieval_mode']}",
        f"- Cost: external ${h['cost']['external_usd']}; "
        f"local compute {h['cost']['local_compute']}",
        f"- Limitation: {h['limitation']}",
        "",
        "| Metric | Value (num / den) | Target | Met |",
        "|---|---|---|---|",
    ]
    targets = report["targets"]
    for name, entry in report["metrics"].items():
        if name in ("E4_per_field", "E16_per_category", "E16_confusion", "E18_conditions"):
            continue
        target = " ".join(str(x) for x in targets[name]) if name in targets else "reported"
        met = report["verdicts"].get(name)
        out.append(f"| {name} | {_cell(entry)} | {target} | {'' if met is None else met} |")
    out += ["", "## E4 per field", "", "| Field | Precision | Recall |", "|---|---|---|"]
    for name, f in report["metrics"]["E4_per_field"].items():
        out.append(f"| {name} | {_cell(f['precision'])} | {_cell(f['recall'])} |")
    out += ["", "## E16 per category", ""]
    out += [f"- {k}: {_cell(v)}" for k, v in report["metrics"]["E16_per_category"].items()]
    out += ["", "## E16 confusion (expected -> observed)", ""]
    out += [f"- {k}: {v}" for k, v in report["metrics"]["E16_confusion"].items()]
    out += ["", "## E18 conditions met (of runs)", ""]
    out += [f"- {k}: {v}" for k, v in report["metrics"]["E18_conditions"].items()]
    if h["attempts"]:
        out += ["", "## Held-out attempts", ""]
        for a in h["attempts"]:
            out.append(
                f"- attempt {a['attempt']}: {a['status']}, partial items {a['partial_items']}, "
                f"authorization {a['authorization_sha256'] or 'none'}"
            )
    return "\n".join(out) + "\n"


def _report(split: str, hashes: Mapping[str, str], evaluated: dict, history: list | None) -> dict:
    manifest, _, _ = load_dataset()
    return {
        "header": header(split, hashes, history),
        **evaluated,
        "targets": manifest["targets"],
        "hard_gates": manifest["hard_gates"],
        "verdicts": judge(evaluated["metrics"], manifest["targets"]),
    }


# --- commands ---------------------------------------------------------------------------------


def guard() -> HeldoutGuard:
    return HeldoutGuard(WORK_DIR, gen.DATASET)


def dev() -> Path:
    if not guard().dev_allowed():
        raise EvaluationError("refused: a held-out attempt exists; dev runs are closed")
    manifest, _, _ = load_dataset()
    hashes = verify_dataset(manifest)
    evaluated = evaluate_split(gen.DEV, lambda item: None)
    report = _report(gen.DEV, hashes, evaluated, None)
    REPORT_DIR.mkdir(parents=True, exist_ok=True)
    (REPORT_DIR / "dev.json").write_bytes(_dump(report))
    (REPORT_DIR / "dev.md").write_text(markdown(report), encoding="utf-8")
    return REPORT_DIR / "dev.md"


def approve_review(reviewer: str) -> Path:
    manifest, _, _ = load_dataset()
    hashes = verify_dataset(manifest)
    if not (REPORT_DIR / "dev.json").is_file():
        raise EvaluationError("refused: run the dev split before the review")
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
    manifest, _, _ = load_dataset()
    hashes = verify_dataset(manifest)
    if not REVIEW_FILE.is_file():
        raise EvaluationError("refused: no owner review (run approve-review after dev)")
    review = json.loads(REVIEW_FILE.read_text(encoding="utf-8"))
    for name, value in hashes.items():
        if review.get(name) != value:
            raise EvaluationError(f"refused: {name} differs from the reviewed value")
    digest = repro.code_digest()
    if review.get("code_digest") != digest:
        raise EvaluationError("refused: the code changed after the review")
    return {**hashes, "code_digest": digest, "review_sha256": repro.sha256_file(REVIEW_FILE)}


def heldout(recover: str | None = None) -> Path:
    pre = heldout_preconditions()
    g = guard()
    attempt = g.recover(recover, preconditions=pre) if recover else g.acquire(preconditions=pre)
    with g.failing_on_error(attempt):
        evaluated = evaluate_split(gen.HELDOUT, lambda item: g.record(attempt, item))
        report = _report(gen.HELDOUT, pre, evaluated, g.history())
        reports = {
            REPORT_DIR / "heldout.json": _dump(report),
            REPORT_DIR / "heldout.md": markdown(report).encode("utf-8"),
        }
        g.complete(attempt, reports)
    return REPORT_DIR / "heldout.md"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m evals.run_system")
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
        print(str(exc), file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
