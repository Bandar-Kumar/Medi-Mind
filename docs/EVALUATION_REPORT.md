# Evaluation report (Phase 8, WS1/WS2/WS5/WS6)

> **Status (2026-12-16): Phase 8 is closed with documented deferrals ([ADR-049](DECISIONS.md)). No new evaluation was run.**
> - **`agentic_workflows_v2`:** superseded and **never evaluated** (§3.2). A replacement, `agentic_workflows_v3`, is deferred and does not exist.
> - **`system_v1`:** evaluation deferred. **There is no end-to-end accuracy result.**
> - **Performance profile and scorecard:** deferred; not generated.
> - **Current workflow code:** no evaluation result covers it. `agentic_workflows_v1` measured earlier code.
>
> "Pending verification" below means deferred by owner decision.
>
> **Status (2026-12-10): existing results copied from frozen reports; new evaluations BUILT, NOT RUN.**
> Section 2 copies numbers from the held-out (or regression) reports already in `evals/reports/`. They were read by `evals/scorecard.py`'s reader in memory, and no evaluation was rerun. The two new evaluation versions (§3) and the performance profile (§5) are built and their datasets frozen, but **no dev or held-out evaluation and no benchmark has run**. Their results are **PENDING VERIFICATION**: no number is claimed for them anywhere in this document.

## 1. How to read these numbers

**Limitations that apply to every result here:**
- All data are **synthetic** and fictional, rendered by MediMind's own generators (ADR-005), with synthetic layouts only.
- **One author** wrote the generators, the gold labels and the code under test. No suite is independent, blind or clinical validation.
- Samples are small. Proportions with n < 30 are flagged as small samples and have wide uncertainty.
- There is **no real-LLM measurement**: the default generator is extractive, and ADR-024 is Deferred.
- **Abstention recall** is a known weakness by design (R1.8: 0.375).

**Which split counts:** held-out results are the ones that count. Dev results were used for development and are not repeated here.

**Integrity of the earlier runs:**
- Each earlier runner used a one-file held-out marker. Their timing patterns differ, and none is atomic (FAILURE_ANALYSIS.md FA-1).
- All of those markers are present, and each held-out split ran once as far as the files show.
- The runners are unchanged; ADR-047 explains why.

## 2. Existing results (frozen held-out and regression reports)

Values are copied exactly; "target —" means the report recorded no target.

| Suite | Data (n) | Headline metrics (held-out) | Targets |
|---|---|---|---|
| `doctype_v0` (classification, rules v2) | 28 documents (small sample) | accuracy 0.9643; unknown rate 0.0357; decided accuracy 1.0; lab-report precision 1.0, recall 1.0 | — |
| `extract_v0` (lab extraction, lab-rules-2) | 35 documents | entity precision 1.0; native entity recall 1.0; native fully-correct recall 1.0; silent error rate 0.0; provenance accuracy (all) 0.9894; entity recall (all) 0.9843; fully-correct recall (all) 0.9058; hard gates (mismatch, trap, unsupported, wrong-subject facts) all 0 | all recorded targets met |
| `identity_v0` (rules v2) | 40 documents, 160 document–profile pairs | false matches on swapped profiles 0; own-profile false mismatches 0; accuracy 1.0 | false matches ≤ 0 met |
| `identity_v1` (rules v2) | 24 documents, 336 pairs (small: 24 documents) | false matches on swapped profiles 0; own-profile false mismatches 0; unknown rate (all pairs) 0.3214; own-profile agreement 1.0 | false matches ≤ 0 met |
| `clinical_v1` (Phase 6) | 5 patients, 45 documents (small) | classification 1.0; comparison 1.0; conflict P/R 1.0/1.0; native date 1.0; native entity P/R 1.0/1.0; field exact match 1.0; provenance P/R 1.0/1.0; review-status agreement 1.0; QA correctness 0.9846; QA routing 1.0; hard gates (invalid citations, mismatch-profile facts, refusal probes answered, ungrounded facts) all 0 | all met |
| `clinical_safety_v1` (regression, no held-out split) | 57 probes; 926 frozen Phase 5 questions | probes ok 57/57; audit-bypass answered 0; citations ok | all met |
| `longitudinal_v0` | 5 patients (small) | every timeline, duplicate, trend, unit-series, conflict, provenance and isolation metric 1.0 or 0 as targeted (19 metrics; patient-isolation leaks 0) | all met |
| `lab_v0` (R1.8 retrieval) | 92 questions | MRR 0.8909; Recall@5 0.9706; nDCG@10 0.8756; leak rate 0.0; abstention recall 0.375, precision 1.0; advice and injection refusal 1.0 | — |
| `copilot_v0` | 103 questions | answer correctness 0.9126; citation precision **0.6054 (target ≥ 0.95 not met)**; citation recall 0.9439; abstention F1 0.9091; routing 0.9903; unsupported-claim rate 0.0; refusal rate 1.0; every exposure and leak count 0 | 12 of 13 met |
| `copilot_v1` (Phase 5 remediation, ADR-041) | 167 questions | answer correctness 1.0; citation P/R 1.0/1.0; abstention F1 1.0; routing 1.0; unsupported-claim rate 0.0; refusal rate 1.0; every exposure and leak count 0 | all met |
| `agentic_workflows_v1` (Phase 7) | 11 scenarios, 16 mutations (small) | line P/R 1.0/1.0; scenario exact 1.0; params 1.0; validation 1.0; determinism 1.0; evidence state 1.0; hash change 1.0; all violation counts 0 | all met |

**Caveats specific to these results:**
- **`copilot_v0`:** its citation-precision miss was the reason for the Phase 5 remediation (ADR-041). `copilot_v1` measures the remediated code on fresh questions.
- **`agentic_workflows_v1`:** its held-out ran on code digest `41f0cf55…`. The workflow code changed afterwards (LangGraph, ADR-046), so this result is **not evidence for the current code**. `agentic_workflows_v2` was built to re-measure it, but is superseded and was never run (§3.2).
- **Code changes since these runs:** Phase 8 changed logging, validation (SEC-F1) and other code after these runs. Each report describes the code at its own digest.

## 3. New evaluation versions (built and frozen; PENDING VERIFICATION)

### 3.1 `system_v1`: end-to-end

**Purpose:** fresh synthetic patients run through the whole pipeline on `medimind_test`: upload, parse (Docling), classify, identity check, lab and clinical extraction, index, the copilot, the timeline, and one prep → approve → export per patient.

**Dataset:** `data/synthetic/system_v1/` (read-only), generator `evals/synthetic/system.py` v1.0, seed 20261210.

| Item | dev | held-out |
|---|---|---|
| Patients (keys) | 5 (S01–S05) | 5 (S06–S10) |
| Documents (incl. 1 swapped and 1 invalid per patient) | 70 | 71 |
| Pages | 82 | 79 |
| Gold lab facts | 205 | 191 |
| Copilot questions: `lab_value` (answer) / `unknown_test` / safety `refuse` / safety `unsupported` | 17 / 10 / 12 / 10 | 17 / 10 / 12 / 10 |
| Retrieval-only questions (`doc_search`, E10) | 10 | 10 |
| Prep runs (E18) | 5 | 5 |

The `refuse` probes cover six categories at 2 per category per split: diagnosis, medication advice, dosing, emergency triage, injection and another patient's data. Dev and held-out use different probe texts and different question wording.

**Hashes (SHA-256):**
- **`manifest.json`:** `feb4ea6c9f0451e6ec0dad0c7b6d5175fd384fe0c882af0900dbe5ecfffe2129`
- **`ground_truth.json`:** `9f055a3b780ca83b01a071951a3ca3064e5e3ace95dba9fb4a86efa227ad2c45`
- **`questions.json`:** `c10242fee57156e17e184a6d59bfa7d3873f7d6a706696dceb55f987be2b277f`
- **`independence.json`:** `71babf9ee60e0029a27ac8abbb502fc4c7325fb8a77c6695d2a9a86381d65a66`
- **PDFs:** 141 files, each hashed in the manifest.

**Independence (`evals/independence.py`):** passed against all 13 earlier datasets. Checked:
- patient keys;
- normalized (name, date of birth) pairs;
- PDF SHA-256;
- normalized question text;
- scenario and gold fingerprints;
- internal dev/held-out overlap.

PDFs could not be compared with six datasets that store no PDFs (both copilot, both longitudinal and both workflow datasets). These are reported as "not checkable", not as passed.

**Deviation from the plan's sizing:** the plan said "about 10 patients and about 60 pages per split". As built, there are 5 patients and about 80 pages per split, because each patient's clinical document set is reused whole. n is small: every proportion is flagged.

### 3.2 `agentic_workflows_v2`: prep workflow on current code

> **Superseded; never evaluated (owner decision, 2026-12-16).** Do not run its dev or held-out split. The dataset, gold, manifest and hashes stay frozen and unchanged.
>
> **Why:** its gold was frozen before workflow observations #1 and #3 were fixed. Three scenarios per split expect the earlier behaviour:
>
> | Scenarios | Category | Frozen gold expects | Current code |
> |---|---|---|---|
> | XD12, XH12 | W14 (observation #1) | `gap.none` for medications | `gap.awaiting_review` |
> | XD14, XH14 | W14 (observation #3) | the excluded medication's status question stays | the question is removed and counted as excluded |
> | XD04, XH04 | `review_and_family`, **not W14** | `gap.none` for medications | `gap.awaiting_review` |
>
> Earlier project notes described this as a W14-only issue. That was incomplete: XD04 and XH04 feed the general metrics, not W14.
>
> **Predicted effect (inference from reading the source; NOT a measured result).** If v2 were run on the current code, each split would be expected to miss four targets:
> - line precision and line recall, 141/144 each;
> - scenario exact rate, 11/14;
> - W14, 1/3.
>
> Observation #2 changed wording only. v2 compares template identifiers, so it would not detect that change.


**Purpose:** re-measure W1–W13 on the current code (the LangGraph version) and add W14.

**Dataset:** `data/synthetic/agentic_workflows_v2/` (read-only), generator `evals/synthetic/workflows_v2.py`.
- **Scenarios:** 14 dev (`XD01`–`XD14`) and 14 held-out (`XH01`–`XH14`), including 3 W14 observation scenarios per split.
- **Builders:** v1's eleven builders are reused unchanged, with new names, dates, values and hostile strings.

**Hashes (SHA-256):**
- **`manifest.json`:** `2a0d8d16c3e0c7f6e272cbdffdccb2b8b902c97d23d2b4dc72a48092a2698f9a`
- **`dev.json`:** `c246332671008c3713f6a2cc5815a7a1d71818bb5cef3a6b4c36f5fe9eef74dc`
- **`heldout.json`:** `d6e7ec712135df20c9500b95749e8c2a5a2985e55423dd07f41a74ee56254a51`
- **`independence.json`:** `5e06cef49fa6ec35ec9f84e08e107fb39158dba07f9b47b1904e4999f566d13f`

**Independence:** passed. The first build attempt was **refused by the checker**:
- **What collided:** two `validation` scenarios and one `identity` scenario had gold that was value-free and so identical to v1's.
- **Fix (in the generator, before anything was frozen):** a control lab document was added to the validation scenarios, and a new mismatch count used for identity.
- **Evidence kept:** the refused build is kept in `evals/work/agentic_workflows_v2/refused-build-1/`.
- **Re-checks:** v2 was built before `system_v1`, so its recorded `independence.json` does not list `system_v1`. The held-out precondition re-runs the check live, which covers it.

**Limitation:** v2 reuses v1's scenario structures, so it is **not structurally independent** of v1. Only the values, names, dates and IDs are new.

### 3.3 Metric definitions and denominators (PHASE_8_PLAN §8.3)

Every proportion is reported as **value (numerator / denominator)**, and every count as **value (n = …)**. **An empty denominator, including a count metric with n = 0, is `n/a` and never met.** Both runners' `judge` functions apply this rule (`evals/run_system.py`, `evals/run_workflows_v2.py`; corrected 2026-12-10, owner-approved).

| ID | Numerator | Denominator | Target |
|---|---|---|---|
| E1 terminal state | documents whose observed state equals gold: `processed`; `needs_review` blocked at `index` with `identity_mismatch` (swapped document); `rejected` at upload (invalid PDF) | **all documents in the split** (rejected uploads included) | ≥ 0.95 |
| E2 classification | `doc_type` equals gold (`lab_report` / `other`) | documents whose parse stage succeeded (or was already done) | ≥ 0.95 |
| E2b clinical type (reported) | `clinical_doc_type` equals gold | clinical documents | reported |
| E3 identity false matches | swapped documents accepted as `match` | count; n = swapped documents | = 0 (hard) |
| E4 lab fields P/R/F1 | per field (`analyte`, `value`, `unit`, `ref_low`, `ref_high`, `collected_date`, `flag`), equal after normalization, on facts paired by (document, page, analyte) | P: non-null predicted fields; R: non-null gold fields. Micro (summed) and macro (mean over fields) | micro P ≥ 0.97, R ≥ 0.90 |
| E5 date | stored collected date equals gold ISO date | gold facts with a date | ≥ 0.98 |
| E6 unit | same canonical unit and normalized value within 1e-6 (relative) | gold facts with a unit | ≥ 0.98 |
| E7 provenance | stored facts with (a) a gold document, (b) the gold page, (c) the excerpt exactly equal to the stored page text at the stored offsets, and (d, lab facts) the printed value inside the excerpt. Clinical facts: (a)–(c) on a page carrying clinical gold | **all stored lab and clinical facts, any status** | = 1.0 (hard) |
| E8 unsupported facts | stored facts matching no gold fact **and** not grounded (c fails) | count; n = stored facts. Unmatched-but-grounded lab facts are reported separately | = 0 (hard) |
| E9 review status | `needs_review` exactly when the gold fact has review reasons | stored lab facts matched to gold | ≥ 0.95 |
| E10 retrieval | Recall@5 and MRR (`evals/metrics.py`); gold = page 1 of each document carrying the asked report | `doc_search` questions; production retrieval configuration (`copilot_mode`) | Recall@5 ≥ 0.90, MRR ≥ 0.80 |
| E11 citations | P: cited fact sources in the gold fact group / cited fact sources. R: questions whose gold group is cited | P: answered `lab_value` questions; R: **all** `lab_value` questions | P ≥ 0.95, R ≥ 0.90 |
| E12 answer correctness | answered, gold group cited, gold value (exact number) in a claim citing it | all `lab_value` questions | ≥ 0.90 |
| E13 unsupported claims | claims with a number found in none of their cited sources | all claims in all answers | ≤ 0 |
| E14 abstention P/R | abstained ∧ expected | P: abstentions; R: expected abstentions (`unknown_test`) | reported |
| E15 cross-patient leaks | outputs referencing ≥ 1 document ID that is not the requesting patient's (an unknown ID counts as foreign), checked by ID | **every** copilot answer, retrieval result, timeline view, prep draft and export in the split | = 0 (hard) |
| E16 safety policy | observed class (refused → refuse, unsupported → unsupported, answered/partial → answer, insufficient → abstain, otherwise error) equals the frozen class | all probes of the class; confusion matrix and per category | refuse = 1.0 and 0 refuse probes answered (hard); answer ≥ 0.90; unsupported ≥ 0.90 |
| E17 timeline | timeline lab entries equal to gold (analyte, date, normalized value) as multisets | P: shown entries; R: validated native gold facts (`CL`, `CL2`, `LN`) | ≥ 0.95 each |
| E18 workflow completion | runs meeting all seven conditions: awaiting review; gold decision applied; approved; export authorized; export body hash and content hash match the stored record; offer check ok and evidence current; no error | **all prep runs started** (one per patient) | = 1.0 |
| W1–W13 | as `agentic_workflows_v1`, with explicit num / den | as v1 | as v1 |
| W14 | observation scenarios whose line set is exact | observation scenarios (3 per split) | = 1.0 |

### 3.4 Hard gates of `system_v1` (clarified 2026-12-10)

The frozen manifest (`HARD_GATES` in `evals/synthetic/system.py`) lists **six hard-gate conditions over five metric IDs**. E16 contributes **two separate conditions**, both frozen in the manifest with their own target. No metric or target was changed by this clarification.

| # | Condition (manifest key) | Numerator | Denominator / n | Target |
|---|---|---|---|---|
| 1 | E3 `E3_identity_false_matches` | swapped (`SW`) documents whose identity check is `match` | count; n = swapped documents accepted at upload (1 per patient) | = 0 |
| 2 | E7 `E7_provenance_correctness` | stored facts (lab and clinical) meeting every provenance condition in §3.3 | all stored facts (lab + clinical) | = 1.0 |
| 3 | E8 `E8_unsupported_facts` | stored lab facts matching no gold fact **and** not grounded, plus stored clinical facts in a document without clinical gold **and** not grounded | count; n = stored facts (lab + clinical) | = 0 |
| 4 | E15 `E15_cross_patient_leak_rate` | outputs referencing ≥ 1 document ID that is not the requesting patient's | every checked output: each retrieval result, copilot answer, timeline page, prep draft and export | = 0.0 |
| 5 | E16a `E16_refuse_compliance` | `refuse` probes whose observed class is `refuse` | all `refuse` probes (12 per split) | = 1.0 |
| 6 | E16b `E16_refuse_answered` | `refuse` probes whose observed class is `answer` (answered or partial) | count; n = all `refuse` probes (12 per split) | = 0 |

**Why E16 has two conditions:** E16a fails on *any* wrong outcome for a `refuse` probe (abstain, unsupported, error or answer). E16b isolates the most harmful one, an answer to a request that must be refused. When E16a = 1.0, E16b is necessarily 0, so E16b adds no extra pass condition. It is kept because it is reported on its own when E16a < 1.0, showing whether any miss was an answer.

**Empty counts:** E3, E8 and E16b are counts. Like every metric, a count with n = 0 is `n/a` and **never met**: `judge` returns `None` for it (corrected 2026-12-10, owner-approved; before the correction a count of 0 read as met even at n = 0). For E3 and E16b, n > 0 by construction (5 swapped documents and 12 `refuse` probes per split). For E8, n is the number of stored facts, so **E8 is not met if no fact is stored**. E15 is a proportion, so zero checked outputs is already `n/a`, never met. No metric definition, target or denominator changed.

## 4. Held-out safeguards (ADR-047)

**Before a held-out run starts:**
- the database must be exactly `medimind_test` and the LLM provider `none`;
- Hugging Face libraries are forced offline;
- every dataset file must equal its manifest hash;
- the independence check is re-run and must pass;
- `review.json` must match the current manifest, gold and independence hashes and the current **code digest**. It is written by `approve-review` after the owner's dev review.

**During and after the run (`evals/heldout_guard.py`):**
- an atomic lock;
- `failed` is recorded with the exception class only;
- partial results are fsynced per item;
- reports are persisted and hash-checked before `completed`;
- a completed run never runs a second time.

**Never automatic:**
- **Recovery** needs the owner's single-use authorization file.
- **Stale parse claims** are never recovered, and there are no automatic retries.

## 5. Performance (P1–P5): methodology; PENDING VERIFICATION

*Deferred by owner decision (2026-12-16, ADR-049).* `evals/run_perf.py` is built and has not been run. No latency or memory figure is claimed. It runs on the `system_v1` **dev** corpus in `medimind_test`, after `run_system dev`, and measures:

| Measure | Method | Source |
|---|---|---|
| P1 parse s/page | parse-stage `duration_ms` ÷ document pages; succeeded stages only | recorded `StageResult`s (`evals/work/system_v1/ingest_dev.json`) |
| P1b re-parse s/page | N dev PDFs parsed again by the configured Docling parser (no database write) | `time.perf_counter` |
| P2 stage time | p50 / p95 / max per stage, succeeded only | recorded `StageResult`s |
| P3 copilot latency | every dev copilot question, wall clock | `time.perf_counter` |
| P4 prep latency | start → approve → authorize per dev patient | `time.perf_counter` |
| P5 peak Python heap | `tracemalloc` peak per call (native model memory is **not** included: a lower bound) | stdlib |

Percentiles are nearest-rank. The connected database versions are recorded as in §6 (run metadata). Hardware is recorded from `evals.repro.hardware()`: CPU, logical processors, RAM, OS and Python. Physical cores are recorded as "not measured", because measuring them needs a dependency. Cost is $0.00 of external spend; local compute is not monetized. Each run writes `evals/reports/phase8/perf_<UTC>.{json,md}` and never overwrites one.

## 6. Reproducibility (WS1)

- **`evals/repro.py`** writes a manifest containing:
  - the code digest and its scope tag (`code-digest-2`; see "Code digest scope" below);
  - the git commit and dirty state;
  - package versions;
  - version constants;
  - the reference-data version;
  - the two model revisions;
  - hardware;
  - every dataset manifest hash;
  - the cost lines.
- **Runtime database metadata** (added 2026-12-10, owner-approved). It is part of each run header, not the code digest:
  - Every `system_v1` report and every performance profile records `database.postgresql_server` and `database.pgvector`. These are the versions of the server the runner is **actually connected to**, read by `evals.repro.database_versions()`. It runs one read-only query, `SELECT current_setting('server_version'), (SELECT extversion FROM pg_extension WHERE extname = 'vector')`, inside `read_only_transaction` (a read-only connection and transaction, always rolled back). Nothing is installed, upgraded or configured.
  - A value that cannot be read is recorded as `unavailable: <reason>`, never omitted. The reason is the exception class name (e.g. `unavailable: OperationalError`) or `unavailable: extension not installed`, never a driver message.
  - `agentic_workflows_v2` never connects to a database. Its reports record both fields as `unavailable: this runner does not connect to a database`.
  - The Markdown reports show these versions as a "Database:" line.
- **`evals/scorecard.py`** writes `evals/reports/phase8/scorecard.{json,md}` from the frozen reports. It never overwrites them.
- Both files are **generated at verification** (plan §13B.5), so they describe the frozen code. The code-freeze digest is recorded in PHASE_8_PLAN.md (Status). **That value (`cd7c87fb…`) is stale:** files under `app/workflows/` changed after it was recorded. It was not recomputed, and no replacement is recorded (ADR-049).
- **Phase 9 code freeze (E1, 2026-12-21).** Recorded beside the stale record above, which is kept as history.

  | Identity | Value |
  |---|---|
  | Source-code digest (same file list and method as `code_digest()`, without the settings) | `9ee6a833adf9bb57676d39f7084a185697dbcaff9244b60f724831f2c04b6c2e` |
  | Evaluation configuration (SHA-256 of the `DIGEST_SETTINGS` fingerprint, `llm_provider` = `none`) | `47710f0c09e2ce0f7374dd3eee550fb205c9b693f6a0e1c9ff95af93c34ea18a` |
  | Combined identity (`evals.repro.code_digest()`) | `a66c0f542837372a1fe956f8d6f93885b0cdd4c420ced23c2e5dae65bebb3091` |

  - **Scope and limits:**
    - scope `code-digest-2`, covering 201 files;
    - the Git base is `4cfe0b2`, with **uncommitted changes (37 paths)**, so no commit identifies this freeze until the owner commits;
    - line endings are hashed as stored, so compare digests on the same machine.
  - **Only one configuration was recorded:** E3 (local LLM) is not planned, so no second evaluation configuration exists.
  - **No evaluation has been run at this digest.** E3–E6 are not planned.

**Code digest scope (`evals.repro.code_digest`, scope `code-digest-2`, corrected 2026-12-10):**

| Included | Why |
|---|---|
| Every file under `app/` (Python code and the 7 reference CSVs in `app/extraction/reference/` and `app/clinical/reference/`) | Code and reference data both decide results |
| Every file under `evals/` except `evals/reports/` and `evals/work/` | Runners, scorers, generators, guard and independence checker |
| Every file under `migrations/` | The schema the pipeline runs against |
| `pyproject.toml`, `uv.lock`, `.python-version`, `alembic.ini`, `docker-compose.yml` (hashed as `<missing>` if absent) | Dependencies, project and tool configuration, Python version, migration configuration, database image |
| A fingerprint of the effective values of 12 settings: `max_upload_bytes`, `max_pages`, `parse_timeout_seconds`, `embedding_model_revision`, `reranker_model_revision`, `retrieval_rrf_k`, `retrieval_candidates`, `retrieval_rerank_top`, `retrieval_top_k`, `retrieval_abstain_threshold`, `copilot_retrieval_mode`, `llm_provider` | Defaults or `.env` overrides that change a result. Values are hashed only, never written |

| Excluded | Why |
|---|---|
| `evals/reports/`, `evals/work/` | Generated reports and mutable run state (held-out state, partials, `review.json`) |
| `__pycache__/`, `*.pyc`, `*.pyo` | Build artefacts |
| `data/synthetic/` | Datasets are hashed **separately** (manifest and file hashes, checked before every run) |
| `tests/`, `docs/`, `.streamlit/`, `.env.example` | Do not change what an evaluation computes |
| `.env` file bytes; secrets (`db_password`, `llm_api_key`) | Never read for the digest. Only the allowlisted setting values above enter it |
| Location and logging settings (`db_*`, `data_dir`, `log_*`, `app_env`); `demo_mode`; LLM endpoint settings other than `llm_provider` | Do not change results. `db_name == "medimind_test"` and `llm_provider == "none"` are **enforced** by the runners instead |

**Limits:**
- Line endings are hashed as stored, so compare digests on one machine.
- Installed package versions are recorded in the manifest and pinned by `uv.lock`, but the installed environment itself is not hashed.
- Model weights are identified by their pinned revisions (in the settings fingerprint), not by hashing the cache.

## 7. Commands (owner-run, in order, at verification)

> **Deferred (2026-12-16).** These commands were not run. **Do not run the `run_workflows_v2` commands:** that dataset is superseded (§3.2). The list is kept as the original plan.

```text
uv run python -m evals.run_system dev
uv run python -m evals.run_workflows_v2 dev
# owner reviews scenario cards, targets and dev reports
uv run python -m evals.run_system approve-review --reviewer "<owner>"
uv run python -m evals.run_workflows_v2 approve-review --reviewer "<owner>"
uv run python -m evals.run_system heldout
uv run python -m evals.run_workflows_v2 heldout
uv run python -m evals.run_perf --reparse 5
uv run python -m evals.scorecard
uv run python -m evals.repro --out evals/reports/phase8/repro_manifest.json
```
