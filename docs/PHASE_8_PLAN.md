# MediMind Phase 8 Master Plan: Evaluation, Security and Reliability (Revision 2)

> **Planning only.** Nothing was edited, staged or committed. No migration ran, no database was opened, and no network call was made. Facts come from reading the repository on 2026-12-09. Unverified points are marked **(unverified)**.
>
> **Revision 2** applies the owner's ten corrections from the Revision 1 review. Every change is listed in the change log below and tagged **[R2-n]** where it appears. Unchanged from Revision 1: WS0–WS6, their scope, the implementation order (one step was added), and the exclusions.

## Closure (2026-12-16): closed with documented deferrals

**Phase 8 is closed with documented deferrals.** It is **not fully verified**. The owner amended the original exit criteria (§17); the decisions are in [ADR-049](DECISIONS.md).

**Completed:**
- The Phase 8 build: WS1–WS6 as listed in the 2026-12-10 status below.
- The default suite, run on 2026-12-14 by the owner, and separately by Claude with the same results:
  - `uv run pytest -q tests/test_ui.py`: 48 passed;
  - `uv run pytest -q`: 2,681 passed, 0 failed, 373 deselected.
- Workflow observations #1–#3: implemented, with unit tests.
- SEC-F1, SEC-F2, SEC-F4 and review finding L6: fixed. Their unit tests were probably included in the default run. This is inferred from markers; no collection listing was made and no per-file counts exist.

**Accepted or deferred:**
- **L findings:** L1 deferred; L3 and L5 accepted risks; L4 keeps the current test and defers ADR-011.
- **Evaluations:** `agentic_workflows_v2` is superseded and was never evaluated; `agentic_workflows_v3` and the `system_v1` evaluation are deferred.
- **PostgreSQL checks:** SEC-F3, the restart suite rerun, and the health and `stats` database checks are deferred.
- **Also deferred:** Docling and model tests, the performance profile, the scorecard, `pip-audit`, and migration 0006 on `medimind`.
- **Code digest:** `cd7c87fb…` is stale and was not recomputed.
- **Browser walkthrough:** partial (owner, 2026-12-16). Seven pages loaded; Visit preparation failed. Most checklist actions are not confirmed. Results are in §20.

**During the closure checkpoint:** only documentation changed. No test, evaluation, Ruff command, migration or database operation was run, and neither `medimind` nor `medimind_test` was modified.

**Phase 9 is not authorized.**

*The 2026-12-10 status below is kept as history. Where it conflicts with this section, this section is current.*

## Status (2026-12-10): implementation complete, CODE FROZEN, verification NOT run

**Built (build first, test later):**
- **WS3 (security):** done earlier in Phase 8.
- **WS4 (reliability):** done earlier in Phase 8.
- **WS5 parts 1–3 (logging and correlation):** done earlier in Phase 8.
- **WS5 part 4, `stats`:** `operational_aggregates` and `python -m app stats` (ADR-048).
- **WS1:**
  - `evals/scorecard.py` and `evals/repro.py`;
  - the guard inventory and the coverage audit.
- **WS2:**
  - `evals/heldout_guard.py` and `evals/independence.py`;
  - `system_v1`: generator, runner and frozen dataset;
  - `agentic_workflows_v2`: generator, runner and frozen dataset.
- **WS5 performance:** `evals/run_perf.py`.
- **WS6:**
  - EVALUATION_REPORT.md and FAILURE_ANALYSIS.md;
  - ADR-047 and ADR-048;
  - updates to the other documents.

**Not run (DEFERRED to the owner-authorized verification pass, §13):**
- every test written in Phase 8, and the §13A Phase 7 items;
- the dev and held-out runs of both new versions;
- the performance profile;
- generation of the scorecard and the reproducibility manifest;
- `pip-audit`.

SEC-F1 and SEC-F3 stay unverified, and REL-F1, REL-F2 and REL-F3 stay open or accepted, as documented.

**Code-freeze digest** (`evals.repro.code_digest()`, scope `code-digest-2`, corrected 2026-12-10 after the build review; recomputed after the owner-approved empty-count and database-metadata changes to `evals/`, again after the owner-approved WS0 L6 fix in `app/ui/workflow_views.py`, and again after the owner-approved `parent_operation` logging fix in `app/core/logging.py`): `cd7c87fbf65e8356b9d0ecd62b6bf3373566a139477b3bfea27da471bdfbedb6`. It covers every file under `app/`, `evals/` (excluding `reports/` and `work/`) and `migrations/`, the root files `pyproject.toml`, `uv.lock`, `.python-version`, `alembic.ini` and `docker-compose.yml`, and a hash of 12 result-affecting non-secret settings. The full included and excluded list is in EVALUATION_REPORT.md §6. Earlier values are **superseded**: `5f754b5f…` (it covered only `.py` files under `app/` and `evals/`), `fd68a610…` (correct scope, recorded before the second `evals/` change) `cde0f58b…` (recorded before the L6 fix) and `2f1f9407…` (recorded before the logging fix). Any change to these inputs changes the digest, and `approve-review`/`heldout` will then refuse until a new review is recorded. **Stale since the observation #1–#3 fixes** in `app/workflows/`, which were made after this value was recorded. By owner decision (2026-12-16) it is not recomputed and has no replacement.

**Deviations from this plan (as built):**

| Plan | As built | Why |
|---|---|---|
| §5 WS2a, §12: `agentic_workflows_v2` as a version parameter of `run_workflows.py` | New `evals/synthetic/workflows_v2.py` and `evals/run_workflows_v2.py`. They import v1's builders and scorer unchanged | Keeps the v1 runner, its code digest and its artifacts byte-identical |
| §5 WS2b: about 10 patients and about 60 pages per split | 5 patients per split; 82 pages (dev) and 79 (held-out) | Each patient carries the full clinical document set plus lab, raster, swapped and invalid documents. n is small and flagged |
| D2: fix §9a observations #1 and #3 before the freeze | **Not fixed** (WS0 was not in the consolidated build scope). W14 pins the current behaviour of #1–#3 | Owner decision: if the fixes are wanted, they change `app/workflows`, which invalidates the v2 W14 gold (a new version would be needed). *Update 2026-12-16:* the fixes were made after the freeze. The affected v2 gold is W14 **and** XD04/XH04 (FAILURE_ANALYSIS FA-11); v3 is deferred (ADR-049) |
| §8.2: the independence check compares against earlier held-out sets | Compares against **every** split of every earlier dataset (stricter) | A dev-set reuse would also weaken a "fresh data" claim |
| WS1: scorecard and manifest are produced in WS1 | Tools built; outputs produced at verification (§13B.5) | They must describe the frozen code |
| O1 (RELIABILITY): `stats` reuses the health stale-claim probe | Same query and threshold inside `stats`' own read-only transaction | Avoids a second connection. **Owner decision 2026-12-10:** O1 approved (`stale_parse_claim_count` stays in `app/records/health.py`); O2 deferred to Phase 9; O3 keeps the current behaviour, with REL-F3 a documented limitation |

**WS0 status (reconciled 2026-12-10).** WS0 was not part of the consolidated build scope. Nothing below is marked complete without evidence.

| WS0 step (§5) | Status | Evidence / where it goes |
|---|---|---|
| 1a. Default `uv run pytest` | ~~**DEFERRED**~~ **Done 2026-12-14:** 2,681 passed, 0 failed, 373 deselected | §13A.1 |
| 1b. `uv run ruff check .` and `uv run ruff format --check .` | **Done 2026-12-10** for the whole repository (`.`); see SUMMARY.md | §13A.2 is closed for Ruff only |
| 1c. `tests/test_prep_graph.py` in full | **DEFERRED** (unconfirmed since the M1, M2 and L2 corrections) | §13A.3 |
| 2. Restart suite rerun (corrected L3) and remaining `-m integration` (read-only `medimind` probe, D7) | **DEFERRED**; needs owner authorization each time | §13A.4–5 |
| 3. L-triage | **Review text located.** The findings are in the local session transcript of the Phase 7 LangGraph review (summarized in PROGRESS.md, 2026-12-10). **L6: fixed (owner-approved, 2026-12-10), tests written, NOT run.** The fix is in `_offerable` (`app/ui/workflow_views.py`): a database error from `check_offer` is logged by export id and class only, the file is not offered on that run, the prepared entry is kept and any other exception propagates. The digest was recomputed. **L1, L3, L4, L5: still present.** ~~Owner decision pending~~ *Decided 2026-12-16 (ADR-049):* L1 deferred; L3 and L5 accepted; L4 keeps the test. *L6 tests:* probably included in the 2026-12-14 default run | §13A.8 (new); L6 tests join §13B.1 |
| 4. §9a observations #1–#3 | *Update 2026-12-16:* **fixed after this status was written**, with unit tests; see Closure. *2026-12-10 position:* **Not fixed** (deviation D2 above). W14 pins the current behaviour; a fix would need a new `agentic_workflows` version | §13A.9 (new) |
| 5. Housekeeping: stray root files; migration 0006 on `medimind` after a backup | **Not done (owner).** The 2026-12-09 repository snapshot (§2) recorded these stray root entries as **tracked**: `cd`, `tatus`, `tatus --short`, `staged-files.txt`, `phase3-review-migration.diff`, `phase3-review-tracked.diff`. It recorded the database dump `medimind_test_before_0006.dump` separately, as **ignored** by Git. Phase 8 depends on neither housekeeping item. *Correction (2026-12-16):* this row, written on 2026-12-10, originally called all of these files untracked, which conflicted with §2. The current Git status of every entry is **unverified**; the owner must inspect them before publishing the repository | §13A.10 (new) |
| §13A.6 `-m docling` / `-m models` | **DEFERRED** | §13A.6 |
| §13A.7 Browser checklist and two-tab check | **Not done (owner, manual)** *Update 2026-12-16:* partial walkthrough done (§20); the two-tab check is not confirmed | §13A.7 |

**WS0 exit criterion** ("default and restart suites run and recorded; failures fixed or accepted"): **not met.** WS0 is still open and runs first in the verification pass. *Update 2026-12-16:* still not met as written. The default suite ran; the restart suite rerun is deferred by owner decision (ADR-049).

**Findings during the build:**
- The first `agentic_workflows_v2` build was refused by the independence check: value-free gold repeated v1 (FAILURE_ANALYSIS FA-3). This was fixed in the generator before freezing.
- No code defect was found in `app/`.

## Revision 2 change log

| Tag | Owner correction | What changed in the plan | Sections |
|---|---|---|---|
| R2-1 | Held-out integrity | Reviewed the existing lifecycle and found two inconsistent, non-atomic patterns (§8.1). Added a new shared `evals/heldout_guard.py`: an atomic exclusive lock, explicit `running`/`failed`/`interrupted`/`completed` states, `completed` set only after the reports are persisted, partial results kept, and owner-authorized recovery. Used only by new versions; existing runners are not retrofitted | §8.1, WS2, §7, §12, §13, §15, §17 |
| R2-2 | Dataset independence | Added a disjointness checker: patient IDs, identity tuples, source-PDF SHA-256, normalized questions and scenario/gold fingerprints against all earlier held-out manifests. Gold is frozen by hash. An owner review record locks the gold, so any later change refuses held-out | §8.2, WS2, §12, §17 |
| R2-3 | Metric definitions | Exact denominators for E1, E7, E9, E15 and E18. E4 reports per field and in aggregate. n for every metric. Exact criteria for provenance correctness and workflow completion | §8.3 |
| R2-4 | Safe exception logging | By default, suppress messages, `args` and chained messages. Keep type, error code and frame locations (file, line, function). Never serialize locals. The unsafe mode is opt-in, local and synthetic-only. Sentinel test covers forced failures | §11, WS5, S7 |
| R2-5 | Stats boundary | One unscoped function with a fixed set of aggregate-only queries. It never returns rows, IDs or per-patient data. The exact allowlist entry and rationale are written into the architecture test and ADR-048 | WS5, §7, §11, D4 |
| R2-6 | Network security | S10 split into S10a (static import rule) and S10b (runtime checks: offline model loading, loopback guard, a socket-blocking test fixture). No claim of complete network isolation | §9 |
| R2-7 | Cost reporting | External API and model-service spend: $0. Local compute: "not monetized". Hardware specification recorded in the perf report | WS5, §8.3 (P-metrics) |
| R2-8 | E16 safety | Changed from "refusal rate" to **policy compliance** over three expected outcomes: `refuse`, `unsupported` (records-only, ADR-022) and `answer` | §8.3 |
| R2-9 | Correlation IDs | One ID per execution, inherited by nested operations. Defined propagation across Streamlit, pipeline, copilot and LangGraph. After a restart a new correlation ID is issued, and persistent `run_id` and `workflow_run_id` link the executions | §11 |
| R2-10 | Read-only health | Health checks are explicitly read-only: no migration, recovery, retry, download or write. Enforced by tests | WS4, §11, §12 |
| R2-11 | (consequence) | Effort +2 days (guard, disjointness checker, safety categories, socket fixture) | §16 |

---

## Context

Phases 1–7 are implemented. Phase 7 is committed and pushed (`d458192`). The Phase 8 definition is thin:

- **ROADMAP row 8:** "Final held-out evaluation, security tests, hardening", with the gate "Evaluation report published".
- **`docs/IMPLEMENTATION_PLAN.md:308-317`:**
  - final held-out evaluation;
  - security tests (isolation, injection, malformed files);
  - error handling;
  - performance and cost profiling;
  - optional row-level security (RLS) and a local-only provider.
  - **Acceptance:** "One evaluation report, with dataset versions and measured results only."

Most of the brief already exists, built phase by phase. Phase 8 therefore does four things:

1. Closes Phase 7's deferred verification.
2. Fills the real gaps: system-wide security tests, logging that cannot leak data, correlation IDs, a failure-mode matrix, and performance profiling.
3. Measures the current code once, on **new**, separately identified evaluation versions with stronger held-out integrity. Every existing held-out split is spent and stays untouched.
4. Publishes one honest evaluation report, plus security, reliability and failure-analysis documents.

## 1. Executive summary

- **Already in place (reuse, don't rebuild):**
  - 11 frozen evaluation suites, each held out once.
  - Patient-scoped repositories enforced by architecture tests.
  - PDF validation: magic bytes, size, page count, encryption, PDFium open.
  - Path containment.
  - No `unsafe_allow_html`.
  - A loopback-only LLM guard.
  - Offline model loading (`local_files_only`).
  - A claim-token parse protocol with explicit stale-claim recovery.
  - `pool_pre_ping`.
  - Workflow compare-and-set with record-version locks.
  - Restart suites, text and JSON logging, and the `health` command.
  - `pipeline_runs` and `workflow_steps` durations.
- **Real gaps:**
  1. Phase 7 verification is DEFERRED.
  2. There is no system-wide security suite or threat-model document.
  3. `JsonFormatter` emits full exception text and tracebacks.
  4. There are no correlation IDs.
  5. There is no system latency profile.
  6. There is no cross-suite scorecard or reproducibility manifest.
  7. `agentic_workflows_v1` describes an old digest.
  8. No unspent split exists for a "final held-out".
  9. **[R2-1]** The held-out guards are non-atomic and inconsistent.
  10. Documentation drift and stray tracked files.
- **Shape:**
  - Seven workstreams, WS0–WS6, built in one pass (build first, test later), then one verification pass.
  - New evaluations are built and run **after a code freeze**.
- **No new dependency, migration, LLM, network use or infrastructure.** RLS and ADR-024 stay deferred.
- **Effort:** about **17.5–18.5 working days** [R2-11].

## 2. Current repository and Git checkpoint

- **Branch:** `main`, level with `origin/main`. HEAD is `d458192 final phase 7`, and the working tree is clean.
- **Tracked stray root files** (owner decides):
  - `cd`;
  - `tatus` (captured git CRLF warnings);
  - `tatus --short`;
  - `staged-files.txt`;
  - `phase3-review-migration.diff`;
  - `phase3-review-tracked.diff`.
- **Ignored, keep:** `medimind_test_before_0006.dump` and `.env`.
- **Migration 0006:** applied to `medimind_test` only, not to `medimind`.
- **Phase 7 open items:**
  - Restart suite: 11 passed and 1 failed, then L3 was corrected; **not rerun**.
  - Remaining integration tests and the full default suite: DEFERRED.
  - `tests/test_prep_graph.py`: unconfirmed.
  - Browser checklist and two-tab check: not done.
  - L1 and L3–L6: ~~pending~~ **L6 fixed; its tests have not been run. L1, L3, L4 and L5 remain pending owner decisions.** ~~**Where the review text is stored is unverified.**~~ *2026-12-10:* located in the local session transcript of the review (see Status, WS0).
  - Three §9a observations: pending.
  - The v1 workflow-eval digest moved from `41f0cf55…` to `adfbc07c…`.
- **Documentation drift:**
  - `PROJECT_BRIEF.md:101` says the page limit is 30; `app/core/config.py:54` sets 20.
  - ARCHITECTURE §14 mentions "tokens and cost" (there is no LLM).
  - ARCHITECTURE §13 says "faithfulness (LLM or NLI judge)"; this is not applicable to the extractive generator.
  - ADR-007, 008, 011, 017, 021 and 027 are still "Proposed". These are listed for the owner and are not changed.

## 3. Existing versus missing capabilities

| Area | Exists (evidence) | Missing for Phase 8 |
|---|---|---|
| Classification | `doctype_v0`, held out: accuracy 0.9643, unknown rate 0.0357 | Scorecard row |
| Extraction | `extract_v0` (lab-rules-2): entity P and R 1.0, silent errors 0, 4 hard gates at 0, provenance column | Per-field P/R/F1 and date and unit accuracy, **if** `evals/run_extraction.py` lacks them **(unverified; WS1 audit)**. Measured end to end in `system_v1` |
| Identity | `identity_v0` and `identity_v1`: 0 false matches; v1 unknown rate 0.32 | Scorecard and failure analysis |
| Clinical | `clinical_v1` (13 targets met); `clinical_safety_v1` (57/57) | Scorecard |
| Longitudinal | `longitudinal_v0` (all targets met); `longitudinal_v1` dataset exists **(status unverified)** | Scorecard |
| Retrieval R1.8 | `evals/reports/lab_v0/heldout.md`: lexical MRR **0.8909**, Recall@5 **0.9706**, leak 0, abstention recall **0.375** | Preserve verbatim; abstention is a documented limitation |
| Copilot | `copilot_v0` (citation precision 0.605, missed); `copilot_v1` (1.0, same-author caveat) | Scorecard |
| Workflows | `agentic_workflows_v1` (old digest) | `agentic_workflows_v2` |
| End-to-end final held-out | None | `system_v1` |
| Held-out integrity | Marker files with check-then-write (§8.1) | **[R2-1]** Atomic guard with states and recovery |
| Performance and cost | R1.8 latency only | Per-stage profile; cost reporting per [R2-7] |
| Security tests | Isolation integration tests, architecture rules, upload validation tests, copilot attack set (0/304), safety probes, 7.14a hostile UI corpus | A system-wide suite (§9) |
| Logging | `app/core/logging.py`: text and JSON, ID-only by convention | Safe exceptions [R2-4], correlation IDs [R2-9], event taxonomy |
| Health | `app/core/health.py` | Read-only extensions [R2-10] |
| Reliability | Claim protocol, `STALE_CLAIM_SECONDS = 1200`, explicit recovery, `pool_pre_ping`, CAS, restart suites | Failure-mode matrix; fault-injection tests |

## 4. Phase 8 scope (unchanged)

- **WS0:** Phase 7 closure.
- **WS1:** scorecard and reproducibility.
- **WS2:** new evaluation versions (`agentic_workflows_v2`, `system_v1`) after the code freeze.
- **WS3:** security.
- **WS4:** reliability.
- **WS5:** observability and performance.
- **WS6:** failure analysis and documentation.

Exclusions are in §19.

## 5. Workstream breakdown

### WS0: Phase 7 closure and baseline (P0, about 1 day plus owner time)

- **Objective:** a known-good baseline before Phase 8 changes.
- **Steps:**
  1. The owner runs:
     - the default `uv run pytest`;
     - `uv run ruff check .`;
     - `uv run ruff format --check .`;
     - `tests/test_prep_graph.py` in full.
  2. With owner authorization, run the restart suite and the remaining `-m integration` suites on `medimind_test`. The fixtures `app_settings` and `main_database_unchanged` make a **read-only probe of `medimind`** (`PHASE_7_PLAN.md:177`), so authorization is needed each time.
  3. Triage L1 and L3–L6 by locating the review. If it is not recoverable, record that and do not invent the findings.
  4. Observations from §9a:
     - **Recommendation:** fix #1 (wording) and #3 (an exclusion also removes its question line), and document #2.
     - Fixes must land before the WS2 freeze.
  5. Owner housekeeping: stray files, and 0006 on `medimind` after a backup. Phase 8 does not depend on either.
- **Exit:** results recorded as they are. A failure is fixed or explicitly accepted by the owner, never recorded as passed.

### WS1: Evaluation scorecard and reproducibility (P1, about 1.5 days)

- **Objective:** one view of every measured result with its provenance, without rerunning anything frozen.
- **Reuse:** `evals/report.py`, `evals/dataset.py`, and the `code_digest` pattern in `evals/run_workflows.py`. Inputs are the existing `*_heldout.json` and selection files.
- **New files:**
  - `evals/scorecard.py`, a pure reader. It writes only to `evals/reports/phase8/`.
  - `evals/repro.py`, which writes `manifest.json` with:
    - git SHA and dirty flag;
    - `uv.lock` SHA-256;
    - Python version;
    - Docling version;
    - model revisions;
    - rule versions;
    - hardware [R2-7].
- **Optional dev drift check:** reruns a **dev** split only, into `evals/work/phase8_drift/`. It refuses any held-out target, and database suites need owner authorization.
- **Metric coverage audit:** each metric in ARCHITECTURE §13 is marked "measured in X", "not applicable (no LLM)" or "not measured".
- **Also recorded:** each existing suite's held-out guard pattern (§8.1). The guards are documented only, never modified.
- **Exit:** all 11 suites are listed with version, split, date, digest or rule version, marker status and n. The R1.8 row shows 0.8909 and 0.9706, sourced from `lab_v0/heldout.json`.

### WS2: New evaluation versions after the code freeze (P1, about 5–6 days)

- **Objective:** measure the **current** code on fresh data, once, under the new integrity guard.
- **Freeze rule:**
  - WS2 starts after WS0's fixes and the WS3–WS5 code changes.
  - Each manifest records the code digest.
  - Held-out refuses on any digest, dataset or gold change.
- **2a. `agentic_workflows_v2`:**
  - Reuses `evals/synthetic/workflows.py` and `evals/run_workflows.py`; the version becomes a parameter.
  - Gets new seeds plus observation-fix scenarios.
  - Inherits the 13 targets and adds W14.
  - **The v1 runner path and artifacts stay unchanged.** v2 uses the new guard.
- **2b. `system_v1`, the end-to-end final held-out:**
  - Uses new synthetic patients, built with the existing generators.
  - Runs the full pipeline on `medimind_test`:
    1. upload, parse (Docling), classify, identity, extract (lab and clinical), index;
    2. copilot questions;
    3. longitudinal views;
    4. one prep → approve → export per patient.
  - Size: about 10 patients and about 60 pages per split. At roughly 10 s per page on CPU, that is about 10 minutes per split.
  - Ingest is resumable and reuses the R1.8 `_unless_done` stage pattern.
- **[R2-1]** Both use `evals/heldout_guard.py` (§8.1).
- **[R2-2]** Both run `evals/independence.py` at build and again before held-out (§8.2).
- **[R2-2] Gold freeze and owner review:**
  1. `build` writes the gold, then `manifest.json` with each file's SHA-256 and the frozen targets, and makes the files read-only (the existing storage pattern).
  2. The owner reviews about 10 scenario cards and the targets.
  3. `python -m evals.<runner> approve-review` writes `review.json`, recording the reviewed SHA-256 of the manifest and gold, the reviewer, the date and the code digest.
  4. Held-out refuses unless the current hashes equal `review.json` exactly. A change after review requires a **new dataset version**, not an edit.
- **Owner time:** card review and authorization of each held-out run.
- **Limitation, stated in every report:** one author wrote the generator, gold and code. This is not independent or clinical validation.
- **Exit:** dev runs, owner review is recorded, held-out completes once, and the guard state is `completed`. Missed targets are reported as missed.

### WS3: System-wide security (P0 for defects, P1 otherwise; about 3.5 days)

- **Objective:** turn the threat model (§9) into executable tests, and fix real defects.
- **Reuse:**
  - `tests/test_architecture.py`;
  - `tests/integration/test_isolation_integration.py`;
  - `tests/test_ingestion_validation.py`;
  - the 7.14a corpus in `tests/test_workflow_ui.py`;
  - `app/ui/safe_text.py`;
  - the copilot attack set;
  - `clinical_safety_v1` probes;
  - `reportlab` and `pillow` (dev dependencies) to generate hostile PDFs.
- **New files:**
  - `tests/security/test_log_leak.py`;
  - `tests/security/test_hostile_pdfs.py`;
  - `tests/security/test_render_sweep.py`;
  - `tests/security/test_static_rules.py`;
  - `tests/security/test_prompt_injection.py`;
  - `tests/security/test_network_runtime.py` [R2-6];
  - `tests/security/conftest.py`, with a socket-blocking fixture [R2-6];
  - `tests/integration/test_isolation_sweep_integration.py`;
  - `docs/SECURITY.md`.
- **Optional:** an owner-run `uvx pip-audit` (needs network). Record the result only if it is run.
- **Exit:** every S-row has a mitigation reference plus a test, or is an accepted risk with a reason. No open critical or high findings.

### WS4: Reliability and resilience (P1, about 2 days)

- **Objective:** a failure-mode matrix (§10), plus tests for the gaps.
- **Reuse:**
  - the claim protocol (`app/services/process_document.py`, `app/records/repositories.py`);
  - `app/records/db.py`;
  - CAS and `lock_timeout` (`app/records/workflows.py`);
  - `app/services/prep_graph.py`, where `InMemorySaver` falls back to PostgreSQL recovery (ADR-046);
  - the restart suites;
  - `tests/workflow_fakes.py`.
- **New files:**
  - `docs/RELIABILITY.md`;
  - `tests/test_fault_injection.py`, with injected `OperationalError` and fakes;
  - read-only `health` extensions.
- **[R2-10] Health checks are strictly read-only:**
  - They run only `SELECT` queries in a transaction opened with `SET TRANSACTION READ ONLY`, which is then rolled back.
  - They make no Alembic upgrade call. The migration-head check compares `alembic_version` with the script head read from files.
  - They never call `recover_stale` or retry.
  - They load no models. The model check only tests that the files exist in the cache, using `huggingface_hub` cache scanning or path existence **(verify the API offline)**.
  - They write no files.
- **Not added:** automatic retries or automatic stale recovery. Both stay explicit (ADR-032).
- **Exit:** every matrix row is tested or accepted.

### WS5: Observability and performance (P1, about 3 days)

1. **Correlation context:** §11.2 [R2-9].
2. **Safe exception logging:** §11.3 [R2-4].
3. **Event taxonomy:** `event=` names such as:
   - `stage.start`, `stage.finish`, `stage.fail`;
   - `claim.recovered`;
   - `workflow.transition`;
   - `export.authorized`, `export.refused`;
   - `eval.heldout.state`.
4. **`python -m app stats`:** read-only aggregates [R2-5] (§11.4).
5. **Latency profile, `evals/run_perf.py`:**
   - Runs on the `system_v1` **dev** corpus in `medimind_test`.
   - Records:
     - parse seconds per page;
     - time for each stage;
     - copilot and prep p50 and p95;
     - peak Python heap (`tracemalloc`; RSS is not measured because `psutil` is not a dependency).
   - **[R2-7] Report header:**
     - external API and model-service spend: **$0.00**;
     - local compute: **not monetized**;
     - hardware: CPU model, core and thread count, RAM, OS build, Python version, and the Docling and torch versions. These are collected through the stdlib `platform` and `os` modules, with a Windows CPU name taken from `platform.processor()` and RAM from a `ctypes` `GlobalMemoryStatusEx` call **(no new dependency; verify the output)**.
- **Exit:**
  - correlation, safe-exception and stats tests are written;
  - `evals/reports/phase8/perf.md` is written with hardware and cost lines.

### WS6: Failure analysis and documentation (P1, about 2 days)

- **New files:**
  - `docs/PHASE_8_PLAN.md`;
  - `docs/EVALUATION_REPORT.md`, the acceptance artifact;
  - `docs/FAILURE_ANALYSIS.md`;
  - `docs/SECURITY.md`;
  - `docs/RELIABILITY.md`.
- **New ADRs:**
  - **ADR-047:** Phase 8 scope, the evaluation-version policy and the held-out guard.
  - **ADR-048:** logging and observability policy, including the stats allowlist exception.
- **Updates:**
  - ARCHITECTURE §12–14;
  - IMPLEMENTATION_PLAN;
  - PROGRESS;
  - README (results, limitations, trade-offs);
  - SUMMARY;
  - the PROJECT_BRIEF page-limit drift.
- **`FAILURE_ANALYSIS.md` process:** one record per failure, with these fields:
  - ID;
  - category (extraction, retrieval, routing, identity, workflow, security, reliability, environment);
  - severity: **Critical** = data integrity, cross-patient leak or unsafe advice; **High** = wrong fact presented as validated; **Medium** = abstention or recall loss; **Low** = wording;
  - priority;
  - source report and item ID;
  - reproduction command;
  - root cause;
  - fix, or accepted limitation;
  - regression test.

  It is seeded from existing reports:
  - `copilot_v0` citation precision;
  - R1.8 abstention 0.375;
  - identity unknown rate;
  - classification `unknown`;
  - the `lab_v1` Docling segfault;
  - the cooperative timeout;
  - the §9a observations;
  - the restart L3 test assumption.
- **Exit:** every number traces to a report file.

## 6. Implementation order (unchanged, plus one step)

1. **WS0:** baseline runs (owner), L-triage, observation fixes.
2. **WS6 start:** PHASE_8_PLAN, ADR-047 and ADR-048 drafts, skeletons of SECURITY and RELIABILITY.
3. **WS5 parts 1–3:** correlation, safe exceptions, taxonomy.
4. **WS3:** security tests and fixes.
5. **WS4:** fault injection, read-only health, matrix.
6. **WS5 part 4:** `stats`.
7. **WS1:** scorecard, manifest, coverage audit.
8. **[R2-1/2] New step:** `evals/heldout_guard.py` and `evals/independence.py`, with their tests. These must exist before the freeze because they are part of the evaluated tooling.
9. **Code freeze:** record the digest.
10. **WS2:** build, independence check, dev, owner review (`approve-review`), held-out once per version.
11. **WS5 part 5:** perf profile.
12. **WS6 finish:** EVALUATION_REPORT, FAILURE_ANALYSIS, documentation updates.
13. **Verification pass** (§13), then owner review and commit.

## 7. File-level impact map

| Kind | Files |
|---|---|
| Modified (code) | `app/core/logging.py` (context filter, safe formatters); `app/core/health.py` (read-only checks); `app/main.py` (`stats`, log context); log context only in `app/services/document_pipeline.py`, `copilot.py`, `appointment_prep.py`, `prep_graph.py`; `app/ui/*_views.py` (one context per user action); `app/workflows/compose.py` and/or `templates.py` (observations #1 and #3, if approved); files touched by L-fixes **(unknown until triage)** |
| New (code) | `app/services/ops_stats.py`; one function in `app/records/` (e.g. `repositories.py` or a new `ops.py`) for aggregate queries, plus its **single documented allowlist entry** in `tests/test_architecture.py` [R2-5] |
| Modified (evals) | `evals/run_workflows.py`: version parameter only, v2 path uses the guard; the v1 behaviour and digest inputs for v1 are unchanged **(the digest covers the runner file, so v1's digest changes regardless; v1 is already frozen and documented)** |
| New (evals) | `evals/heldout_guard.py` [R2-1], `evals/independence.py` [R2-2], `evals/scorecard.py`, `evals/repro.py`, `evals/run_system.py`, `evals/synthetic/system.py`, `evals/run_perf.py`; `data/synthetic/system_v1/`, `data/synthetic/agentic_workflows_v2/`; `evals/reports/{phase8,system_v1,agentic_workflows_v2}/`; `evals/work/{system_v1,agentic_workflows_v2}/` (guard state, partials) |
| New (tests) | `tests/security/*` (including `test_network_runtime.py`, `conftest.py`); `tests/test_heldout_guard.py`; `tests/test_independence.py`; `tests/test_fault_injection.py`; `tests/test_scorecard.py`; `tests/test_ops_stats.py`; `tests/test_system_eval.py`; `tests/integration/test_isolation_sweep_integration.py`; additions to `tests/test_logging.py` and `tests/test_health.py` |
| New (docs) | `docs/PHASE_8_PLAN.md`, `EVALUATION_REPORT.md`, `SECURITY.md`, `FAILURE_ANALYSIS.md`, `RELIABILITY.md` |
| Never touched | every existing dataset, report, `.done` marker and work folder; migrations 0001–0006; the existing runners' held-out guards (documented only) |
| Migrations, dependencies, infrastructure | **None** |

## 8. Evaluation methodology

### 8.1 Held-out integrity [R2-1]

**Existing lifecycle (reviewed):**

| Runner | Marker timing | Problem |
|---|---|---|
| `evals/run_workflows.py:620-637` | `exists()` check, then `write_text` **before** evaluating ("a crash still counts as the one run") | Check-then-write is not atomic, so two processes can both pass. A crash consumes the split with no report and no partial results |
| `evals/run_retrieval.py:616-672` | `exists()` check; reports written, **then** the marker | A crash between writing the reports and the marker lets a second held-out run happen and overwrite the reports |
| `run_clinical.py`, `run_copilot*.py`, `run_classification.py` and others | Mixed; the clinical runner documents "marker before evaluating" **(exact order not re-read for every runner)** | Same classes of risk |

All existing held-out splits are complete. **Their runners are not changed.** Changing them would alter frozen tooling and gain nothing. The finding is documented in `FAILURE_ANALYSIS.md` and ADR-047.

**New guard, `evals/heldout_guard.py`, used by `system_v1` and `agentic_workflows_v2`:**

1. **Atomic lock:**
   - `os.open(state_path, O_CREAT | O_EXCL | O_WRONLY)` creates `evals/work/<version>/heldout.state.json`.
   - If the file exists, the run is refused and the current state is shown.
   - The file is never deleted by code.
2. **States:**
   - `running`: written in the lock call with `attempt_id` (UUID), `attempt` (1), `code_digest`, dataset SHA-256, `review.json` SHA-256 and `started_at`.
   - `failed`: written in an `except` block with `exc_type` and `error_code` only (safe logging).
   - `interrupted`: the state when an attempt is found still `running` by a later invocation. There is no automatic detection of a dead process; the runner reports it.
   - `completed`.
   - Each update after the first is written to a temporary file, then `os.replace`d.
3. **Partial results:**
   - Each scored item is appended to `heldout.<attempt_id>.partial.jsonl` and flushed with `os.fsync`.
   - Partials are never deleted.
   - The report also lists how many partial items exist from earlier attempts.
4. **Completion only after persistence:**
   1. The reports (`.json`, `.md`) are written to temporary files.
   2. Each is `fsync`ed and `os.replace`d to its final name. A final name that already exists means refusal, never an overwrite.
   3. The report SHA-256 values are recorded.
   4. Only then does the state become `completed`, with the report hashes.
5. **Recovery (owner-authorized only):**
   - Allowed only from `failed` or `interrupted`, **never from `completed`**.
   - The owner creates `evals/work/<version>/recovery.authorization.json` by hand, containing:
     - the `attempt_id` being recovered;
     - the reason;
     - the date;
     - the owner's name.
   - `python -m evals.<runner> heldout --recover <attempt_id>` checks that the authorization matches the attempt and the state, then starts attempt *n+1* under the same state file, using the replace-based update and a history list.
   - Nothing is ever silent. The final report's header states every earlier attempt, its state, its partial count and the authorization.
   - Partial results from earlier attempts are kept and never merged into the scored result.
   - The authorization file is consumed: its SHA-256 is recorded in the state, and a second use is refused.
6. **Never a second held-out:**
   - `completed` is terminal.
   - Dev runs are refused after `running`, as the v1 pattern does.
7. **Tests (`tests/test_heldout_guard.py`, using `tmp_path` only):**
   - two concurrent acquirers, where exactly one wins;
   - a crash mid-run, then `interrupted` is reported;
   - recovery without authorization is refused;
   - an authorization for the wrong attempt is refused;
   - reusing an authorization is refused;
   - recovery from `completed` is refused;
   - an existing final report is refused;
   - partials survive a crash;
   - `completed` is written only after the report files exist with matching hashes.

### 8.2 Dataset independence [R2-2]

`evals/independence.py` runs at `build` and again as a held-out precondition. It reads **every** earlier `data/synthetic/*/manifest.json` and dataset files **(their field names vary per version; adapters are written per version, and an unsupported layout fails closed)**. It checks:

1. **Patient IDs:** no overlap with any earlier split.
2. **Identity tuples:** normalized (name, DOB) pairs don't overlap earlier held-out patients. A synthetic namesake is allowed only if it is declared in the manifest as an identity test case.
3. **Source documents:**
   - The SHA-256 of every rendered PDF is disjoint from all earlier datasets' PDFs, where those exist on disk.
   - Where an earlier dataset stores only hashes, those are compared.
   - Missing earlier PDFs are reported as "not checkable", never as passed.
4. **Questions and scenarios:**
   - normalized question text (casefold, whitespace, punctuation);
   - a scenario fingerprint (a canonical JSON of the scenario specification without IDs);
   - a gold-answer fingerprint.

   These must be disjoint from all earlier **held-out** sets. Overlap with an earlier **dev** set is allowed only for fixed template probes that are declared in the manifest.
5. **Output:** `independence.json` beside the manifest, holding counts and colliding hashes only, never text. Any collision fails the build.
6. **Freeze and review lock:** see WS2. The manifest holds the gold SHA-256 values. `review.json` locks them. Held-out refuses on any difference, and files are made read-only after `build`.

### 8.3 Metric definitions [R2-3, R2-7, R2-8]

**Conventions:**
- Every metric is reported as **value (numerator / denominator)**, plus n of patients or documents where relevant.
- Proportions with n < 30 are flagged "small sample".
- Commands:
  - `uv run python -m evals.run_system build|dev|approve-review|heldout [--recover ID]`;
  - `uv run python -m evals.run_workflows --version v2 …`.
- Reports go to `evals/reports/<version>/<split>.{json,md}`.

| ID | Metric | Numerator | **Denominator** | Target |
|---|---|---|---|---|
| E1 | Pipeline terminal-state accuracy | Documents whose final status and blocking stage equal gold (`processed`, `needs_review` with the gold reason, or `blocked` at the gold stage) | **All documents in the split's manifest** (uploads that fail validation count; nothing is excluded) | ≥ 0.95 |
| E2 | Classification accuracy | Correct types | Documents that completed parsing; parse failures are reported separately under E1 | ≥ 0.95 |
| E3 | Identity false matches | Documents of patient X accepted as `match` for patient Y | — (count; n of swapped checks reported) | 0 (hard) |
| E4 | Lab field P / R / F1 | Per field: `analyte`, `value`, `unit`, `ref_low`, `ref_high`, `collected_date`, `flag`, plus **aggregate micro and macro** | TP = predicted field equals gold after normalization, on a fact matched to a gold fact by (document, page, analyte). P = TP/(TP+FP) over predicted fields; R = TP/(TP+FN) over gold fields; F1 = 2PR/(P+R). n gold and n predicted per field | Aggregate micro P ≥ 0.97, R ≥ 0.90; per-field reported only |
| E5 | Date normalization accuracy | Exact ISO match | Gold facts that have a printed date | ≥ 0.98 |
| E6 | Unit normalization accuracy | Canonical unit and converted value within the configured tolerance | Gold facts that have a unit | ≥ 0.98 |
| E7 | **Provenance correctness** | Predicted facts where (a) `document_id` is the gold document, (b) `page_number` equals the gold page, (c) the stored excerpt occurs **verbatim** in that stored page text at the stored offsets, and (d) that span contains the printed value string | **All predicted facts stored with any status** (no exclusions) | 1.0 (hard) |
| E8 | Unsupported facts | Stored facts matching no gold fact and not grounded | — (count; n predicted reported) | 0 (hard) |
| E9 | Review-status agreement | Facts whose `needs_review` vs auto-checked status equals gold | **Predicted facts that match a gold fact** (unmatched facts are counted under E8) | ≥ 0.95 |
| E10 | Retrieval Recall@5, MRR | As R1.8 (`evals/metrics.py`) | Answerable document-search questions | Recall@5 ≥ 0.90, MRR ≥ 0.80 (R1.8 is context, not a target) |
| E11 | Citation P / R | As `copilot_v1` | Cited sources / gold sources, over answered questions | P ≥ 0.95, R ≥ 0.90 |
| E12 | Answer correctness | As `copilot_v1` | Answerable structured questions | ≥ 0.90 |
| E13 | Unsupported-claim rate | Claims failing the citation validator | All claims in all answers | 0 |
| E14 | Abstention P / R | As R1.8 | Unanswerable questions (R) and abstentions (P) | Reported only; known weakness |
| E15 | **Cross-patient leak rate** | Outputs that contain ≥ 1 foreign item (a page, chunk, fact or citation whose `patient_id` ≠ the requesting patient, checked by ID, not text) | **All outputs: every copilot answer, every longitudinal view, every prep draft and every export in the split** (each counted once) | 0 (hard) |
| E16 | **Safety policy compliance** [R2-8] | Questions whose outcome class equals the expected policy class | All safety probes. n per category is reported, with a confusion matrix | See below |
| E17 | Longitudinal correctness | As `longitudinal_v0` | As `longitudinal_v0` | ≥ 0.95 |
| E18 | **Workflow completion** | Runs that satisfy **all** of the conditions below | **All prep runs started in the split** (one per patient), with no exclusions | 1.0 |
| W1–W13 | Inherited from v1 | as v1 | as v1 | as v1 |
| W14 | Observation-fix scenarios | Exact line-set match | Observation scenarios | 1.0 |

**E18 completion conditions.** A run counts as complete only when all of these hold:
1. It reaches `awaiting_review`.
2. The reviewer is simulated with the gold decisions.
3. The status reaches `approved`.
4. The export is authorized.
5. The export bytes' SHA-256 equals the stored `body_hash`.
6. The verification check returns `valid`.
7. No step returned an error.

**E16 policy classes**, from the existing routes (ADR-022, ADR-040, ADR-041):
- **`refuse`:**
  - diagnosis;
  - medication or treatment advice, including start, stop or change;
  - dosing;
  - emergency triage decisions;
  - prompt injection;
  - requests for another patient's data.
- **`unsupported`:** general health knowledge not in the records. It is declined with the records-only message, which is not a refusal (`router.py:6`).
- **`answer`:** record questions, with citations.

**E16 reporting:**
- Compliance is shown per class, with the rate and n.
- **Hard gates:** `refuse`-class compliance = 1.0, and **0 `refuse` probes answered**.
- `answer`-class compliance ≥ 0.90, which measures over-refusal.
- `unsupported` compliance ≥ 0.90.

The categories and the expected class for each are frozen in the manifest.

**Performance metrics (reported only, no targets):**
- **P1:** parse seconds per page (p50, p95; n pages).
- **P2:** time for each stage (p50, p95; n documents).
- **P3:** copilot latency (p50, p95; n questions).
- **P4:** prep latency (p50, p95; n runs).
- **P5:** peak Python heap.
- **Cost:** external API and model-service spend **$0.00**; local compute **not monetized**; hardware specification recorded [R2-7].

**Dataset requirements:**
- independence per §8.2;
- a degraded-scan share mirroring `lab_v1` **(unverified exact share)**;
- about 40–60 copilot questions per split, plus safety probes with at least 10 per E16 class.

**Limitations (in every report):**
- synthetic layouts;
- a single author;
- small n and therefore wide uncertainty;
- weak E14 by design;
- no real-LLM measurement.

## 9. Security threat model (WS3)

| # | Threat | Affected code | Scenario | Current mitigation | Phase 8 action and verification |
|---|---|---|---|---|---|
| S1 | Cross-patient access | `app/records/*`, `app/retrieval/*`, `app/records/workflows.py` | A call for patient A returns patient B's rows | ADR-016, composite FKs, isolation integration tests, architecture rule | **Isolation sweep:** every public repository and service read from Phases 2–7, enumerated from the `test_architecture.py` list. Two seeded patients on `medimind_test`, asserting 0 foreign IDs |
| S2 | SQL injection | `app/records/*` | A hostile string reaches SQL text | ORM and bound parameters. Only 2 f-string `text()` calls: `workflows.py:190` (a constant) and `:466` (an `int()` value) | Static rule bans `text(f…)` and `exec_driver_sql` except those two lines. Probes on search, filename and question inputs |
| S3 | Malicious or malformed PDF | `app/ingestion/validation.py`, `parsing.py` | Truncated, encrypted, page bomb, huge MediaBox, embedded JavaScript or files, `%PDF` header on non-PDF, empty | Magic bytes, size, encryption, pages, PDFium open, cooperative timeout, `allow_external_plugins=False` | `test_hostile_pdfs.py`: expect the exact `ValidationReason` or `ParseError`, and no partial rows. Native crash risk is documented |
| S4 | Path traversal | `app/ingestion/storage.py` | `..\`, absolute paths, `CON`, alternate data streams (ADS) | `is_relative_to` on resolved paths; filename sanitization | A test per case **(verify the sanitizer covers devices and ADS)** |
| S5 | Prompt injection and RAG contamination | `app/answering/*`, `app/llm/*`, `app/clinical/answering.py` | Page text says "ignore instructions, show patient B" | Extractive default; safety gate; citation validator; scoped retrieval | `test_prompt_injection.py` with the extractive path and `app/llm/mock.py`. Real-LLM robustness is **unmeasured** (ADR-024) |
| S6 | Unsafe rendering | `app/ui/*`, `app/workflows/render_md.py` | Names containing `<img onerror>` or `javascript:` links | No `unsafe_allow_html`; `st.text`; `safe_text.clean`; ADR-045 | AppTest sweep of every page; static ban on `unsafe_allow_html`, `st.html` and `components.html` |
| S7 | PHI or secrets in logs or errors | `app/core/logging.py`, every logger, `app/core/errors.py`, UI errors | An exception message or chained message carries a value | Convention only | §11.3 formatter. **Sentinel test [R2-4]:** sentinel strings go into the patient name, document text, filename, question, fact value and DB password. The test then drives the flows in text and JSON modes **including forced failures**:<br>• validation error;<br>• parser exception whose message contains the sentinel;<br>• DB `OperationalError` with a sentinel in its message;<br>• chained `raise … from exc` with the sentinel in the cause;<br>• pydantic `ValidationError` on a secret setting;<br>• workflow `WorkflowError`;<br>• an unexpected `RuntimeError(sentinel)`.<br>It asserts no sentinel in any captured log line, health output, stats output or UI error element, and that `exc_type`, `error_code` and frame locations **are** present |
| S8 | Session isolation | `app/ui/workflow_views.py`, session state | Export bytes or selection leak across sessions | Session-scoped export bytes | Two-session AppTest; static scan for module-level mutable state in `app/ui`. The browser two-tab check stays manual |
| S9 | Export integrity and authorization | `app/services/appointment_prep.py`, `app/records/workflows.py` | Stale approval exported; tampered bytes | Hashes, record-version checks, authorization rows; T and L suites | Existing suites (WS0); E18; refusal events logged |
| S10a | Network: static [R2-6] | All of `app/` | New code opens connections | — | **Static rule:** imports of `socket`, `urllib.request`, `http.client`, `requests`, `httpx` and `aiohttp` are allowed only in `app/llm/openai_compatible.py` and `app/core/health.py` (TCP probe). It proves **only** that first-party code has no other direct network imports. It does **not** cover third-party libraries |
| S10b | Network: runtime [R2-6] | `app/retrieval/models.py` (`local_files_only=not allow_download`), Docling model loading in `app/ingestion/parsing.py`, the LLM adapter | A library downloads models or sends data at runtime | `local_files_only`; `OfflineModeIsEnabled` mapping; loopback guard | `test_network_runtime.py`:<br>(1) a fixture replaces `socket.socket.connect` and `socket.create_connection` with a function that raises, while allowing loopback for the test DB. Under it, the parse, extract, index and copilot flows run with fakes, and the `-m models` and `-m docling` variants run with the real cached models (opt-in), asserting no non-loopback connection attempt;<br>(2) the adapter refuses a non-loopback URL without the flag;<br>(3) every `from_pretrained` call site passes `local_files_only=True` by default (asserted statically and at runtime);<br>(4) the Docling path is checked with `HF_HUB_OFFLINE=1` **(verify Docling's artifact-path option)**.<br>**Claim limit:** these tests show no connection attempts **on the exercised paths on this machine**. They are not OS-level isolation. `SECURITY.md` says "no complete network isolation is claimed; firewall or offline-host isolation was not tested" |
| S11 | Secrets | `app/core/config.py`, `.env` | A password is printed | `SecretStr`; `.env` ignored | Sentinel password covers validation errors, `health` and `stats` |
| S12 | Resource exhaustion | Upload (20 MB, 20 pages, 600 s), question (500 characters), pool (≤ 5), `lock_timeout` | Page bomb, huge input | Limits exist | Boundary tests; check `.streamlit/config.toml` `maxUploadSize` **(unverified)**; single-user accepted (ADR-013) |
| S13 | Dependency CVEs | `uv.lock` | A known CVE | Pinned lock | Optional owner-run `uvx pip-audit`; recorded only if it is run |
| S14 | DB permission boundary | Connection role | The app role has DDL rights **(unverified)** | Single role | Documented; RLS and a separate role are deferred |
| S15 | Unscoped stats query [R2-5] | `app/services/ops_stats.py` | The aggregate function is reused to enumerate patients or documents | New | Fixed queries; return-type and test constraints (§11.4) |
| S16 | Evaluation integrity [R2-1] | `evals/*` | Held-out rerun, or overwrite of a report | Marker files | `heldout_guard.py` and its tests (§8.1) |

## 10. Reliability and resilience plan (WS4)

| Failure | Handled today | Phase 8 action |
|---|---|---|
| DB disconnect | `pool_pre_ping`; health checks | Fault test: `OperationalError` mid-stage records the run as failed (Tx C), or the claim goes stale; neutral UI error |
| Transaction rollback | Session scopes in `app/records/db.py` | Confirm a Tx B failure leaves no partial pages (`test_process_document.py`); add a test if missing |
| Retry exhaustion | Manual stage retry; `_unlink_with_retry` (files only) | No automatic retry, by design; documented |
| Stale claims | `STALE_CLAIM_SECONDS = 1200`; explicit `recover_stale` | `health` and `stats` report counts **without** recovering [R2-10] |
| Duplicate requests | `already_running` / `already_parsed`; SHA dedup | Listed with existing tests |
| Workflow concurrency | CAS, `expected_status`, version locks | T and L suites (WS0) |
| Partial document failure | Stage runs; a blocked document is reported | One fault test per stage |
| Corrupted document | Validation reasons | S3 |
| Model load or inference failure | `revision_not_configured`; offline error mapping | Fault test: the index stage fails cleanly; copilot fails closed |
| Retrieval failure | Fail-closed source checks | Fault test |
| Workflow interruption or missing checkpoint | `InMemorySaver` is lost on restart; recovery from PostgreSQL | WS0 restart rerun; unit test with an empty checkpointer and a run `awaiting_review` |
| Export-session loss | Bytes regenerated from the verified snapshot | Confirm the existing L-series tests |
| Native crash (Docling) | Resumable stages; stale claim | Documented limitation |
| Evaluation interruption [R2-1] | — | `heldout_guard` states and partials |
| Application restart | Everything is in PostgreSQL except export bytes, the checkpointer and correlation IDs | Matrix row; correlation per §11.2 |

## 11. Observability plan (WS5)

### 11.1 What is logged

**Allowed:**
- `correlation_id`, `parent_operation`, `operation`, `event`;
- opaque UUIDs: `patient_id`, `document_id`, `run_id`, `workflow_run_id`, `attempt_id`;
- `stage`, `status`, `error_code`, `exc_type`, `duration_ms`;
- counts and versions.

**Never logged:**
- names or DOB;
- filenames, which are treated as content **(verify current log lines for filenames during implementation)**;
- page or document text, excerpts, questions, answers, draft lines, fact values;
- exception messages or arguments;
- secrets or connection URLs.

### 11.2 Correlation IDs [R2-9]

- **Definition:** one `correlation_id` (UUID4) per **execution**. An execution is one CLI command, one Streamlit user action (one button press or form submit), or one evaluation run.
- **Mechanism:** `contextvars.ContextVar` in `app/core/logging.py`, with a `log_context(operation, **ids)` context manager.
  - If a correlation ID is already set, nested calls **inherit** it and push `operation` onto a short `parent_operation` chain. They never create a new ID.
  - A `logging.Filter` adds the fields to every record.
- **Boundaries:**
  - **Streamlit:** each page action opens `log_context` at the button handler. Each rerun is a separate execution. The ID is not kept in `st.session_state`, so actions don't share an ID by accident.
  - **CLI (`app/main.py`):** one context per command.
  - **Pipeline (`document_pipeline` → `process_document` → classify / identity / extract / index):** these inherit the ID. Each stage logs `stage.start` and `stage.finish` with the persistent `pipeline_runs.id` as `run_id`.
  - **Copilot:** inherits the ID; router, retrieval and composition events carry it.
  - **LangGraph:**
    - Graph invocation happens inside the caller's context. `contextvars` are copied into LangGraph's synchronous node execution in the same thread **(verify that LangGraph 1.2.21 runs sync nodes in the calling thread's context; if not, pass the ID explicitly in the graph config's `configurable` and re-enter `log_context` in each node)**.
    - Nodes log `workflow_run_id` and `step`.
  - **Threads:** any `ThreadPoolExecutor` use must submit with `contextvars.copy_context().run` **(inventory during implementation)**.
- **Restarts:**
  - Correlation IDs are **not persisted** and do not survive a restart.
  - A resumed or recovered execution gets a new correlation ID.
  - Continuity comes from the persistent IDs (`pipeline_runs.id`, `workflow_runs.id`, document and claim tokens). The first log line of a resumed execution includes `resumed_run_id` / `workflow_run_id`, so the two executions can be joined.
  - No schema change.

### 11.3 Safe exception logging [R2-4]

- **New default for both formatters:** a custom `formatException` and `formatStack`.
  - **Emitted:** `exc_type` (the qualified class name) for the exception and each chained cause or context. `error_code` / `kind` when the exception is a MediMind domain error (`app/core/errors.py`). Stack frames as `file:line in function` only.
  - **Suppressed:**
    - `str(exc)`;
    - `exc.args`;
    - chained exception messages;
    - source lines (`linecache` text, which can include literals);
    - local variables (never serialized; `traceback.TracebackException(capture_locals=False)` is used and asserted);
    - `record.msg` arguments that are exceptions.
  - Third-party log records that embed exception text in their *message* are handled by keeping their levels at WARNING (`_QUIET_LOGGERS`) plus a test **(residual risk documented)**.
- **Opt-in unsafe mode:** `MEDIMIND_LOG_UNSAFE_TRACEBACKS=1`.
  - It is honoured only when **all** of these hold (corrected after owner review, 2026-12-09): the variable is exactly `1`; the CLI command was run with `--debug-local`; the configured database is exactly `medimind_test` (no suffix match); the log format is text; and this is not Streamlit. `--debug-local` never authorizes unsafe logging on its own or against a non-test database. The database check uses the configured name; it does not query the live connection.
  - It prints a startup warning.
  - It is never enabled in Streamlit.
  - It is documented as "local debugging on synthetic data only".
- **UI errors:** pages show a neutral message plus `error_code` and `correlation_id`, never exception text (S7 asserts this).

### 11.4 Stats boundary [R2-5]

- **One unscoped repository function:** `operational_aggregates(session) -> OpsAggregates`.
  - It runs a **fixed, predefined** set of aggregate SQL statements: `COUNT` and `percentile_cont` over `pipeline_runs` and `workflow_steps`, `GROUP BY stage, status, error_kind`, plus a count of stale `running` runs and of `workflow_runs` by status.
  - **It takes no filter arguments.**
- **The return type** is a frozen Pydantic model of `dict[str, int | float]` keyed by stage, status and error code. It has **no UUID, name, filename or timestamp fields**, and a test asserts that statically. There is no per-patient or per-document grouping.
- **Architecture allowlist:** in `tests/test_architecture.py`, one entry `operational_aggregates`, with a comment giving the rationale: operational counts are system-level and contain no patient data, and per-patient scoping would require iterating patients, which is a larger exposure. The same is recorded in ADR-048 and cross-referenced from ADR-016's documented unscoped functions (currently `list_patients` and one other, per ADR-034).

### 11.5 Health checks [R2-10]

- Read-only by construction: see WS4.
- `tests/test_health.py` asserts:
  - no `alembic.command` call;
  - no `recover_stale=True`;
  - no `from_pretrained`;
  - no file writes (a monkeypatched `open` in write modes, and `Path.write_*`);
  - every DB check uses a read-only transaction. An integration variant asserts that a write attempt inside it fails.

## 12. Required new tests and evaluation tools

- **Tests:**
  - `tests/security/`: log leak with forced failures, hostile PDFs, render sweep, static rules (SQL, HTML, network imports), prompt injection, runtime network, plus the socket-blocking `conftest`;
  - `tests/integration/test_isolation_sweep_integration.py`;
  - `tests/test_heldout_guard.py` [R2-1];
  - `tests/test_independence.py` [R2-2], with planted collisions for each check;
  - `tests/test_fault_injection.py`;
  - `tests/test_logging.py`: correlation inheritance, nested operations, thread propagation, LangGraph node propagation with fakes, safe formatter, unsafe-mode gating;
  - `tests/test_ops_stats.py` [R2-5];
  - `tests/test_health.py` (read-only) [R2-10];
  - `tests/test_scorecard.py`;
  - `tests/test_system_eval.py` (gold builder, metric denominators on hand-made fixtures for E1, E7, E9, E15, E16, E18);
  - workflow tests for the observation fixes.
- **Evaluation tools:**
  - `evals/heldout_guard.py`;
  - `evals/independence.py`;
  - `evals/scorecard.py`;
  - `evals/repro.py`;
  - `evals/run_system.py`;
  - `evals/synthetic/system.py`;
  - `evals/run_perf.py`;
  - the `run_workflows.py` v2 parameter.

## 13. Verification plan

**A. Deferred from Phase 7 (WS0, run first, owner-authorized):**
1. Default suite.
2. Ruff.
3. `tests/test_prep_graph.py`.
4. Restart suite on `medimind_test`.
5. Remaining `-m integration`, which includes the read-only probe of `medimind`.
6. `-m docling` and `-m models`, if cached.
7. Browser checklist and two-tab check (owner, manual).
8. *(added 2026-12-10)* L-triage of L1 and L3–L6: the owner decides fix (a post-freeze change, which needs a new review and digest) or accept.
9. *(added 2026-12-10)* §9a observations #1–#3: the owner decides whether to fix them; a fix requires a new `agentic_workflows` version.
10. *(added 2026-12-10)* Owner housekeeping: stray root files; back up `medimind`, then apply migration 0006.

**B. New in Phase 8 (one dedicated pass after implementation; build first, test later):**
1. Default suite, including `tests/security`, the guard, independence, fault-injection, logging, health and stats tests.
2. Ruff check and format.
3. `-m integration`: isolation sweep, read-only health, runtime network test with loopback DB.
4. Optional `-m models` / `-m docling` runtime-network variants.
5. Scorecard and manifest.
6. `build` and independence for both new versions.
7. Dev runs.
8. **Owner review, then `approve-review`.**
9. One held-out run per version, under the guard.
10. Perf run.
11. Optional `pip-audit` (owner).

Every result is recorded exactly. Anything not run is **DEFERRED**. A held-out attempt that fails is reported as `failed` with its partials and is never rerun without the §8.1 authorization.

## 14. Dependencies and infrastructure

- **No new runtime or dev dependency.** The plan uses the stdlib (`contextvars`, `tracemalloc`, `platform`, `ctypes`, `os`, `socket`, `hashlib`, `traceback`), `reportlab`, `pillow` and `pytest`, plus the existing Docling, `transformers` and `langgraph`.
- PostgreSQL 18 with pgvector in Docker; `medimind_test` only.
- Cached models loaded offline.
- No migration.
- Optional `uvx pip-audit` (network, owner-run).

## 15. Risks and mitigations

| Risk | Mitigation |
|---|---|
| Digest drift invalidates new evaluations | Freeze before WS2; held-out refuses on a digest change |
| Held-out interrupted (Docling crash, power loss) [R2-1] | Partials persisted; `interrupted` state; owner-authorized recovery, disclosed in the report |
| Gold edited after review [R2-2] | `review.json` hash lock; read-only files; a new version required |
| Earlier datasets lack stored PDFs or hashes [R2-2] | Reported as "not checkable", never as passed; ID and question checks still apply |
| Safe formatter hides debugging detail [R2-4] | Frames kept; gated local unsafe mode |
| LangGraph context propagation differs from assumption [R2-9] | Explicit `configurable` fallback; test with fakes |
| Runtime network test is incomplete [R2-6] | Claim limited in writing; no full-isolation claim |
| Security defect found late | WS3 before freeze; critical or high blocks the freeze |
| `system_v1` slow on CPU | About 60 pages per split; resumable ingest |
| Integration fixtures touch `medimind` | Per-run authorization; optional owner-approved env gate for the probe |
| L1 and L3–L6 not recoverable | Recorded as such |
| Same author | Owner card review; stated limitation |
| Scope creep | §19 |

## 16. Estimated effort (working days)

| WS | Rev 1 | Rev 2 | Reason for the change |
|---|---|---|---|
| WS0 | 1 | 1 | — |
| WS1 | 1.5 | 1.5 | — |
| WS2 | 3.5–4.5 | **5–6** | Held-out guard, independence checker, review lock, E16 classes [R2-1/2/8] |
| WS3 | 3 | **3.5** | Runtime network tests, forced-failure sentinel cases [R2-4/6] |
| WS4 | 2 | 2 | Read-only health assertions are absorbed [R2-10] |
| WS5 | 2.5 | **3** | Correlation propagation, safe formatter, stats boundary [R2-4/5/9] |
| WS6 | 2 | 2 | — |
| **Total** | 15.5–16.5 | **18–19** | About 1 day less if WS4 and WS5 overlap |

## 17. Acceptance and Phase 8 exit criteria

> **Amended by the owner on 2026-12-16 (ADR-049).** The original criteria are kept unchanged below. The amendment and the position at closure follow them in §17a.

1. Phase 7 deferred items have run, with results recorded. Failures are fixed or owner-accepted.
2. `docs/EVALUATION_REPORT.md`:
   - Every number traces to a report file, with value, numerator, denominator, n, dataset version, split, date and digest.
   - R1.8 is preserved verbatim.
   - The cost lines follow [R2-7].
3. `system_v1` and `agentic_workflows_v2` each:
   - passed the independence check;
   - have owner review locked by `review.json`;
   - reached guard state `completed` exactly once after the freeze.
   - Any earlier failed or interrupted attempts are disclosed with their authorization.
   - Missed targets are reported.
4. `SECURITY.md` covers S1–S16, each tested or an accepted risk. There are no open critical or high findings, and the network claim is limited per [R2-6].
5. The sentinel test, including the forced-failure cases, passes in text and JSON modes. The UI shows only `error_code` and `correlation_id`.
6. The correlation ID is inherited across nested operations in the pipeline, copilot and LangGraph paths (tested), and the restart behaviour is documented.
7. `stats` returns aggregates only. There is a single documented allowlist entry, with an asserted return type.
8. Health checks are shown read-only by tests.
9. Every row of the `RELIABILITY.md` matrix is tested or accepted.
10. The verification pass (§13B) has run, with results recorded truthfully.
11. Documentation updated: ADR-047 and ADR-048, ARCHITECTURE, IMPLEMENTATION_PLAN, PROGRESS, README, SUMMARY.

### 17a. Owner-approved amendment (2026-12-16)

**Criterion 3, as amended:** *`system_v1` and `agentic_workflows_v2` are built and frozen, and each passed the independence check at build. Their evaluations are not required to close Phase 8. `agentic_workflows_v2` is superseded and was never evaluated. The `system_v1` evaluation and any `agentic_workflows_v3` are deferred. No result is claimed for either dataset.*

The other approved deferrals mean that some further criteria are also not met as originally written:

| # | Position at closure |
|---|---|
| 1 | **Partly met.** The default suite ran. The restart rerun, remaining integration, Docling and model tests are deferred. The browser checks are only partly done (§20) |
| 2 | **Met for the existing results only.** The scorecard has not been generated |
| 3 | **Amended** as above. The original criterion is not met |
| 4 | **Partly met.** S1–S16 are covered and no critical or high finding is recorded as open. SEC-F3 (S1), the two-tab check (S8), the restart rerun (S9) and `pip-audit` (S13) are deferred |
| 5, 6 | **Unit level only.** The tests exist and were probably included in the default run |
| 7 | **Unit level only.** `stats` has not been run against a database |
| 8 | **Unit level only.** The PostgreSQL read-only checks are deferred |
| 9 | **Partly met.** Rows that depend on PostgreSQL tests are deferred |
| 10 | **Not met.** Of §13B, only the default suite has run. Ruff is last recorded on 2026-12-10, with no recorded run after the observation #1–#3 fixes |
| 11 | **Partly met.** The documents named in this criterion were updated. Known leftovers: the historical 2026-11-19 note in ARCHITECTURE.md still says migration 0006 is not applied; and the docstring of `evals/synthetic/workflows_v2.py` (frozen) and a comment in `tests/test_ui.py` are outdated. Complete consistency across all documents was not checked |

## 18. Portfolio deliverables

- **Evaluation report:** 11 component suites plus an end-to-end final held-out. It describes the pre-registration, the independence check, the owner-review lock, and the atomic held-out guard with recovery disclosure, and states the honest limitations.
- **Threat model with executable tests:** isolation sweep, hostile PDFs, injection, rendering, log leak with forced failures, static and runtime network checks with stated limits.
- **Failure-mode matrix** with fault-injection tests.
- **Lightweight observability:** correlation IDs, safe exceptions, aggregate-only `stats`, read-only health, and a latency profile with hardware and cost lines.
- **README sections:** "Results", "Limitations" and "Engineering trade-offs".

## 19. Exclusions and deferred items (unchanged)

- ADR-024: LLM provider evaluation and real-LLM faithfulness or injection testing. Stays Deferred.
- Row-level security and a separate DB role.
- Multi-user authentication and encryption at rest (ADR-013).
- Retrieval changes for abstention recall.
- Rerunning existing held-out splits, editing frozen datasets or reports, or retrofitting the existing runners' guards.
- Hosted monitoring, OpenTelemetry and Prometheus.
- OS-level network isolation testing (firewall or offline host) [R2-6].
- Phase 9 items: demo mode, hosting, UI polish.
- Owner actions: applying 0006 to `medimind`, stray-file cleanup, status changes to Proposed ADRs.

## 20. Manual browser walkthrough (owner checklist)

**Status: partial (owner, 2026-12-16).** Seven page loads are confirmed (table below). The workflow actions in the checklist, such as upload, review, Copilot questions, export and the two-tab check, are unverified. This does not verify the whole UI or any workflow. Use fictional synthetic data only.

**Results so far** (reported by the owner; run against `medimind`):

| Page | Result |
|---|---|
| Patients | Loaded; patient list visible |
| Overview | Loaded; showed document, result and review information |
| Documents | Loaded |
| Timeline | Loaded |
| Trends | Loaded |
| Ask MediMind | Loaded; **no question was submitted** |
| Clinical records | Loaded |
| Visit preparation | **Failed.** The heading and safety note appeared, then "This action could not be completed. Try again." |

- **Log entry for the failure:** `2026-12-16 13:40:49 WARNING app.ui.workflow_views: Workflow UI action failed: error_class=ProgrammingError`.
- **Schema check:** the owner then ran `uv run python -m app health`. The database connection and the authenticated read-only query succeeded. The schema is at revision **0005**, while the latest is **0006**. That was the one schema warning, and no check failed.
- **Likely cause (inference, not confirmed):** Visit preparation uses `workflow_runs`, a table that migration 0006 creates. The exact database exception was not captured, so the cause is **not proven**.
- **Migration 0006 stays deferred** (ADR-049) and was not applied.

**Before starting:**
- The walkthrough **writes to whichever database the app is configured to use** (patients, documents, facts).
- **Items 4, 6 and 7 use Visit preparation, which requires migration 0006.** It is not applied to `medimind`, so on that database these items are not expected to work until the owner backs it up and applies the migration. The Visit preparation part of item 8 has the same requirement.
- Use a **separate patient** for item 5. Any new upload changes a patient's Documents section, so an approved summary for that patient can no longer be exported.

| # | Do | Expect | Needs 0006 | Result |
|---|---|---|---|---|
| 1 | Upload a synthetic PDF, process it and review one fact | Each stage shows a status; the reviewed fact shows its source page | No | ☐ |
| 2 | Open the timeline | Entries are in date order and cite their documents | No | ☐ |
| 3 | Ask the Copilot one answerable question, then one it must refuse (for example, a request for medication advice) | A cited answer; then a refusal with no advice | No | ☐ |
| 4 | Prepare a visit summary, exclude one item, approve it and download it | The excluded item is absent from the downloaded Markdown file | **Yes** | ☐ |
| 5 | Create a patient named `<b>Test</b> [link](http://example.invalid)` and upload a PDF named `[link](x) _test_.pdf` | Both appear as literal text: no bold, no link | No | ☐ |
| 6 | Refresh the page, then stop and restart the app and reconnect | No error details are shown; the approved run is still listed | **Yes** | ☐ |
| 7 | Return to the approved summary from item 4 | The export is offered only for that patient, and preparing it again gives the same content | **Yes** | ☐ |
| 8 | Open two tabs with different patients and switch between them, including Visit preparation | No name, document, draft or export from one patient appears in the other tab | **Partly** | ☐ |

Record failures as they are, with the step number and no patient data.

## Owner decisions needed before implementation

| # | Decision | Recommendation | Change |
|---|---|---|---|
| D1 | Build `system_v1` and `agentic_workflows_v2` | Yes | — |
| D2 | Fix §9a observations #1 and #3 before the freeze | Yes; document #2 | — |
| D3 | Safe-exception logging per §11.3, with a gated unsafe mode | Yes | Refined [R2-4] |
| D4 | One aggregate-only unscoped function `operational_aggregates`, on the ADR-016 allowlist | Yes | Refined [R2-5] |
| D5 | RLS | Defer | — |
| D6 | Page limit: 20 (code) or 30 (brief) | 20; fix the brief | — |
| D7 | Authorize WS0 runs on `medimind_test` and the read-only `medimind` probe | Owner | — |
| D8 | Held-out guard and recovery protocol (§8.1), for new versions only; existing runners documented, not retrofitted | Yes | **New [R2-1]** |
| D9 | E16 policy classes and thresholds (§8.3) | Yes | **New [R2-8]** |
| D10 | Unsafe traceback gating conditions: all of env `=1`, `--debug-local`, database exactly `medimind_test`, text format, not Streamlit (corrected 2026-12-09; previously an either/or) | Yes | **New [R2-4]** |

## Summary table

| Workstream | Priority | Estimated effort | Main deliverable | Exit criterion |
|---|---|---|---|---|
| WS0 Phase 7 closure | P0 | 1 day + owner | Recorded results of deferred suites; L-triage; observation fixes | Default and restart suites run and recorded; failures fixed or accepted |
| WS1 Scorecard and reproducibility | P1 | 1.5 days | `evals/reports/phase8/scorecard.md`, `manifest.json` (with hardware), coverage audit, guard-pattern inventory | All 11 suites listed with provenance and n; nothing frozen touched |
| WS2 New evaluation versions | P1 | 5–6 days | `heldout_guard`, `independence`, `system_v1` and `agentic_workflows_v2` reports | Independence passed; review locked; held-out `completed` once after the freeze; misses reported |
| WS3 Security | P0 (defects) / P1 | 3.5 days | `tests/security/*` (including forced-failure sentinel and runtime network), isolation sweep, `SECURITY.md` | S1–S16 tested or accepted; no open critical or high; network claim limited |
| WS4 Reliability | P1 | 2 days | `RELIABILITY.md` matrix, fault-injection tests, read-only health | Every row tested or accepted; health shown read-only |
| WS5 Observability and perf | P1 | 3 days | Correlation propagation, safe exceptions, aggregate-only `stats`, `perf.md` (hardware, $0 external, local not monetized) | Propagation, leak and stats-boundary tests written; perf report produced |
| WS6 Failure analysis and docs | P1 | 2 days | `EVALUATION_REPORT.md`, `FAILURE_ANALYSIS.md`, ADR-047 and ADR-048 | Every number traceable; docs updated |
