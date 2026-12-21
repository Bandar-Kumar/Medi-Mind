# MediMind: case study

**An evidence-linked medical record assistant, built as a local AI engineering portfolio project.**

> MediMind is a **local portfolio prototype** that runs on **fictional, synthetic data only**. It
> is not a clinically validated or production medical system, it has no users, and it is not
> deployed anywhere. Every result below was measured on synthetic data written by the same author
> as the rules, so none of it is a blind or clinical validation. **No end-to-end accuracy number
> exists.**

---

## 1. Problem and motivation

People who manage their own or a relative's care collect medical documents from many sources:
lab reports from different laboratories, prescriptions, discharge summaries, allergy records.
Questions like "how has my HbA1c changed?", "what changed in my last prescription?" or "which
document says I'm allergic to penicillin?" mean reading every PDF by hand.

A plain chatbot over these documents is risky. It can invent values, mix up patients, silently
pick one of two conflicting records, or drift into medical advice. MediMind's goal was to make the
records **structured and searchable while keeping every statement traceable to its source**, and
to refuse what the system should not do.

## 2. What it does, and what it does not do

| Does | Does not |
|---|---|
| Parses PDFs, including scans (OCR), and stores page text with provenance | Diagnose conditions |
| Classifies documents and checks the patient identity printed on them | Prescribe or recommend medication changes |
| Extracts lab results, medications, allergies and events, each tied to an exact source span | Fill in missing information |
| Shows timelines, trends, duplicate results, document comparisons and conflicts | Resolve conflicting records: it shows both sides |
| Answers questions about one patient's records with citations, or abstains | Make decisions without a human: extracted facts can be reviewed, and summaries need approval |
| Drafts a visit-preparation summary that a person reviews and approves before export | Send documents or data to external services |

## 3. Architecture and technologies

A **modular monolith** in Python, chosen over services because one developer and one machine need
simple deployment and transactions more than independent scaling.

```mermaid
flowchart LR
    UI["Streamlit UI"] --> S["Service layer"]
    S --> ING["Ingestion: Docling + RapidOCR"]
    S --> EXT["Rule-based extraction<br/>labs, clinical records"]
    S --> RET["Hybrid retrieval<br/>lexical + BGE-small + MiniLM"]
    S --> ANS["Copilot: router, SQL tools,<br/>extractive composer, citation validator"]
    S --> WF["LangGraph visit-preparation<br/>workflow with human review"]
    S --> REC["Records layer (SQLAlchemy)"]
    REC --> DB[("PostgreSQL 18 + pgvector")]
```

- **Stack:**
  - Python 3.12 with uv, and Pydantic for settings and structured data;
  - PostgreSQL 18 with pgvector in Docker, through SQLAlchemy, Alembic and psycopg 3;
  - Docling (layout, tables) with RapidOCR;
  - `BAAI/bge-small-en-v1.5` embeddings and a MiniLM cross-encoder reranker on CPU, at pinned
    revisions;
  - LangGraph for the one workflow that needs pausing and human review;
  - Streamlit for the UI.
- **Size:** about 32,000 lines of application Python in 138 files, 107 test files, 6 database
  migrations and 51 recorded architecture decisions ([DECISIONS.md](DECISIONS.md)).
- **LLM use:** none is required. Answers are extractive by default. An optional **local** model
  may only reword an answer that has already been composed and checked (§6).

## 4. The pipeline

1. **Upload and validation.** PDF type, size and page limits are checked. The original is stored
   read-only and identified by its SHA-256, so re-uploading the same bytes returns the existing
   document instead of a copy.
2. **Parsing and OCR.** Docling extracts layout, tables and text on the CPU. Scanned pages go
   through OCR and are labelled as unverified OCR text. The parse output is versioned and
   persisted page by page.
3. **Classification and identity.** Rules type each document. An identity check compares the name
   and date of birth printed on it with the selected patient. **A mismatch blocks indexing**, so a
   misfiled document can never appear in another patient's answers.
4. **Extraction.** Versioned rules extract lab results (value, unit, reference range, flag, date)
   and clinical facts (medications, allergies, events). Every fact points to its document, page and
   exact character span. Original and normalized values are kept side by side.
5. **Review.** Facts that fail a check, such as an ambiguous date like `07/04/2025` or OCR text,
   are marked **needs review** and stay out of trends until a person verifies, corrects or rejects
   them. Corrections keep the original.
6. **Longitudinal view.** Timelines, trends, date comparisons, duplicate linking and conflict
   presentation are computed in Python and SQL: deterministic, with exact decimal arithmetic.
7. **Retrieval and copilot.** A deterministic router sends each question to an allowlisted SQL
   tool (lab results, trends), to hybrid retrieval over page chunks, or to a fixed refusal. The
   composer builds an extractive answer, and a **citation validator** rejects any statement whose
   numbers, dates or references are not in the cited evidence. With too little evidence, it
   abstains.
8. **Visit preparation.** A LangGraph workflow drafts a summary from the stored facts, marking
   those still awaiting review, pauses with
   `interrupt()` for human review, and exports Markdown only after version-locked approval.

## 5. Patient isolation and safety boundaries

- **Isolation by construction:** only the records layer talks to the database, and every records
  function takes a `patient_id` (ADR-016). A cross-patient sweep of 12 records functions passed
  12 of 12 on PostgreSQL ([SECURITY.md](SECURITY.md), SEC-F3).
- **Safety gate first:** questions asking for advice (treatment, medicines, doses), a diagnosis,
  or other patients' data, and prompt-injection attempts, get a fixed refusal before any
  retrieval runs. General-knowledge questions are marked unsupported.
- **Conflicts are never resolved:** "no known drug allergies" against a recorded penicillin
  allergy is shown as a conflict, with both sources.
- **No patient data in logs or errors:** logs carry identifiers, counts and statuses only, and
  tests check this.
- **Local only:** documents are parsed on the machine, models load from the local cache, and the
  optional LLM endpoint must be a literal loopback IP. External providers are refused in the
  settings, the adapter and the service.

## 6. Engineering challenges and decisions

| Challenge | Decision and trade-off |
|---|---|
| **LLMs can invent facts and citations** | Facts come from rules and SQL; answers are extractive and checked by a deterministic citation validator. A local LLM may only **reword**: protected values are masked as `[[n]]` markers, the output is checked for changed markers, numbers, quotes, negation, certainty and direction words, and any failure falls back to the extractive answer. Trade-off: less fluent answers in exchange for facts that never come from a model (ADR-040, ADR-050). |
| **Ambiguous dates** (`05/03/2024`: May or March?) | Always flagged for review, never inferred from other dates in the document. In development data this flagged 32.7% of lab facts. Accepted as review work instead of a silent month swap ([DECISIONS.md](DECISIONS.md), Q12). |
| **Misfiled documents** | An identity mismatch blocks indexing, with no override: the document must be re-filed. A match is treated as a consistency check, not proof of identity. |
| **Retrieval quality versus cost** | Lexical, dense, hybrid and reranked modes were compared on development data. Lexical was best (MRR 0.888) and reranking gave no meaningful gain at about 57 times the latency, so lexical was frozen before the held-out run. |
| **A missed target** | `copilot_v0` missed citation precision (0.605 against a target of 0.95): patients use words such as "A1c" that the router did not recognise. The fix (ADR-041) added patient vocabulary, abstention on unrecognised test names and a relevance gate, and was measured on **new** held-out patients (`copilot_v1`). |
| **Honest evaluation with one author** | Held-out splits were frozen in advance and run once under a guard, never used for tuning; an independence checker compares new datasets with every earlier one. The limitation that one author wrote data and rules is stated in every report. |
| **Workflow orchestration** | LangGraph is used only where pausing for a human and resuming are needed (visit preparation, ADR-046). The rest is plain Python, which is easier to test. |
| **Reproducibility** | Each evaluation report records a code digest over the source, configuration and result-affecting settings, plus dataset hashes and package versions. |

## 7. Measured results

All synthetic, all same-author, held-out run once. Sources: [EVALUATION_REPORT.md](EVALUATION_REPORT.md)
and the linked reports.

| Area | Held-out result | Source |
|---|---|---|
| Evidence retrieval (`lab_v0`, 92 questions) | MRR 0.891, Recall@5 0.971, cross-patient leak rate 0 | [evals/reports/lab_v0](../evals/reports/lab_v0) |
| Lab extraction (`extract_v0`, 35 documents) | Entity precision 1.0; native entity recall 1.0; silent error rate 0 | [evals/reports/extract_v0](../evals/reports/extract_v0) |
| Patient identity (`identity_v0`, `identity_v1`) | 0 false matches on swapped profiles | [evals/reports/identity_v1](../evals/reports/identity_v1) |
| Copilot (`copilot_v1`, 167 questions) | Citation precision and recall 1.0; 0 unsupported claims; refusals 1.0 | [evals/reports/copilot_v1](../evals/reports/copilot_v1) |
| Clinical records (`clinical_v1`) | Classification 1.0; entity precision and recall 1.0; Q&A correctness 0.985 | [PHASE_6_EVALUATION.md](PHASE_6_EVALUATION.md) |
| Longitudinal (`longitudinal_v0`) | All 19 metrics on target; 0 isolation leaks | [evals/reports/longitudinal_v0](../evals/reports/longitudinal_v0) |

**Software verification:**
- **Default suite (unit level), 2026-12-21:** 2,788 passed, 0 failed.
- **PostgreSQL integration suite on the frozen code, 2026-12-21:** 307 passed, 0 failed,
  1 skipped (Phase 9 E2).
- **Docling and model tests, 2026-12-21:** 64 passed and 1 failed. The failure was a test false
  positive, since fixed.

**Not measured:** end-to-end accuracy (the `system_v1` evaluation was built but never run),
performance under load, any local LLM, and any real-world or clinical use.

## 8. Try it

A demo database with two fictional patients and 13 synthetic PDFs shows:
- lab trends across years;
- an ambiguous date awaiting review;
- a scanned report;
- a prescription change;
- an allergy conflict;
- a duplicate report;
- a document filed under the wrong patient.

One guarded command seeds it through the normal pipeline, and refuses any database other than
`medimind_demo`. Steps: [DEMO.md](DEMO.md); setup: [OPERATIONS.md](OPERATIONS.md).

## 9. Limitations and deferred work

- **Data:** synthetic layouts only, written by the author of the rules. Real documents would
  surface layouts and wording that the rules do not cover.
- **Deferred or not planned in Phase 9:**
  - the end-to-end evaluation (`system_v1`);
  - a performance profile;
  - a final scorecard;
  - any local LLM evaluation (C2–C5, E3–E6).
- **Prototype limits:**
  - single user, local only, no authentication;
  - synchronous processing (about 10–20 s per page on CPU);
  - CI runs unit-level tests only.
- **Visit preparation:** its evaluation (`agentic_workflows_v1`) measured earlier code.
- **Not yet verified:** the owner's browser walkthrough of the demo.

## 10. What I would do next

- Run the frozen `system_v1` end-to-end evaluation and publish its numbers, whatever they are.
- Collect consented, de-identified real layouts to measure how far the rules generalize.
- Evaluate a small local model for wording only, with the existing fallback checks.
- Add authentication and multi-user support before any shared deployment.

*Licence: MIT for MediMind's own code ([LICENSE](../LICENSE)); third-party components keep their
own licences.*
