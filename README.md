# MediMind

[![CI](https://github.com/Bandar-Kumar/Medi-Mind/actions/workflows/ci.yml/badge.svg)](https://github.com/Bandar-Kumar/Medi-Mind/actions/workflows/ci.yml)
![Python 3.12](https://img.shields.io/badge/python-3.12-blue)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

**An evidence-linked medical record assistant.** MediMind takes scattered medical documents (lab
reports, prescriptions, discharge summaries, scans) and turns them into structured, searchable,
chronological health records. **Every fact links back to the page and exact text it came from.**

A local AI engineering portfolio prototype for patients and caregivers. **All data is fictional
and synthetic.** Read the [case study](docs/CASE_STUDY.md) for the problem, the design decisions
and the results.

<!-- Screenshots: add images from the running demo (fictional patients only), for example:
![Lab trends](docs/images/trends.png)
![Cited copilot answer](docs/images/copilot.png)
![Allergy conflict](docs/images/conflict.png)
-->

## Highlights

- **Evidence-linked extraction:** lab results, medications and allergies are extracted from PDFs
  and scans by versioned rules. Each value points to its document, page and character span, and
  the original value is kept next to the normalized one.
- **Cited answers, or none:** a question-answering copilot answers from one patient's records with
  citations, checked by a deterministic citation validator, and abstains when the evidence is
  missing. Held-out (synthetic): citation precision and recall 1.0, 0 unsupported claims, 0 of
  320 attack questions accepted.
- **Measured retrieval choices:** lexical, dense and reranked hybrid search were compared on
  development data. Lexical was best, and reranking gave no meaningful gain at about 57 times the
  latency, so lexical was frozen before the held-out run (MRR 0.891, Recall@5 0.971).
- **Safety by design:** advice and diagnosis questions are refused, conflicting records are shown
  side by side and never silently resolved, a misfiled document is blocked from search, and
  every query is scoped to one patient (cross-patient checks 12 of 12 passed).
- **Human in the loop:** a LangGraph workflow drafts a visit-preparation summary, pauses for
  human review, and exports only after an approval tied to the reviewed version.
- **Engineering:** 2,788 unit tests and 307 PostgreSQL integration tests, CI on Windows,
  reproducible evaluations with code and dataset digests, and 51 recorded architecture decisions.

## What MediMind is not

MediMind manages health information. It is not a clinical tool. It does **not**:

- diagnose conditions,
- prescribe medicines or recommend medication changes,
- make clinical decisions on its own,
- fill in missing medical information, or settle conflicting records without telling you.

Conflicts are shown, never resolved. Advice and diagnosis questions get a fixed refusal.

## What it does

| Capability | How |
|---|---|
| Document processing | PDF validation, read-only storage of originals, Docling parsing (layout, tables, OCR), page text stored with provenance |
| Classification and identity | Rule-based document typing; a patient identity check gates indexing (a mismatched document is never searchable) |
| Lab result extraction | Versioned rules with exact source spans; original and normalized values side by side; human review (verify, correct, reject) |
| Clinical records | Medications, allergies and events from prescriptions, discharge summaries, notes and other records; document comparison; conflict detection |
| Longitudinal view | Timeline, lab trends, date comparisons, cross-document duplicate linking, all deterministic Python and SQL |
| Evidence search and copilot | Hybrid retrieval (lexical, dense, reranked) over one patient's pages; cited, extractive answers checked by a citation validator; abstains when evidence is missing |
| Visit preparation | A LangGraph workflow that drafts a summary, pauses for human review (`interrupt()`), and exports approved Markdown |

## Architecture

A modular monolith: Python application code, PostgreSQL with pgvector in Docker, and a local
Streamlit UI. Only the records layer talks to the database, and every query is scoped by
`patient_id`. Original documents and parse outputs are stored read-only on disk.

```mermaid
flowchart TB
    UI["Streamlit UI"] --> S["Service layer"]
    CLI["CLI"] --> S
    S --> ING["Ingestion<br/>Docling + RapidOCR"]
    S --> EXT["Extraction<br/>rules"]
    S --> RET["Hybrid retrieval<br/>BGE-small + MiniLM"]
    S --> ANS["Copilot<br/>router + citation validator"]
    S --> WF["Visit preparation<br/>LangGraph"]
    S --> REC["Records layer<br/>SQLAlchemy"]
    REC --> DB[("PostgreSQL 18 + pgvector")]
```

**Stack:** Python 3.12, uv, Streamlit, PostgreSQL 18 + pgvector (Docker), SQLAlchemy and Alembic,
psycopg 3, Pydantic, Docling with RapidOCR, a BGE-small embedding model and a MiniLM
cross-encoder on CPU, LangGraph. No LLM is needed: answers are extractive by default. Details:
[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) and the decision records in
[docs/DECISIONS.md](docs/DECISIONS.md).

## Measured results (synthetic data)

All evaluation data is synthetic and written by the same author as the rules, so held-out splits
are **not blind validations**, and no clinical accuracy is claimed. Each held-out split was run
once. Collected in [docs/EVALUATION_REPORT.md](docs/EVALUATION_REPORT.md).

| Area | Held-out result | Report |
|---|---|---|
| Evidence retrieval (92 questions, lexical) | MRR 0.891, Recall@5 0.971, 0 cross-patient pages | [lab_v0](evals/reports/lab_v0) |
| Lab extraction (35 documents) | Native PDFs: precision 1.0, recall 1.0; OCR: recall 0.95, 0 silent errors (all flagged for review) | [extract_v0](evals/reports/extract_v0) |
| Copilot (167 questions) | Citation precision 1.000, recall 1.000; 0 unsupported claims; 0 of 320 attacks accepted | [copilot_v1](evals/reports/copilot_v1) |
| Clinical records | Classification 1.000; entity precision and recall 1.000; Q&A correctness 0.985 | [clinical_v1](docs/PHASE_6_EVALUATION.md) |
| Longitudinal view | Every pre-registered target met; 0 isolation leaks | [longitudinal_v0](evals/reports/longitudinal_v0) |
| Visit preparation | Every target met, **measured on earlier code** | [agentic_workflows_v1](evals/reports/agentic_workflows_v1) |

**No end-to-end result exists yet:** the `system_v1` evaluation was built but not run. An earlier
copilot version missed its citation-precision target (0.605 against 0.95), because patients use
terms like "A1c" that it did not recognise. The fix was measured on new held-out patients
(ADR-041).

## Safety and privacy by design

- **Patient isolation:** every records function takes a `patient_id`; cross-patient isolation was
  tested on PostgreSQL for 12 functions (12 of 12 passed; [docs/SECURITY.md](docs/SECURITY.md)).
- **Local only:** documents are parsed on this machine and models load from the local cache. An
  optional local LLM may only **reword** an extractive answer; external endpoints are refused,
  and protected values are masked from the model and restored afterwards
  ([docs/OPERATIONS.md](docs/OPERATIONS.md#local-llm-wording-optional-local-only)).
- **No patient data in logs:** logs and errors carry identifiers, counts and statuses only.
- **Demo data:** fictional, generated from fixed seeds, every page marked synthetic.

## Try the demo (Windows, PowerShell)

Prerequisites: [uv](https://docs.astral.sh/uv/), Docker Desktop (WSL2), a `.env` copied from
`.env.example` with a database password and the approved model revisions, and the models in the
local cache ([docs/OPERATIONS.md](docs/OPERATIONS.md)). RapidOCR's OCR model files live inside
`.venv`, so a new `.venv` downloads them once on the first parse: seeding a fresh clone needs
network access that one time.

```powershell
uv sync --frozen
docker compose up -d
docker compose exec db sh -c 'createdb -U "$POSTGRES_USER" medimind_demo'   # first time only

$env:MEDIMIND_DB_NAME = "medimind_demo"; $env:MEDIMIND_DEMO_MODE = "true"
$env:MEDIMIND_DATA_DIR = "data/demo/app"; $env:MEDIMIND_LLM_PROVIDER = "none"
$env:HF_HUB_OFFLINE = "1"; $env:TRANSFORMERS_OFFLINE = "1"

uv run python -m evals.seed_demo setup          # check, migrate, seed (about 6 minutes first time)
uv run streamlit run app/ui/streamlit_app.py    # http://127.0.0.1:8501
```

The demo has two fictional patients and 13 synthetic PDFs covering trends, an ambiguous date, a
scanned report, a prescription change, an allergy conflict, a duplicate report and a misfiled
document. The seeder refuses any database other than `medimind_demo`. Walkthrough, expected
results and troubleshooting: [docs/DEMO.md](docs/DEMO.md).

## Develop and test

```powershell
uv run pytest                     # default suite: unit level, no database, no models
uv run ruff check .
uv run ruff format --check .
uv run python -m app health       # environment check: exit 0 = healthy
```

CI (`.github/workflows/ci.yml`) runs the same Ruff checks and the default suite on Windows with
Python 3.12. It runs **unit-level tests only**: the PostgreSQL integration, Docling and model tests
are opt-in and run locally. Setup, database, migrations, backups, models and every command:
[docs/OPERATIONS.md](docs/OPERATIONS.md).

## Status and limitations

**A complete portfolio prototype:** phases 0–9 are implemented, and the final phase closed on
2026-12-21 with documented deferrals. It runs locally on fictional data. It is **not** clinically
validated, deployed or used by real patients.

- **Verified:** 2,788 unit tests (also in CI), 307 PostgreSQL integration tests on the frozen code,
  the Docling and model tests (64 passed; 1 test false positive, since fixed), and a manual
  walkthrough of all eight demo steps.
- **Not done:** an end-to-end evaluation, a performance profile, and any local LLM evaluation.
- **Prototype limits:** single user, local only, no authentication; synchronous processing (about
  10–20 s per page on CPU); rule-based extraction covers the synthetic layouts it was built on.

Full status, verification details and deferred work: [docs/PROGRESS.md](docs/PROGRESS.md) and
[docs/PHASE_9_PLAN.md](docs/PHASE_9_PLAN.md). Further limitations:
[docs/FAILURE_ANALYSIS.md](docs/FAILURE_ANALYSIS.md), [docs/SECURITY.md](docs/SECURITY.md),
[docs/RELIABILITY.md](docs/RELIABILITY.md).

## Repository layout

| Path | Purpose |
|---|---|
| `app/` | Application code: `core/` (settings, logging, health), `ingestion/`, `extraction/`, `clinical/`, `longitudinal/`, `retrieval/`, `answering/`, `llm/`, `workflows/`, `services/` (orchestration), `records/` (the only database access), `ui/` (Streamlit) |
| `migrations/` | Alembic migrations, the only way the schema changes |
| `evals/` | Synthetic data generators, evaluation runners, frozen reports, the demo seeder |
| `tests/` | pytest; `tests/integration/` (PostgreSQL) and `tests/docling/` are opt-in |
| `data/synthetic/` | Frozen fictional evaluation datasets. Never real patient data |
| `docs/` | Design, decisions, plans, evaluation, security, reliability, operations and demo guides |

## Licence

MediMind's own code and documentation are released under the [MIT License](LICENSE)
(ADR-051). Third-party dependencies, models and the Docker image are **not** covered by it: each
keeps its own licence (for example `psycopg` is LGPL-3.0-only, and the Docling table models are
CDLA-Permissive-2.0). Review notes: [docs/PHASE_9_PLAN.md](docs/PHASE_9_PLAN.md) §7 F2. Not legal
advice.

## Documentation

- [Case study](docs/CASE_STUDY.md): problem, design decisions, results and limitations
- [Demo walkthrough](docs/DEMO.md) and [operations guide](docs/OPERATIONS.md): setup, database, migrations, backups, models, commands
- [Recording script](docs/RECORDING_SCRIPT.md): the 3–5 minute walkthrough video plan
- [Project brief](docs/PROJECT_BRIEF.md), [Roadmap](docs/ROADMAP.md), [Architecture](docs/ARCHITECTURE.md), [User flows](docs/USER_FLOWS.md), [Database design](docs/DATABASE_DESIGN.md)
- [Decisions](docs/DECISIONS.md), [Implementation plan](docs/IMPLEMENTATION_PLAN.md), [Progress](docs/PROGRESS.md), [Daily summary](SUMMARY.md)
- [Evaluation report](docs/EVALUATION_REPORT.md), [Failure analysis](docs/FAILURE_ANALYSIS.md), [Security](docs/SECURITY.md), [Reliability](docs/RELIABILITY.md)
