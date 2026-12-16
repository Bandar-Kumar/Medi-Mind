"""Dataset independence checker (Phase 8 WS2, PHASE_8_PLAN §8.2): planted collisions are caught.

Every dataset here is a tiny fake written to ``tmp_path``; no real dataset is read or changed.
"""

import json
from pathlib import Path
from typing import Any

import pytest

from evals.independence import IndependenceError, check, normalize_question

NAME, DOB = "Fictional Person", "1980-01-01"


def _write(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload), encoding="utf-8")


def _lab(root: Path, *, key: str = "P01", name: str = "Other Person", sha: str = "a" * 64) -> None:
    d = root / "lab_v0"
    _write(
        d / "manifest.json",
        {
            "dataset": "lab_v0",
            "split": {"dev": [key], "heldout": []},
            "files": {"ground_truth.json": {"sha256": "0" * 64}, "pdfs/x.pdf": {"sha256": sha}},
        },
    )
    _write(
        d / "ground_truth.json", [{"patient_key": key, "display_name": name, "date_of_birth": DOB}]
    )


def _copilot(root: Path, *, heldout_text: str = "an older held-out question") -> None:
    d = root / "copilot_v1"
    _write(d / "manifest.json", {"dataset": "copilot_v1"})
    _write(d / "dev.json", {"questions": [{"text": "What is my latest HbA1c?"}]})
    _write(d / "heldout.json", {"questions": [{"text": heldout_text}]})


def _workflows(root: Path, *, gold: dict[str, Any] | None = None) -> None:
    d = root / "agentic_workflows_v1"
    _write(d / "manifest.json", {"dataset": "agentic_workflows_v1"})
    _write(d / "dev.json", [])
    _write(d / "heldout.json", [{"id": "WH01", "request": {"r": 1}, "gold": gold or {"g": 1}}])


def _system(
    root: Path,
    *,
    key: str = "S01",
    name: str = NAME,
    sha: str = "b" * 64,
    dev_q: str = "Which laboratory prepared my report dated 2026-03-01?",
    heldout_q: str = "A fresh held-out question",
    templates: tuple[str, ...] = (),
    namesakes: tuple[dict[str, str], ...] = (),
    heldout_key: str = "S02",
) -> Path:
    d = root / "system_v1"
    _write(
        d / "manifest.json",
        {
            "dataset": "system_v1",
            "split": {"dev": [key], "heldout": [heldout_key]},
            "files": {"pdfs/S.pdf": {"sha256": sha}},
            "template_probes": list(templates),
            "declared_namesakes": list(namesakes),
        },
    )
    patients = [
        {
            "patient_key": k,
            "display_name": n,
            "date_of_birth": DOB,
            "split": s,
            "documents": [{"doc_key": f"{k}-CL", "kind": kind, "gold": {"state": "processed"}}],
        }
        for k, n, s, kind in (
            (key, name, "dev", "lab"),
            (heldout_key, "Held Person", "heldout", "x"),
        )
    ]
    _write(d / "ground_truth.json", patients)
    _write(d / "questions.json", {"dev": [{"text": dev_q}], "heldout": [{"text": heldout_q}]})
    return d


def _clean_root(tmp_path: Path) -> Path:
    _lab(tmp_path)
    _copilot(tmp_path)
    _workflows(tmp_path)
    return _system(tmp_path)


def test_clean_candidate_passes(tmp_path: Path) -> None:
    result = check(_clean_root(tmp_path), tmp_path)
    assert result["passed"] is True
    assert result["compared_with"] == ["agentic_workflows_v1", "copilot_v1", "lab_v0"]
    assert result["pdf_not_checkable_against"] == ["agentic_workflows_v1", "copilot_v1"]


def test_reused_patient_key_is_a_collision(tmp_path: Path) -> None:
    _lab(tmp_path, key="S01")
    _copilot(tmp_path)
    _workflows(tmp_path)
    result = check(_system(tmp_path), tmp_path)
    assert result["passed"] is False
    assert result["collisions_per_dataset"]["lab_v0"]["patient_keys"] == 1


def test_identity_collision_ignores_case_and_punctuation(tmp_path: Path) -> None:
    _lab(tmp_path, name="fictional  person.")
    _copilot(tmp_path)
    _workflows(tmp_path)
    result = check(_system(tmp_path), tmp_path)
    assert result["collisions_per_dataset"]["lab_v0"]["identities"] == 1
    assert result["passed"] is False


def test_declared_namesake_is_allowed(tmp_path: Path) -> None:
    _lab(tmp_path, name=NAME)
    _copilot(tmp_path)
    _workflows(tmp_path)
    candidate = _system(tmp_path, namesakes=({"name": NAME, "date_of_birth": DOB},))
    assert check(candidate, tmp_path)["passed"] is True


def test_shared_pdf_hash_is_a_collision(tmp_path: Path) -> None:
    _lab(tmp_path, sha="c" * 64)
    _copilot(tmp_path)
    _workflows(tmp_path)
    result = check(_system(tmp_path, sha="c" * 64), tmp_path)
    assert result["collisions_per_dataset"]["lab_v0"]["pdf_sha256"] == 1


def test_earlier_heldout_question_is_a_collision_after_normalization(tmp_path: Path) -> None:
    _lab(tmp_path)
    _copilot(tmp_path, heldout_text="Which LABORATORY prepared my report, dated 2026-03-01")
    _workflows(tmp_path)
    result = check(_system(tmp_path), tmp_path)
    assert result["collisions_per_dataset"]["copilot_v1"]["questions"] == 1


def test_earlier_dev_question_needs_a_template_declaration(tmp_path: Path) -> None:
    _lab(tmp_path)
    _copilot(tmp_path)
    _workflows(tmp_path)
    reused = "What is my latest HbA1c?"
    assert check(_system(tmp_path, dev_q=reused), tmp_path)["passed"] is False
    allowed = _system(tmp_path, dev_q=reused, templates=(reused,))
    assert check(allowed, tmp_path)["passed"] is True


def test_report_holds_hashes_never_values(tmp_path: Path) -> None:
    _lab(tmp_path, name=NAME)
    _copilot(tmp_path)
    _workflows(tmp_path)
    text = json.dumps(check(_system(tmp_path), tmp_path))
    assert NAME not in text and normalize_question(NAME) not in text and DOB not in text


def test_internal_split_overlap_is_a_collision(tmp_path: Path) -> None:
    _lab(tmp_path)
    _copilot(tmp_path)
    _workflows(tmp_path)
    same = "The same question in both splits"
    result = check(_system(tmp_path, dev_q=same, heldout_q=same), tmp_path)
    assert result["internal_overlap"]["questions"] == 1
    assert result["passed"] is False


def test_internal_patient_key_overlap_is_a_collision(tmp_path: Path) -> None:
    _lab(tmp_path)
    _copilot(tmp_path)
    _workflows(tmp_path)
    result = check(_system(tmp_path, heldout_key="S01"), tmp_path)
    assert result["internal_overlap"]["patient_keys"] == 1


def test_unknown_dataset_layout_fails_closed(tmp_path: Path) -> None:
    candidate = _clean_root(tmp_path)
    (tmp_path / "mystery_v9").mkdir()
    with pytest.raises(IndependenceError, match="no adapter"):
        check(candidate, tmp_path)


def test_unreadable_dataset_fails_closed(tmp_path: Path) -> None:
    candidate = _clean_root(tmp_path)
    (tmp_path / "lab_v0" / "ground_truth.json").write_text("{not json", encoding="utf-8")
    with pytest.raises(IndependenceError, match="cannot be read"):
        check(candidate, tmp_path)


def test_unexpected_layout_fails_closed(tmp_path: Path) -> None:
    candidate = _clean_root(tmp_path)
    _write(tmp_path / "lab_v0" / "ground_truth.json", [{"no_key": 1}])
    with pytest.raises(IndependenceError, match="unexpected layout"):
        check(candidate, tmp_path)


def test_every_dataset_on_disk_has_an_adapter() -> None:
    from evals.independence import ADAPTERS, DATA_ROOT

    on_disk = {p.name for p in DATA_ROOT.iterdir() if p.is_dir()}
    assert on_disk <= set(ADAPTERS)
