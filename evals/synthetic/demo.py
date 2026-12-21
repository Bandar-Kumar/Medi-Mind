"""Demo dataset ``demo_v1`` (Phase 9 Task B1; docs/PHASE_9_PLAN.md §5.2, B1).

    uv run python -m evals.synthetic.demo            # writes data/demo/demo_v1 (git-ignored)

Two fictional patients and 13 synthetic PDFs (25 pages) for the walkthrough in docs/DEMO.md.
Built only from the existing generators (``generator``, ``extraction``, ``clinical``), with a
fixed seed, so two builds give identical bytes. Every page carries the synthetic disclaimer.
Nothing here is evaluation data: the dataset lives outside ``data/synthetic/`` and is never used
to score anything.

The story (``DOCUMENTS``), and what each element shows in the application:

Patient A (``DA``), all expected ``processed`` unless stated:
- ``A-LAB-2022``, ``A-LAB-2023``, ``A-LAB-2024``: lab reports across years (timeline, trends);
- ``A-LAB-2024-COPY``: the 2024 report re-issued in another layout (duplicate linking);
- ``A-LAB-2025``: printed date 07/04/2025, day and month both <= 12 (awaiting review);
- ``A-SCAN-2023``: a scanned report without a text layer (OCR; every fact needs review);
- ``A-RX-2023``, ``A-RX-2024``: two prescriptions, one changed, one stopped, one new
  (comparison);
- ``A-DS-2024``: a discharge summary stating "No known drug allergies";
- ``A-AL-2024``: an allergy record with a penicillin allergy (a conflict, shown not resolved);
- ``A-MISFILED``: one of B's reports filed under A: ``needs_review``, identity mismatch, not
  indexed.

Patient B (``DB``): ``B-LAB-2023``, ``B-LAB-2024``, B's own records (patient isolation).

The expected states are what the seeder (``evals/seed_demo.py``) checks after processing. A
different state is reported as a finding; the data is never edited to match.
"""

import argparse
import dataclasses
import datetime as dt
import hashlib
import json
import random
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from evals.synthetic import clinical, extraction
from evals.synthetic.clinical import Doc, Med
from evals.synthetic.generator import PatientTruth, ReportTruth, _report

DATASET = "demo_v1"
GENERATOR_VERSION = "1.0"
SEED = 20261221
ROOT = Path(__file__).resolve().parents[2]
DEFAULT_OUT = ROOT / "data" / "demo" / DATASET

PROCESSED = {"state": "processed"}
MISMATCH = {"state": "needs_review", "blocked_stage": "index", "reason": "identity_mismatch"}

# Fictional identities, chosen to be absent from every dataset under data/synthetic/ (the
# overlap check in ``overlap_report`` proves it on each build).
PATIENT_A = PatientTruth("DA", "Ritika Demofield", "1968-08-19", "F", (), ())
PATIENT_B = PatientTruth("DB", "Arnav Mockingdale", "1991-11-23", "M", (), ())
_CLINICIAN = "Dr. Kiran Imaginary (Fictional), MBBS, MD"


class DemoBuildError(Exception):
    """The demo dataset cannot be written safely (an existing build differs)."""


@dataclass(frozen=True)
class DemoDocument:
    key: str
    patient_key: str  # the patient the document is FILED under
    element: str
    pdf: bytes
    pages: int
    expected: dict[str, str]
    scanned_from: bytes | None = None  # a scan's native source (its pages carry the disclaimer)


def _lab(rng: random.Random, patient: PatientTruth, index: int, date: dt.date,
         panels: list[str]) -> ReportTruth:  # fmt: skip
    return _report(rng, patient.patient_key, index, date, panels)


def _lab_documents(rng: random.Random) -> list[DemoDocument]:
    a, b = PATIENT_A, PATIENT_B
    yearly = ["cbc", "diabetes", "kft", "lipid", "lft"]  # three pages: trends across years
    a22 = _lab(rng, a, 1, dt.date(2022, 3, 17), yearly)
    a23 = _lab(rng, a, 2, dt.date(2023, 6, 21), yearly)
    a24 = _lab(rng, a, 3, dt.date(2024, 2, 14), yearly)
    a25 = _lab(rng, a, 4, dt.date(2025, 4, 7), yearly)  # ambiguous date: 07/04/2025
    scan = _lab(rng, a, 5, dt.date(2023, 11, 23), ["cbc", "kft"])
    b23 = _lab(rng, b, 1, dt.date(2023, 8, 29), ["cbc", "thyroid", "vitamins"])
    b24 = _lab(rng, b, 2, dt.date(2024, 9, 18), ["cbc", "thyroid", "vitamins"])
    b24_misfiled = _lab(rng, b, 3, dt.date(2024, 12, 16), ["cbc", "thyroid"])
    # The re-issued copy: the same printed results in another layout (different bytes).
    copy_layout = next(lay for lay in ("grid", "plain", "compact") if lay != a24.layout)
    a24_copy = dataclasses.replace(a24, report_id="DA-R03-COPY", layout=copy_layout)

    def native(report: ReportTruth, patient: PatientTruth) -> bytes:
        return extraction._clean(patient, report)[0]

    scan_pdf = extraction.rasterize(native(scan, a), SEED + 1)
    rows = [
        ("A-LAB-2022", a, a22, native(a22, a), "lab report 2022", PROCESSED),
        ("A-LAB-2023", a, a23, native(a23, a), "lab report 2023", PROCESSED),
        ("A-LAB-2024", a, a24, native(a24, a), "lab report 2024", PROCESSED),
        ("A-LAB-2024-COPY", a, a24_copy, native(a24_copy, a), "same results, re-issued",
         PROCESSED),
        ("A-LAB-2025", a, a25, native(a25, a), "ambiguous printed date", PROCESSED),
        ("A-SCAN-2023", a, scan, scan_pdf, "scanned report (OCR)", PROCESSED),
        ("A-MISFILED", a, b24_misfiled, native(b24_misfiled, b), "B's report filed under A",
         MISMATCH),
        ("B-LAB-2023", b, b23, native(b23, b), "patient B lab report 2023", PROCESSED),
        ("B-LAB-2024", b, b24, native(b24, b), "patient B lab report 2024", PROCESSED),
    ]  # fmt: skip
    return [
        DemoDocument(key, filed.patient_key, element, pdf, len(report.pages), expected,
                     native(scan, a) if pdf is scan_pdf else None)
        for key, filed, report, pdf, element, expected in rows
    ]  # fmt: skip


def _clinical_documents(rng: random.Random) -> list[DemoDocument]:
    a = PATIENT_A
    rx1_meds = [
        Med("Tab.", "Fictomol", "500 mg", freq="1-0-1", duration="x 1 month"),
        Med("Tab.", "Placebozide", "10 mg", freq="OD", instr="after food"),
        Med("Cap.", "Demoprazole", "20 mg", freq="OD", instr="before food"),
    ]
    rx2_meds = [
        Med("Tab.", "Fictomol", "500 mg", freq="1-0-1", duration="x 1 month"),  # repeated
        Med("Tab.", "Placebozide", "20 mg", freq="OD", instr="after food"),  # strength changed
        Med("Tab.", "Pretendipine", "5 mg", freq="HS"),  # new
    ]
    stopped = [Med("Cap.", "Demoprazole", "20 mg")]  # explicitly stopped
    rx1 = Doc("A-RX-2023", "RX1", "prescription", None, dt.date(2023, 9, 18))
    clinical._prescription(rng, a, rx1, clinical.DEV, rx1_meds, [], _CLINICIAN)
    rx2 = Doc("A-RX-2024", "RX2", "prescription", None, dt.date(2024, 3, 19))
    clinical._prescription(rng, a, rx2, clinical.DEV, rx2_meds, stopped, _CLINICIAN)
    ds = Doc("A-DS-2024", "DS", "discharge_summary", None, dt.date(2024, 1, 25))
    ds_meds = [Med("Tab.", "Imaginol", "250 mg", freq="BD", duration="x 5 days")]
    clinical._discharge(rng, a, ds, clinical.DEV, dt.date(2024, 1, 21), ds_meds, None)
    al = Doc("A-AL-2024", "AL", "allergy_record", None, dt.date(2024, 5, 16))
    clinical._allergy_record(rng, a, al, [("Penicillin", "rash", "moderate", "confirmed")])
    elements = {
        rx1.document_id: "prescription 2023",
        rx2.document_id: "prescription 2024 (changed)",
        ds.document_id: "discharge summary: no known drug allergies",
        al.document_id: "allergy record: penicillin (conflict)",
    }
    return [
        DemoDocument(d.document_id, a.patient_key, elements[d.document_id], clinical._render(d),
                     len(d.pages), PROCESSED)
        for d in (rx1, rx2, ds, al)
    ]  # fmt: skip


def documents() -> list[DemoDocument]:
    """The 13 demo documents, in upload order (deterministic)."""
    rng = random.Random(SEED)
    return _lab_documents(rng) + _clinical_documents(rng)


def manifest(docs: list[DemoDocument]) -> dict[str, Any]:
    patients = [
        {"patient_key": p.patient_key, "display_name": p.display_name,
         "date_of_birth": p.date_of_birth}
        for p in (PATIENT_A, PATIENT_B)
    ]  # fmt: skip
    return {
        "dataset": DATASET,
        "generator_version": GENERATOR_VERSION,
        "seed": SEED,
        "purpose": "demo only; never evaluation data",
        "patients": patients,
        "documents": [
            {"key": d.key, "file": f"pdfs/{d.key}.pdf", "patient_key": d.patient_key,
             "element": d.element, "pages": d.pages, "expected": d.expected,
             "sha256": hashlib.sha256(d.pdf).hexdigest()}
            for d in docs
        ],
        "counts": {"patients": 2, "documents": len(docs), "pages": sum(d.pages for d in docs)},
    }  # fmt: skip


def _manifest_bytes(data: dict[str, Any]) -> bytes:
    return (json.dumps(data, indent=2, sort_keys=True) + "\n").encode("utf-8")


def build(out: Path = DEFAULT_OUT) -> dict[str, Any]:
    """Write the dataset; an identical existing build is left alone, a different one refused."""
    docs = documents()
    data = manifest(docs)
    files = {f"pdfs/{d.key}.pdf": d.pdf for d in docs} | {"manifest.json": _manifest_bytes(data)}
    if out.exists():
        for name, content in files.items():
            path = out / name
            if not path.is_file() or path.read_bytes() != content:
                raise DemoBuildError(f"refused: {name} differs from this build; not overwritten")
        return {"written": False, **data["counts"]}
    (out / "pdfs").mkdir(parents=True)
    for name, content in files.items():
        (out / name).write_bytes(content)
    return {"written": True, **data["counts"]}


def load_manifest(out: Path = DEFAULT_OUT) -> dict[str, Any]:
    """The built manifest, after checking every PDF against its SHA-256."""
    data = json.loads((out / "manifest.json").read_text(encoding="utf-8"))
    for doc in data["documents"]:
        if hashlib.sha256((out / doc["file"]).read_bytes()).hexdigest() != doc["sha256"]:
            raise DemoBuildError(f"refused: {doc['file']} differs from the manifest")
    return data


def overlap_report(data: dict[str, Any], data_root: Path) -> dict[str, Any]:
    """Names, dates of birth and PDF hashes against every dataset under ``data_root``.

    Counts only, never values. A dataset that stores no PDF hashes is listed as not checkable for
    hashes; one that cannot be read at all is listed as not checkable (never as passed).
    """
    from evals import independence

    identities = {
        independence.identity_tuple(p["display_name"], p["date_of_birth"]) for p in data["patients"]
    }
    names = {independence.normalize_name(p["display_name"]) for p in data["patients"]}
    hashes = {d["sha256"] for d in data["documents"]}
    per_dataset: dict[str, dict[str, int]] = {}
    not_checkable: list[str] = []
    pdf_not_checkable: list[str] = []
    for directory in sorted(p for p in data_root.iterdir() if p.is_dir()):
        try:
            other = independence.read_dataset(directory)
        except independence.IndependenceError:
            not_checkable.append(directory.name)
            continue
        if not other.pdf_checkable:
            pdf_not_checkable.append(directory.name)
        per_dataset[directory.name] = {
            "identities": len(identities & other.identities),
            "names": len(names & {name for name, _ in other.identities}),
            "pdf_sha256": len(hashes & other.pdf_sha256),
        }
    collisions = sum(sum(v.values()) for v in per_dataset.values())
    return {
        "compared_with": sorted(per_dataset),
        "collisions_per_dataset": per_dataset,
        "not_checkable": not_checkable,
        "pdf_not_checkable": pdf_not_checkable,
        "collisions": collisions,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m evals.synthetic.demo")
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args(argv)
    try:
        result = build(args.out)
    except DemoBuildError as exc:
        print(exc, file=sys.stderr)
        return 1
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
