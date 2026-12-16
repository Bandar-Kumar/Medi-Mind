"""Dataset independence checker (Phase 8 WS2; PHASE_8_PLAN §8.2 [R2-2], ADR-047).

    uv run python -m evals.independence data/synthetic/system_v1

Runs at ``build`` (a collision fails the build) and again as a held-out precondition. It reads
EVERY other dataset under ``data/synthetic/`` through an adapter written for that dataset's layout.
A dataset with no adapter fails closed (``IndependenceError``): it is never skipped silently.

Checks, candidate against every earlier dataset (dev AND held-out unless stated):
1. patient keys: no key reused (keys are dataset-local labels such as ``P01``; a fresh dataset
   uses its own prefix, so any reuse is a collision);
2. identity tuples: normalized (name, date of birth) pairs never repeat. A synthetic namesake is
   allowed only when the candidate's manifest declares it (``declared_namesakes``);
3. source documents: the SHA-256 of every candidate PDF is disjoint from every earlier PDF on
   disk (hashes from the earlier manifests). Datasets that store no PDFs are reported as
   "not checkable", never as passed;
4. questions and scenarios: normalized question text, a scenario fingerprint (canonical JSON of the
   specification with the scenario's own ids replaced by a placeholder) and a gold fingerprint
   must be disjoint from every earlier HELD-OUT set. Overlap with an earlier DEV set is allowed
   only for fixed template probes the candidate's manifest declares (``template_probes``);
5. internal: the candidate's own dev and held-out splits share no patient key, question or
   scenario.

Output (``independence.json``): counts and the SHA-256 of each colliding value, never the value
itself (no names, dates of birth or question text).
"""

import argparse
import hashlib
import json
import re
import sys
import unicodedata
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
DATA_ROOT = ROOT / "data" / "synthetic"
SCHEMA = "medimind-independence-1"


class IndependenceError(Exception):
    """A dataset cannot be read safely; the check fails closed."""


@dataclass
class Facts:
    """What one dataset contributes to the comparison (all values normalized)."""

    dataset: str
    keys: set[str] = field(default_factory=set)
    keys_by_split: dict[str, set[str]] = field(default_factory=dict)
    identities: set[tuple[str, str]] = field(default_factory=set)
    pdf_sha256: set[str] = field(default_factory=set)
    pdf_checkable: bool = False
    questions: dict[str, set[str]] = field(default_factory=dict)  # split -> normalized texts
    scenarios: dict[str, set[str]] = field(default_factory=dict)  # split -> fingerprints
    gold: dict[str, set[str]] = field(default_factory=dict)  # split -> fingerprints
    template_probes: set[str] = field(default_factory=set)
    declared_namesakes: set[tuple[str, str]] = field(default_factory=set)


# --- normalization --------------------------------------------------------------------------------


def _nfkc(text: str) -> str:
    return unicodedata.normalize("NFKC", text).casefold()


def normalize_name(name: str) -> str:
    cleaned = re.sub(r"[^\w\s]", " ", _nfkc(name))
    return " ".join(cleaned.split())


def normalize_question(text: str) -> str:
    cleaned = re.sub(r"[^\w\s]", " ", _nfkc(text))
    return " ".join(cleaned.split())


def identity_tuple(name: str, date_of_birth: str | None) -> tuple[str, str]:
    return normalize_name(name), (date_of_birth or "").strip()


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def fingerprint(value: Any, own_ids: Iterable[str] = ()) -> str:
    """SHA-256 of the canonical JSON with the given ids replaced by a placeholder."""
    text = _canonical(value)
    for own in sorted(set(own_ids), key=len, reverse=True):
        if own:
            text = text.replace(own, "<ID>")
    return sha256_text(text)


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _load(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise IndependenceError(f"{path.parent.name}/{path.name} cannot be read") from None


# --- adapters (one per known layout; unknown fails closed) ----------------------------------------


def _manifest(directory: Path) -> dict[str, Any]:
    return _load(directory / "manifest.json")


def _pdfs_from_manifest(facts: Facts, manifest: dict[str, Any]) -> None:
    files = manifest.get("files", {})
    facts.pdf_sha256 = {e["sha256"] for p, e in files.items() if p.startswith("pdfs/")}
    facts.pdf_checkable = bool(facts.pdf_sha256)


def _patients_with_split(directory: Path) -> Facts:
    """lab_v0/v1, doctype_v0, extract_v0, identity_v0/v1, clinical_v1, system_v1."""
    manifest = _manifest(directory)
    truth = _load(directory / "ground_truth.json")
    if not isinstance(truth, list):
        raise IndependenceError(f"{directory.name}: ground_truth.json is not a patient list")
    facts = Facts(manifest["dataset"])
    split = manifest.get("split", {})
    for name in ("dev", "heldout"):
        facts.keys_by_split[name] = set(split.get(name, ()))
    for patient in truth:
        key = patient["patient_key"]
        facts.keys.add(key)
        facts.identities.add(identity_tuple(patient["display_name"], patient["date_of_birth"]))
        which = patient.get("split") or next(
            (s for s, keys in facts.keys_by_split.items() if key in keys), "dev"
        )
        for q in patient.get("questions", ()):  # clinical_v1
            facts.questions.setdefault(which, set()).add(normalize_question(q["text"]))
    _pdfs_from_manifest(facts, manifest)
    return facts


def _system(directory: Path) -> Facts:
    facts = _patients_with_split(directory)
    manifest = _manifest(directory)
    questions = _load(directory / "questions.json")
    for split, items in questions.items():
        texts = {normalize_question(q["text"]) for q in items}
        facts.questions.setdefault(split, set()).update(texts)
    truth = _load(directory / "ground_truth.json")
    for patient in truth:
        own = [patient["patient_key"], *(d["doc_key"] for d in patient["documents"])]
        spec = [{k: v for k, v in d.items() if k != "gold"} for d in patient["documents"]]
        gold = [d.get("gold") for d in patient["documents"]]
        facts.scenarios.setdefault(patient["split"], set()).add(fingerprint(spec, own))
        facts.gold.setdefault(patient["split"], set()).add(fingerprint(gold, own))
    facts.template_probes = {normalize_question(t) for t in manifest.get("template_probes", ())}
    facts.declared_namesakes = {
        identity_tuple(n["name"], n["date_of_birth"])
        for n in manifest.get("declared_namesakes", ())
    }
    return facts


def _longitudinal(directory: Path) -> Facts:
    manifest = _manifest(directory)
    facts = Facts(manifest["dataset"])
    for split in ("dev", "heldout"):
        path = directory / f"{split}.json"
        if not path.is_file():
            continue
        data = _load(path)
        facts.keys_by_split[split] = set()
        for patient in data["patients"]:
            facts.keys.add(patient["patient_key"])
            facts.keys_by_split[split].add(patient["patient_key"])
            facts.identities.add(
                identity_tuple(patient["display_name"], patient.get("date_of_birth"))
            )
    return facts  # pages are stored as text by the loader: no PDF on disk (not checkable)


def _copilot(directory: Path) -> Facts:
    manifest = _manifest(directory)
    facts = Facts(manifest["dataset"])
    for split in ("dev", "heldout"):
        data = _load(directory / f"{split}.json")
        facts.questions[split] = {normalize_question(q["text"]) for q in data["questions"]}
    return facts  # questions over other datasets' patients: no patients or PDFs of its own


def _workflows(directory: Path) -> Facts:
    manifest = _manifest(directory)
    facts = Facts(manifest["dataset"])
    for split in ("dev", "heldout"):
        scenarios = _load(directory / f"{split}.json")
        facts.keys_by_split[split] = set()
        for s in scenarios:
            sid = s["id"]
            facts.keys.add(sid)
            facts.keys_by_split[split].add(sid)
            spec = {k: v for k, v in s.items() if k not in ("id", "gold", "description")}
            facts.scenarios.setdefault(split, set()).add(fingerprint(spec, [sid]))
            facts.gold.setdefault(split, set()).add(fingerprint(s["gold"], [sid]))
    facts.template_probes = set()
    return facts


ADAPTERS: dict[str, Callable[[Path], Facts]] = {
    "lab_v0": _patients_with_split,
    "lab_v1": _patients_with_split,
    "doctype_v0": _patients_with_split,
    "extract_v0": _patients_with_split,
    "identity_v0": _patients_with_split,
    "identity_v1": _patients_with_split,
    "clinical_v1": _patients_with_split,
    "longitudinal_v0": _longitudinal,
    "longitudinal_v1": _longitudinal,
    "copilot_v0": _copilot,
    "copilot_v1": _copilot,
    "agentic_workflows_v1": _workflows,
    "agentic_workflows_v2": _workflows,
    "system_v1": _system,
}


def read_dataset(directory: Path) -> Facts:
    adapter = ADAPTERS.get(directory.name)
    if adapter is None:
        raise IndependenceError(f"{directory.name}: no adapter for this dataset layout")
    try:
        return adapter(directory)
    except (KeyError, TypeError, AttributeError):
        raise IndependenceError(f"{directory.name}: unexpected layout") from None


# --- the check ------------------------------------------------------------------------------------


def _hashes(values: Iterable[Any]) -> list[str]:
    return sorted(sha256_text(_canonical(v)) for v in values)


def _all(split_map: dict[str, set[str]]) -> set[str]:
    return set().union(*split_map.values()) if split_map else set()


def check(candidate_dir: Path, data_root: Path = DATA_ROOT) -> dict[str, Any]:
    """Compare ``candidate_dir`` with every other dataset under ``data_root``."""
    candidate = read_dataset(candidate_dir)
    others = sorted(p for p in data_root.iterdir() if p.is_dir() and p != candidate_dir)
    collisions: dict[str, list[str]] = {
        "patient_keys": [], "identities": [], "pdf_sha256": [], "questions": [],
        "scenarios": [], "gold": [],
    }  # fmt: skip
    per_dataset: dict[str, dict[str, int]] = {}
    not_checkable: list[str] = []
    cand_questions, cand_scenarios, cand_gold = (
        _all(candidate.questions), _all(candidate.scenarios), _all(candidate.gold),
    )  # fmt: skip
    for directory in others:
        earlier = read_dataset(directory)
        found = {
            "patient_keys": candidate.keys & earlier.keys,
            "identities": (candidate.identities & earlier.identities)
            - candidate.declared_namesakes,
            "pdf_sha256": candidate.pdf_sha256 & earlier.pdf_sha256,
            "questions": (cand_questions & earlier.questions.get("heldout", set()))
            | ((cand_questions & earlier.questions.get("dev", set())) - candidate.template_probes),
            "scenarios": (cand_scenarios & earlier.scenarios.get("heldout", set()))
            | (cand_scenarios & earlier.scenarios.get("dev", set())),
            "gold": (cand_gold & earlier.gold.get("heldout", set()))
            | (cand_gold & earlier.gold.get("dev", set())),
        }
        if candidate.pdf_sha256 and not earlier.pdf_checkable:
            not_checkable.append(earlier.dataset)
        per_dataset[earlier.dataset] = {name: len(values) for name, values in found.items()}
        for name, values in found.items():
            collisions[name].extend(_hashes(values))
    internal = {
        "patient_keys": candidate.keys_by_split.get("dev", set())
        & candidate.keys_by_split.get("heldout", set()),
        "questions": candidate.questions.get("dev", set())
        & candidate.questions.get("heldout", set()),
        "scenarios": candidate.scenarios.get("dev", set())
        & candidate.scenarios.get("heldout", set()),
    }
    collision_count = sum(len(v) for v in collisions.values()) + sum(
        len(v) for v in internal.values()
    )
    return {
        "schema": SCHEMA,
        "dataset": candidate.dataset,
        "compared_with": sorted(per_dataset),
        "counts": {
            "patient_keys": len(candidate.keys),
            "identities": len(candidate.identities),
            "pdfs": len(candidate.pdf_sha256),
            "questions": len(cand_questions),
            "scenarios": len(cand_scenarios),
            "gold": len(cand_gold),
            "declared_template_probes": len(candidate.template_probes),
            "declared_namesakes": len(candidate.declared_namesakes),
        },
        "collisions_per_dataset": per_dataset,
        "colliding_sha256": {k: sorted(set(v)) for k, v in collisions.items()},
        "internal_overlap": {k: len(v) for k, v in internal.items()},
        "pdf_not_checkable_against": sorted(set(not_checkable)),
        "passed": collision_count == 0,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m evals.independence")
    parser.add_argument("dataset", type=Path, help="the candidate dataset directory")
    args = parser.parse_args(argv)
    try:
        result = check(args.dataset.resolve(), args.dataset.resolve().parent)
    except IndependenceError as exc:
        print(f"refused: {exc}", file=sys.stderr)
        return 2
    print(json.dumps({k: result[k] for k in ("dataset", "counts", "internal_overlap", "passed")}))
    return 0 if result["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
