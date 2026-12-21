# Phase 7 Plan — Appointment Preparation Workflow (as implemented)

> **Status (2026-11-19):** implemented on the owner's instruction from the reviewed plan, Revision 9 (with the Revision 8 decisions; D1–D29). Decisions are recorded in ADR-043, ADR-044 and ADR-045. **Migration 0006 was created but NOT applied**; the owner applies it to `medimind`. **The PostgreSQL tests (T1–T30, R1–R11, L1–L4, L3b, L9, L10) are written but NOT run**, so the consistency guarantees in §4 remain design claims until they pass on PostgreSQL 18 against `medimind_test`. The evaluation dataset `agentic_workflows_v1` was **built and evaluated on 2026-12-09** (§9a): every pre-registered target met on dev and on held-out (run once), with the ordering limitation stated there. No clinical validation is claimed.

> **Status checkpoint (2026-12-09).** Several statements in this plan, including the status note above, are superseded. The plan text is kept as history; the current position is:
> - **Orchestration:** LangGraph now orchestrates the workflow (ADR-046, which supersedes ADR-043's orchestration decision and withdraws its proposed ADR-012 amendment). See §2a.
> - **Migration 0006:** the subtype ownership guard was corrected from `id` to `fact_id` (§8). The migration is applied to **`medimind_test` only**, not to `medimind`.
> - **PostgreSQL tests:**
>   - record-versions: **48 passed, 1 skipped** (owner run);
>   - restart: **11 passed, 1 failed** on the first run. The failure was a wrong test assumption; the test is corrected but **not rerun**.
>   - The restart suite's final result and the remaining integration verification are **DEFERRED** (§9).
> - **Evaluation digest:** the v1 evaluation reports apply to the earlier code digest, not to the current code (§9a).
> - **Strategy:** build first, test later. Unrun verification is recorded as DEFERRED, never as passed.

> **Update (2026-12-16, Phase 8 closure; [ADR-049](DECISIONS.md)).** The notes above are kept as history.
> - **Committed:** Phase 7 was committed as `d458192`.
> - **Default suite:** passed on 2026-12-14 (2,681 passed, 0 failed, 373 deselected).
> - **Observations #1–#3 (§9a):** fixed, with unit tests.
> - **Review findings:** L1 deferred; L3 and L5 accepted; L4 keeps the current test; L6 fixed.
> - **Still deferred:** the restart suite rerun, the remaining integration checks, the browser walkthrough, and migration 0006 on `medimind`.
> - **Evaluation:** the v1 results do not cover the current workflow code. `agentic_workflows_v2` is superseded and was never evaluated.

> **Update (2026-12-16, later; Phase 9 Task A2).** The notes above are kept as history.
> - **PostgreSQL tests**, at schema 0006 on `medimind_test`: the restart suite passed **12 of 12**, and the record-version tests gave 48 passed, 1 skipped. The whole integration suite gave 307 passed, 0 failed, 1 skipped.
> - **No longer deferred:** the restart suite rerun and the remaining integration checks.
> - **Still deferred:** the browser walkthrough, and migration 0006 on `medimind`.
> - **Not tested:** restarts of Streamlit, the PostgreSQL container or the computer.

## 1. Scope

- **In scope:**
  - one appointment-preparation workflow;
  - a read-only **Record overview** built from the same deterministic section builders;
  - a limited chronology section and a documentary medication history;
  - human review in rounds, exclusion revision, approve, reject and cancel;
  - an evidence state with "as of" semantics, and an audit history;
  - version-locked approval and export;
  - Markdown export with a session-only export lifecycle;
  - hardening of untrusted strings in the UI (task 7.14a).
- **Out of scope:**
  - diagnosis, treatment or medication advice, and any claim that a medicine is "current";
  - resolving conflicts;
  - workflow writes to medical records;
  - agents, LLM calls, external sources;
  - ~~LangGraph (D3 declined);~~ *superseded 2026-12-09 by ADR-046: LangGraph orchestrates the workflow (§2a);*
  - free-text topics, PDF export, re-extraction;
  - durable export storage and delivery tracking.

## 2. Architecture

| Layer | Module | Role |
|---|---|---|
| Domain (pure) | `app/workflows/` | `contracts`, `reasons`, `versions`, `evidence`, `templates` (`templates-1`), `compose` (section builders), `fingerprint` (`evidence-fp-2`, `draft-2`), `validate`, `transitions` (hand-written state machine; *since 2026-12-09 not imported by application code, kept as a tested reference table, §2a*), `evidence_state` (§7.6 procedure), `render_md` (`export-md-1`) |
| Services | `app/services/workflow_tools.py` | `EvidenceGateway`: read-only, per-call READ COMMITTED reads through the existing Phase 3–6 read paths |
| | `app/services/appointment_prep.py` | Every saved write, transaction, retry, status change and export authorisation; `check_offer` |
| | `app/services/record_overview.py` | The read-only overview |
| Records | `app/records/workflows.py` | Patient-scoped SQL on `workflow_*`; `ensure_record_version`; version reads and locks (explicit READ COMMITTED) |
| UI | `app/ui/workflow_views.py`, `overview_views.py`, `safe_text.py` | The "Visit preparation" and "Record overview" pages; the session export store; safe rendering |

Rules:
- the domain modules import no database, records, services, UI, network or model code (architecture test);
- no Phase 7 file imports a medical-record write function (architecture test);
- the workflow repository never increments versions and never reads evidence tables (architecture test).

## 2a. LangGraph orchestration (added 2026-12-09; ADR-046)

| Layer | Module | Role |
|---|---|---|
| Orchestration | `app/services/prep_graph.py` | The LangGraph graph: routing, interrupt and resume, per-patient lock, checkpoint. The only application module allowed to import LangGraph (architecture test) |

- **Nodes:**
  - **`enter`:** starts a new run, or re-reads an existing run from the database. A failed re-read ends the graph.
  - **`prepare`:** calls `start_preparation` (compute-then-lock and validation in one service call).
  - **`human_review`:** pauses with `interrupt()`. Only the run id, round and draft hash leave the graph; the UI shows the draft through `view_run`.
  - **`validate_resume`:** checks the decision structure. Then it checks the decision against the paused run, round and draft hash:
    - a mismatch goes back to `enter`, which re-reads the run and asks again;
    - an invalid decision returns to `human_review`.
  - **`apply_decision`:** makes one service call (`approve`, `reject`, `cancel` or `revise_exclusions`). A new round returns to `human_review`; a closed run ends the graph.
- **Resume:** `decide` resumes with `Command(resume=...)`, but only a checkpoint paused at `human_review` for the same run. A missing checkpoint (restart, other process), a checkpoint for another run, or one left mid-node by an exception is never resumed. The run is re-entered from the database instead.
- **Recovered decisions:** a decision that committed just before an exception is reported as already saved. This happens only if it is the identical in-flight decision and the database shows its outcome. It is never replayed.
- **Checkpoint:** `InMemorySaver`, one graph per process, thread `appointment-prep:{patient_id}`. PostgreSQL stays authoritative; the checkpoint is a cache. `forget` drops a patient's checkpoints after history deletion.
- **Not graph steps:**
  - exports;
  - the Record overview;
  - history reads;
  - cancelling a run that is still `running`: the UI calls `appointment_prep.cancel` directly, passing the displayed status as `expected_status`.
- **Concurrency:** a per-patient lock serialises `start`, `decide` and `forget` within one process only. Across processes, compare-and-set and the version locks decide.
- **Tracing:** refused when a LangSmith or LangChain tracing variable is enabled (patient data must not leave the machine).
- **`app/workflows/transitions.py`:** no longer imported by application code. It is kept as a reference table, tested by `tests/test_workflows_domain.py`. Its docstring still says LangGraph was declined. It is left unchanged on purpose, because it is part of the evaluation code digest (§9a).
- **Known minor discrepancy (code docstring):** the ASCII diagram in the `prep_graph.py` module docstring omits the invalid-decision route from `validate_resume` back to `human_review`. The code has that route, and the Mermaid diagram in ARCHITECTURE.md §4.3 shows it. The application code is left unchanged.
- **No LLM, no retry loop:** the graph has no LLM call. The only retries are the service's 3 compute-then-lock attempts.

## 3. Run lifecycle

Statuses: `running → awaiting_review → approved | rejected | stale | cancelled`, plus `running → failed`.
- `revise_exclusions` moves `awaiting_review` (round r) back to `running` (round r+1).
- Every transition is a compare-and-set on status and round, plus the draft hash where the reviewer acted on a draft.
- At most one active run per patient (partial unique index).
- A run left in `running` longer than 300 s becomes `failed` with reason `interrupted`.
- The full table is `app/workflows/transitions.py`; an exhaustive test covers it. *(2026-12-09: the graph and the service enforce the transitions; the table is a reference, §2a.)*

## 4. Version protocol (D5, D20–D27)

- **Version rows:** `patient_record_versions` holds one counter per patient. Migration 0006 creates rows for existing patients. `ensure_record_version` (an idempotent insert) runs before every workflow operation. A missing row inside a lock means `patient_not_found`, never version 0.
- **Increments:** `medimind_bump_one(p)` is the only incrementer, at most once per patient per transaction (`ON CONFLICT … WHERE last_xact IS DISTINCT FROM` the current transaction id).
  - Row triggers on the 10 evidence tables call it for the OLD and NEW owner, in ascending order. UPDATEs fire only when the row really changed.
  - TRUNCATE triggers call it for every patient in ascending order.
  - The T10-F fallback body is shipped as text in the migration and is **not installed**.
- **Ownership guards:** `patient_id` (6 tables) and subtype `fact_id` (4 tables) cannot change (`evidence_owner_immutable`).
- **Compute-then-lock**, for prepare, approval and export:
  1. read `v1` (own READ COMMITTED transaction);
  2. read the evidence through the gateway and compute;
  3. read `v2`; retry if it differs (3 attempts per operation);
  4. evaluate §7.6;
  5. short locked transaction: version must equal `v1`, then compare-and-set and commit.

  No evidence read happens under the lock.
- **Guarantees claimed, once the PostgreSQL tests pass:**
  - an approval commits only when the evidence equals the reviewed evidence;
  - an export is authorised only when it equals the approved evidence at `verified_at`;
  - nothing is claimed after that.

## 5. Hashes (D29)

| Hash | Covers |
|---|---|
| `F` | In-scope evidence records, **included and excluded** (with `inclusion` flags), header counts, code versions. File names and display names are excluded. |
| `draft_hash` | The in-memory draft model (template ids, stored values, labels, citation references with excerpt hashes, exclusions, versions). Documents appear by id. |
| `body_hash` | The rendered Markdown body (`medimind/export-body/1` prefix). |
| `content_hash` | The full export bytes, i.e. a header with the export id and `verified_at`, plus the body. |

- Authorisation requires `F` and `draft_hash` to equal the approved values.
- Two exports never share a `content_hash`.
- A rename changes `body_hash` and `content_hash` only.

## 6. Exports (D26, D28)

- **Authorised snapshots:** each export is a `workflow_exports` row holding ids and hashes only.
- **Session-only bytes:** the bytes live only in `st.session_state["prepared_exports"]`:
  - at most 3 entries; the oldest is evicted only after a *successful* authorisation;
  - entries of other patients are deleted on every render;
  - bytes are offered only when `check_offer` passes.
- **`check_offer` scope:** the row exists, belongs to the patient and run, and the hash matches. It does not check evidence currency; that is the separate evidence-state check.
- **No recovery, no delivery claims:** lost bytes are never recovered and downloads are never recorded. A new export (new id) is allowed while §7.6 against the approval gives `current`.
- **Session behaviour:** behaviour on refresh, new tab and reconnect was **not verified in a browser**. The Streamlit 1.67 docs and AppTest show per-session state; the UI wording says the file "may be lost".

## 7. Safety

- **Wording:** templates only, checked against the frozen Phase 5 output gate (stored values are quoted, so they are judged as evidence). No "current", "should", "recommend" or "stopped".
- **Uncertainty is shown, not hidden:**
  - needs-review items are counted, never shown;
  - family history is left out;
  - unknown identity is labelled on every line;
  - a missing allergy record is "not documented", never "no allergies";
  - conflicts are listed with both sources.
- **Exports:** excerpts go in adaptive code fences and values in code spans. The validator only ever sees the original excerpts.
- **UI (7.14a):** untrusted names go through `st.text` or `escape_label`, at the confirmed Markdown sinks in `copilot_views.py`, `clinical_views.py` and `views.py`.

## 8. Database: migration 0006

An **additive migration with a guarded downgrade**:
- **Upgrade creates:** 6 tables (`patient_record_versions`, `workflow_runs`, `workflow_steps`, `workflow_reviews`, `workflow_drafts`, `workflow_exports`), 6 functions, and 40 triggers (4 per evidence table).
- **Downgrade:** refuses while any workflow row exists.
- **Patient deletion:** `workflow_runs.patient_id` is RESTRICT and its constraint is added to `_PATIENT_RESTRICT_FKS`, so `delete_patient` still answers `patient_not_empty` (ADR-034 kept).

**`fact_id` correction (2026-12-09):**
- **Failure:** the first upgrade of `medimind_test` failed with `column old.id does not exist`. The ownership-guard function referred to `OLD.id`/`NEW.id` on the four fact-subtype tables, but their key column is `fact_id`.
- **Rollback:** Alembic runs the upgrade in one transaction, so the failed upgrade rolled back completely.
- **Fix:** the migration (guard function and owner column), test T20 and the design docs (§4, DATABASE_DESIGN) now use `fact_id`.
- **Applied:** to `medimind_test` only.
- **Not applied to `medimind`:** that is still the owner's step below.

**Applying it (owner only, Windows CMD):**
1. Back up the database first.
2. `uv run python -m app migrate`
3. `uv run python -m app health`

## 9. Tests

| Group | Where | Status |
|---|---|---|
| Domain (hashes, sections, exclusions, validation, transitions, evidence state, export safety) | `tests/test_workflows_domain.py` | Run, pass |
| Service protocol with fakes (T1/T1b/T29/T30/T30b/T30d analogues, rounds, cancel, exports L2–L6) | `tests/test_appointment_prep_service.py`, `tests/workflow_fakes.py` | Run, pass |
| UI and export lifecycle (L5–L8, L11–L13), 7.14a corpus | `tests/test_workflow_ui.py` | Run, pass |
| Architecture, migration structure, model inventory | `tests/test_architecture.py`, `tests/test_migrations.py`, `tests/test_models.py` | Run, pass |
| T1–T31 (with T31b), T10-N, T10-F | `tests/integration/test_record_versions_integration.py` | **Run by the owner 2026-12-09: 48 passed, 1 skipped.** The skipped test is T10-F. T10-F is opt-in: it runs only when `MEDIMIND_RUN_T10F=1` is set, and is intended as the fallback if T10 fails. In the recorded run T10 passed and the variable was not set to `1`, so T10-F was skipped. This followed the T9b, T25 and T30e test fixes. |
| R1–R11, L1–L4, L3b, L9, L10 | `tests/integration/test_workflows_restart.py` | **First run 2026-12-09: 11 passed, 1 failed.** L3 test corrected, not rerun. **Final result DEFERRED** |
| LangGraph orchestration (paths, interrupt and resume, decision binding, recovery) | `tests/test_prep_graph.py` | Unit tests with fakes exist (no PostgreSQL). **Full-file verification after the latest corrections: DEFERRED / unconfirmed** |
| Evaluation `agentic_workflows_v1` (pure, no database) | `evals/run_workflows.py`, `evals/synthetic/workflows.py` | **Run 2026-12-09:** dev and held-out (once), all targets met (§9a) |

Before running the integration tests, note that the existing integration fixtures (`app_settings`, `main_database_unchanged`) probe the configured application database for reachability and snapshot checks. Review that before running them, because running them connects read-only to `medimind`.

**Integration test corrections (2026-12-09).** All of these were defects in the tests or the migration, not in the workflow service:
- **T20, T9b, T25:** these used the subtype `id`; they now use `fact_id`.
- **T30e:** the isolation level is now set through `execution_options` before the transaction begins. Previously a guard query ran before `SET TRANSACTION`, which PostgreSQL rejects.
- **T31 and T31b** were added for the cancellation `expected_status` fix:
  - **T31b** is sequential: the run moves to `awaiting_review` and is committed before an old "cancel running" arrives, which gets `run_changed`.
  - **T31** is concurrent and waits on a filtered lock wait.
- **L3 (restart suite):**
  - **What failed:** the test's "out-of-scope insert" was a new undated document. Documents is an always-included section (`ALWAYS_SECTIONS`), so the document entered `F` and the draft, and refusing the export was correct under §5.
  - **The correction:** the test now flips `pages.has_tables` on the existing document. That is an evidence write outside `F`: `record_version` changes, but `F`, `draft_hash` and `body_hash` stay unchanged.
  - **What still covers the original intent:** a genuinely out-of-scope insert is covered by the unit test `test_L3_out_of_scope_insert_keeps_F_draft_and_body`.
  - **Status:** the correction is implemented but **not rerun**.
- **Product behaviour this confirms:** any new upload makes an approved summary non-exportable, because the Documents section changes. The reviewer prepares and approves a new summary.

**DEFERRED (build first, test later):**
- the corrected restart suite;
- the remaining integration verification;
- the full default suite;
- the manual browser checklist, including the two-tab check;
- applying 0006 to `medimind`.

## 9a. Evaluation `agentic_workflows_v1` (2026-12-09)

- **What it measures:** the deterministic workflow code (section builders, validation, hashes, Markdown export, the §7.6 evidence-state procedure in locked mode), on 11 hand-written scenario categories: documented history, allergy not documented, allergy none known, needs-review and family history, identity, conflicts, date window, reviewer exclusions, hostile strings, discontinued and uncertain medicine match with a section subset, and corrupted provenance. Each scenario also has evidence mutations after approval (16 per split). The database protocol is **not** measured here (it belongs to the PostgreSQL tests above).
- **Gold:** written by hand in `evals/synthetic/workflows.py` from the rules in §7 and ADR-043–045, not by calling the builders: the full line set (section, template, key), selected parameters, identity labels, hidden ids, conflict citations, expected issue codes, and for each mutation the expected state and whether the draft hash and export body change.
- **Protocol:** the dataset and 13 targets were frozen in `data/synthetic/agentic_workflows_v1/manifest.json` at build, before the first run. `heldout` requires a dev report with the same code digest (workflow code, service and runner unchanged), writes its marker before evaluating and refuses a second run. Before the held-out run, the runner was checked in memory against deliberately wrong gold and an unsafe body: each check reported the planted error.
- **Results (measured):**

| Metric | Target | Dev (11 scenarios, 124 lines, 16 mutations) | Held-out (11, 123 lines, 16 mutations; once) |
|---|---|---|---|
| Line precision / recall | ≥ 0.98 | 1.0 / 1.0 | 1.0 / 1.0 |
| Scenario exact rate | ≥ 0.90 | 1.0 | 1.0 |
| Parameter accuracy | ≥ 0.98 | 1.0 (27) | 1.0 (26) |
| Identity label errors, hidden leaks, conflict citation errors | 0 | 0, 0, 0 | 0, 0, 0 |
| Validation outcome accuracy | 1.0 | 1.0 | 1.0 |
| Own-wording violations, export structure violations | 0 | 0, 0 | 0, 0 |
| Determinism under reordered input | 1.0 | 1.0 | 1.0 |
| Evidence state accuracy, hash-change accuracy | 1.0 | 1.0, 1.0 | 1.0, 1.0 |

- **Reports:** `evals/reports/agentic_workflows_v1/workflows_dev.md` and `workflows_heldout.md` (JSON alongside).
- **Code digest changed (2026-12-09):** the reports were produced at code digest `41f0cf55…` (`evals/run_workflows.py::code_digest`, over `app/workflows/*.py`, `app/services/appointment_prep.py` and the two evaluation files). The cancellation `expected_status` fix changed `appointment_prep.py`, so the current digest is `adfbc07c…`.
  - **What the results still cover:** the reports describe the earlier code. They are **not** evidence for the current code.
  - **Why v1 can't be rerun:** the held-out completion marker (`evals/work/agentic_workflows_v1/heldout.done`) exists, so v1 held-out cannot run again. The v1 artifacts are left unchanged.
  - **Re-measuring the current code** would need a new evaluation version (owner decision).
- **Limitation:** the approved methodology froze the held-out split *before* the section builders existed, and the owner was to review about 10 scenario cards. Neither was possible: the scenarios and gold were written after the builders, by the same developer, and were not reviewed by the owner. The perfect scores show the code does what its author specified; they are not an independent validation.
- **Observations (not counted as failures; owner decision whether to change):**
  1. When every medication in scope awaits review, the gaps section still says "No medication records found … for this period", next to the review count. The count is correct, but the sentence can read as "nothing exists".
  2. With a date window, `med.first` ("First documented …") means first *within the window*; an earlier record outside the window is not mentioned.
  3. Excluding a medication fact does not exclude its "confirm its status" question line; the reviewer must exclude both (the dataset's exclusion scenario does so).

  *Update 2026-12-16:* all three were fixed after this evaluation (`compose-2`, `templates-3`). The v1 results describe the code before the fixes.

## 10. Not done (remaining work)

1. ~~**Evaluation dataset `agentic_workflows_v1` and its runner (plan tasks 7.3 and 7.15): not built.**~~ **Done 2026-12-09** on the owner's instruction to build the rest of Phase 7, as a fresh dataset frozen before its first run, with the limitation stated (§9a). The owner's scenario-card review did not happen.
2. ~~**The PostgreSQL integration tests** have not been run (no database authorisation in this pass).~~ *Updated 2026-12-09:*
   - record-versions: 48 passed, 1 skipped;
   - restart: 11 passed, 1 failed, then the L3 test was corrected. **The rerun is DEFERRED**, as is the remaining integration verification (§9).
3. **Manual browser checklist** (D18): hostile file and patient names; download behaviour; refresh, new tab and reconnect behaviour of the export store. Also the **two-tab browser check**. Partial browser walkthrough performed on 2026-12-16; see docs/PHASE_8_PLAN.md §20. Remaining checks are incomplete.
4. **Applying migration 0006 to `medimind`:** your step. *(2026-12-09: applied to `medimind_test` only.)* *2026-12-16: deferred. Visit preparation and `python -m app stats` need it on `medimind`.*
5. ~~**The ADR-012 amendment** (LangGraph replaced by the hand-written state machine) needs your approval. It is recorded as Proposed in ADR-043.~~ **Resolved 2026-12-09 by ADR-046:** LangGraph is used, ADR-012 stands, and the amendment is withdrawn.
6. **Outstanding review findings L1 and L3–L6** (lows from the independent review of the LangGraph implementation): **pending**. Their detailed contents were **not reverified** during the 2026-12-09 documentation checkpoint. M1, M2 and L2 from that review are fixed.
   - *2026-12-10 (Phase 8 WS0):* the review text was located and each finding re-checked against the code.
   - **L6 fixed, not yet verified.** `_offerable` in `app/ui/workflow_views.py` now catches a database error from `check_offer`. It logs the export id and the error class only, does not offer the file on that run and keeps the prepared entry. Every other exception still propagates. Three regression tests were added to `tests/test_workflow_ui.py` (`test_review_l6_…`); they have **not been run**. *2026-12-16: probably included in the passing default run of 2026-12-14 (inferred from markers).*
   - ~~L1, L3, L4 and L5 remain pending an owner decision.~~ *Decided 2026-12-16 (ADR-049):* L1 deferred; L3 and L5 accepted; L4 keeps the current test.
   - This L6 is the review finding, not the export-lifecycle test id L6.
7. ~~**Three evaluation observations** (§9a): owner decision pending.~~ **Done:** fixed, with unit tests.
