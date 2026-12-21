"""Phase 9 Task B1: the demo dataset is reproducible, fictional, disjoint and tells its story."""

import hashlib
import json
from pathlib import Path

import pypdfium2 as pdfium
import pytest

from evals.synthetic import demo
from evals.synthetic.render import DISCLAIMER

SYNTHETIC_ROOT = demo.ROOT / "data" / "synthetic"


@pytest.fixture(scope="module")
def docs() -> list[demo.DemoDocument]:
    return demo.documents()


def _page_texts(pdf: bytes) -> list[str]:
    document = pdfium.PdfDocument(pdf)
    try:
        return [document[i].get_textpage().get_text_range() for i in range(len(document))]
    finally:
        document.close()


def _text(doc: demo.DemoDocument) -> str:
    return "\n".join(_page_texts(doc.pdf))


def _by_key(docs: list[demo.DemoDocument]) -> dict[str, demo.DemoDocument]:
    return {d.key: d for d in docs}


def test_two_builds_give_identical_bytes(docs, tmp_path: Path) -> None:
    again = demo.documents()
    assert [d.pdf for d in docs] == [d.pdf for d in again]
    first, second = tmp_path / "one", tmp_path / "two"
    demo.build(first)
    demo.build(second)
    for path in sorted(p for p in first.rglob("*") if p.is_file()):
        assert path.read_bytes() == (second / path.relative_to(first)).read_bytes()


def test_size_matches_the_plan(docs) -> None:
    assert len(docs) == 13
    assert sum(d.pages for d in docs) == 25
    assert {d.patient_key for d in docs} == {"DA", "DB"}
    for doc in docs:
        assert len(pdfium.PdfDocument(doc.pdf)) == doc.pages


def test_every_page_carries_the_synthetic_disclaimer(docs) -> None:
    for doc in docs:
        pages = _page_texts(doc.scanned_from or doc.pdf)
        assert pages and all(DISCLAIMER in page for page in pages), doc.key


def test_the_scan_has_no_text_layer(docs) -> None:
    scan = _by_key(docs)["A-SCAN-2023"]
    assert scan.scanned_from is not None
    assert all(not page.strip() for page in _page_texts(scan.pdf))


def test_story_elements_are_printed(docs) -> None:
    by_key = _by_key(docs)
    a, b = demo.PATIENT_A.display_name, demo.PATIENT_B.display_name
    for doc in docs:
        text = _text(doc) if doc.scanned_from is None else "\n".join(_page_texts(doc.scanned_from))
        owner = b if doc.key.startswith("B-") or doc.key == "A-MISFILED" else a
        other = a if owner == b else b
        assert owner in text and other not in text, doc.key
    assert "07/04/2025" in _text(by_key["A-LAB-2025"])
    assert "No known drug allergies" in _text(by_key["A-DS-2024"])
    assert "Penicillin" in _text(by_key["A-AL-2024"])
    rx1, rx2 = _text(by_key["A-RX-2023"]), _text(by_key["A-RX-2024"])
    assert "Placebozide 10 mg" in rx1 and "Placebozide 20 mg" in rx2
    assert "Pretendipine" not in rx1 and "Pretendipine" in rx2
    assert "Demoprazole" in rx2  # listed as stopped
    copy, original = by_key["A-LAB-2024-COPY"], by_key["A-LAB-2024"]
    assert copy.pdf != original.pdf


def test_expected_states(docs) -> None:
    states = {d.key: d.expected["state"] for d in docs}
    assert states.pop("A-MISFILED") == "needs_review"
    assert set(states.values()) == {"processed"}
    assert _by_key(docs)["A-MISFILED"].expected["reason"] == "identity_mismatch"


def test_no_overlap_with_any_existing_dataset(docs) -> None:
    report = demo.overlap_report(demo.manifest(docs), SYNTHETIC_ROOT)
    assert report["not_checkable"] == []
    assert "system_v1" in report["compared_with"]
    assert "system_v1" not in report["pdf_not_checkable"]
    assert report["collisions"] == 0, report["collisions_per_dataset"]


def test_overlap_is_detected(docs, tmp_path: Path) -> None:
    root = tmp_path / "synthetic"
    other = root / "lab_v0"
    other.mkdir(parents=True)
    patient = {"patient_key": "X", "display_name": demo.PATIENT_A.display_name,
               "date_of_birth": demo.PATIENT_A.date_of_birth}  # fmt: skip
    files = {"pdfs/x.pdf": {"sha256": hashlib.sha256(docs[0].pdf).hexdigest()}}
    (other / "manifest.json").write_text(json.dumps({"dataset": "lab_v0", "files": files}))
    (other / "ground_truth.json").write_text(json.dumps([patient]))
    (root / "unknown_v9").mkdir()
    report = demo.overlap_report(demo.manifest(docs), root)
    assert report["collisions_per_dataset"]["lab_v0"] == {
        "identities": 1, "names": 1, "pdf_sha256": 1,
    }  # fmt: skip
    assert report["not_checkable"] == ["unknown_v9"]


def test_build_refuses_to_overwrite_a_different_build(tmp_path: Path) -> None:
    out = tmp_path / "demo"
    assert demo.build(out)["written"] is True
    assert demo.build(out)["written"] is False  # identical: left alone
    (out / "pdfs" / "A-LAB-2022.pdf").write_bytes(b"%PDF-changed")
    with pytest.raises(demo.DemoBuildError):
        demo.build(out)
    with pytest.raises(demo.DemoBuildError):
        demo.load_manifest(out)


def test_manifest_counts(docs) -> None:
    data = demo.manifest(docs)
    assert data["counts"] == {"patients": 2, "documents": 13, "pages": 25}
    assert data["purpose"].startswith("demo only")
