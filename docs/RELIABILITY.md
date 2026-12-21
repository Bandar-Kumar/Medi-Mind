# Reliability: failure modes, recovery boundaries and health (Phase 8, WS4)

> **Status (2026-12-16): built; tested at unit level and on PostgreSQL; not fully verified.** Phase 8 is closed with documented deferrals ([ADR-049](DECISIONS.md)).
> - **Default suite (2026-12-14):** 2,681 passed, 0 failed, 373 deselected. The unmarked WS4 tests were **probably included** (inferred from markers; no per-file counts).
> - **PostgreSQL integration suite (2026-12-16, Phase 9 Task A2):** passed in two separate runs, by Claude Code and by the owner, each with 307 passed, 0 failed and 1 skipped. **In Claude Code's run, restart recovery of workflow runs passed 12 of 12** at schema 0006. See *PostgreSQL integration run* below for its scope and limits.
> - ~~**Not run on the current code:** every `docling` and `models` test.~~ *Run on 2026-12-21 (Phase 9 Task A3):* 64 passed, 1 failed (a test false positive, since fixed in the test), 0 skipped. See *Docling and model run* below.
>
> The matrix below keeps its 2026-12-10 status labels; the legend says how to read them now.
>
> Tests from earlier phases are cited with their last *recorded* result where one exists; any code changed since then makes that result stale. The PostgreSQL integration tests were deferred at Phase 8 closure (ADR-049) and subsequently passed on 2026-12-16; other reruns are **DEFERRED**. Source of the plan: [PHASE_8_PLAN.md](PHASE_8_PLAN.md) §5 (WS4), §10 and §11.5.

## Principles

1. **PostgreSQL is the source of truth** for every persistent state: documents, runs, pages, facts, reviews, workflow runs, drafts and authorisations. Anything held only in memory (the LangGraph checkpointer, Streamlit session state, export bytes, correlation ids) can be lost and is rebuilt or regenerated from PostgreSQL.
2. **No automatic retry on errors.** A failed stage is attempted again only when the caller runs it again (ADR-036 A2). Nothing retries in the background.
3. **No automatic stale-claim recovery.** A parse claim older than `STALE_CLAIM_SECONDS` (1,200 s) is recovered only by an explicit `process_document(..., recover_stale=True)` (ADR-032). Health and (later) `stats` report counts; they never recover.
4. **No background loops.** Nothing in MediMind runs on a timer or in a worker thread between user actions.
5. **Fail closed.** A fault before an answer or draft is complete means no answer and no draft. A fixed error kind is shown, never a partial result presented as complete.
6. **Sanitized failures.** Errors are recorded and shown as fixed kinds and class names. No message text, data or path is recorded or shown (CLAUDE.md; SECURITY.md S7).

## Recovery boundaries

What recovers by itself, what needs an explicit action, and what never happens:

| Kind | Mechanism | Where | Bound |
|---|---|---|---|
| **In-call, automatic** | Connection health check on checkout (`pool_pre_ping`): a connection broken by a container restart is replaced before use | `app/records/db.py` | One check per checkout. A query that fails mid-flight is **not** retried |
| **In-call, automatic** | Consistent-snapshot reread: if a writer commits between the two record-version reads, or before the version lock, the evidence is read again | `app/services/appointment_prep.py` (`MAX_ATTEMPTS = 3`, shared budget) | 3 attempts, then `records_busy` or `version_changed`. Not a retry on errors; it only reacts to concurrent evidence changes |
| **In-call, automatic** | Removal of a temporary hard link on Windows | `app/ingestion/storage.py` (`_unlink_with_retry`) | Files only; never a database operation |
| **On access, automatic** | A workflow run left `running` longer than `STALE_RUNNING_SECONDS` (300 s) becomes `failed` with reason `interrupted` | `app/services/appointment_prep.py` (`fail_stale_running`), only when the **same patient** starts or acts on a preparation | Marks the run closed; **never resumes it**. Existing Phase 7 behaviour (D16), not added in Phase 8 |
| **On access, automatic** | A lost LangGraph checkpoint is rebuilt by reading the run from PostgreSQL | `app/services/prep_graph.py` (`enter`; ADR-046) | Reads only; the authoritative state is the database row |
| **Explicit (user)** | Run the pipeline again: each stage that failed is attempted once more | Documents page (whole pipeline); `python -m app index`, `classify`, `identity`, `extract` (single stages; there is no parse command) | One attempt per stage per call |
| **Explicit (owner)** | Recover a stale parse claim: `process_document(..., recover_stale=True)` marks the old run `abandoned` and claims the document | Python API only; **no UI or CLI entry point** (REL-F1) | The abandoned worker can never write afterwards (claim token check) |
| **Explicit (owner)** | Migrations, model downloads, `.env` changes, restarting Docker | `python -m app migrate`; ADR-035 download steps | Health only reports these; it never performs them |
| **Never** | Automatic retry of a database error; resuming an interrupted parse or workflow; background recovery; health-triggered writes | — | — |

## Failure-mode matrix

Status legend:
- **Tested (not run):** the label from 2026-12-10. A test exists. If it is a unit test, it was probably included in the passing default run of 2026-12-14; if it is an integration test, it was included in the passing integration run of 2026-12-16.
- **DEFERRED:** not run on the current code at Phase 8 closure. The unit part of a "rerun DEFERRED" label was probably covered by the 2026-12-14 default run; the integration part was deferred by owner decision at Phase 8 closure (ADR-049) and **subsequently passed on 2026-12-16** (Phase 9 Task A2).
- **Tested (recorded):** a run result is recorded in PROGRESS.md.
- **Accepted:** a documented limitation with no test.
- **Not built:** planned for a later Phase 8 step.

New WS4 tests are in `tests/test_fault_injection.py` (FI), `tests/test_health.py` (H) and `tests/integration/test_health_readonly_integration.py` (HI).

| # | Failure | Behaviour | Tests | Status |
|---|---|---|---|---|
| R1 | **Database disconnect or error** mid-operation | **Parse:** a failure at Tx A (claim) propagates; nothing was claimed, so nothing is parsed and nothing is recorded. At Tx B (pages) no pages are stored and Tx C records the run as `database_error`. If Tx C fails too, the original error is still re-raised and the claim goes stale (R4). **Pipeline:** the stage is reported `failed` with `database_error` and the other stages are still attempted. **Copilot:** fails closed (R10). **Preparation:** a raw error propagates and the run stays `running` until the on-access rule (R11). **UI:** fixed text plus `error_code` and a correlation reference (WS5). **Health:** unreachable is `warn`, other errors `fail` | **FI:** `test_r1_db_failure_at_the_claim_propagates_and_parses_nothing`, `test_r1_r2_db_failure_at_tx_b_is_recorded_and_a_manual_retry_reuses_the_outputs`, `test_r1_db_failure_at_tx_b_and_tx_c_keeps_the_original_and_leaves_the_claim_to_go_stale`, `test_r7_a_db_failure_in_one_stage_is_reported_and_retried_only_on_rerun` (all six stages), `test_r1_a_db_failure_in_a_fact_tool_fails_closed`, `test_r1_r11_a_db_failure_while_preparing_leaves_the_run_running_until_the_stale_rule`. **Existing:** `test_process_document.py::test_a_failing_tx_c_never_masks_the_original_exception`. **H:** unreachable and rejected cases for every DB check | Tested (not run) |
| R2 | **Transaction rollback** | `session_scope` rolls back on any error and always closes. Tx B inserts every page or none, in one transaction, after re-checking the claim under the row lock | **Existing:** `test_db.py::test_session_scope_rolls_back_and_reraises`, `test_session_scope_always_closes`; integration `test_repositories_integration.py::test_a_failure_after_inserting_pages_rolls_everything_back`. **FI:** `test_r1_r2_…` (no pages through the fake) | Tested (unit and integration rerun DEFERRED) |
| R3 | **Retry exhaustion** | No automatic retry on errors, by design (ADR-032, ADR-036 A2). The pipeline attempts each stage once per call. The only bounded loops are those in *Recovery boundaries*. The preparation loop ends in `records_busy` | **FI:** `test_r7_…` asserts one attempt per stage and a successful rerun. **Existing:** `test_appointment_prep_service.py::test_approval_retry_budget_is_shared_and_ends_in_records_busy`, `test_T30d_writer_between_v2_and_the_lock_is_retried`, `test_T1_concurrent_writer_at_the_lock_retries_and_then_decides` | Tested (not run); "no retry" **accepted by design** |
| R4 | **Stale parse claims** | A `running` parse run older than 1,200 s by the database clock is stale. While stale it keeps the document `blocked: already_running`; it does not block deletion. It is recovered only explicitly. **Health** reports the count (`stale_claims`, `warn` if any) and recovers nothing; **`stats`** reports the same count (`stale_parse_claims`, same `STALE_CLAIM_SECONDS` threshold) and prints "nothing was recovered". The evaluation runners never pass `recover_stale` either (system_v1 reports such a document as `blocked: already_running`) | **FI:** `test_r4_the_service_never_recovers_a_stale_claim_by_itself`, `test_r4_the_pipeline_never_asks_for_stale_recovery`. **H:** `test_stale_claims_are_a_warning_and_nothing_is_recovered` and the read-only tests below. **Existing integration:** `test_repositories_integration.py::test_claim_past_the_stale_boundary_needs_explicit_recovery`, `test_an_old_worker_cannot_write_after_its_claim_was_recovered`; `test_process_document_integration.py::test_stale_worker_is_recovered_explicitly_and_cannot_write_afterwards` | Tested (not run); **REL-F1** |
| R5 | **Duplicate requests** | Upload: SHA-256 deduplication per patient returns the existing record. Parse: `already_running` / `already_parsed`. Stages: `already_done` and never repeated. Preparation: one active run per patient (`run_active`) | **Existing:** `test_upload_document.py::test_duplicate_returns_the_existing_record_and_leaves_the_file_alone`; `test_document_pipeline.py::test_completed_stages_are_reported_already_done_and_not_repeated`; `test_prep_graph.py::test_concurrent_starts_create_one_run`, `test_a_second_active_run_is_refused` | Tested (unit and integration rerun DEFERRED) |
| R6 | **Workflow concurrency** | Compare-and-set status changes, `expected_status` on cancel, record-version locks with `lock_timeout` → `records_busy`, one decision per round | **Existing:** `test_prep_graph.py::test_two_tabs_deciding_at_once_one_wins`; `test_appointment_prep_service.py` T-series; integration `test_record_versions_integration.py` | Record-versions suite **48 passed, 1 skipped** (2026-12-16, schema 0006). Same result in the owner run of 2026-12-09, before the Phase 8 logging changes |
| R7 | **Partial document failure** | Each stage reports exactly one status. A failed stage never stops independent stages (classify and identity; index and extract). A failing document never stops the next one | **FI:** `test_r7_a_db_failure_in_one_stage_is_reported_and_retried_only_on_rerun` (parametrized over all six stages), `test_r7_a_failing_document_does_not_stop_the_next_one`. **Existing:** `test_document_pipeline.py` independence tests | Tested (not run) |
| R8 | **Corrupted document** | Upload validation reasons, including SEC-F1's page-size step. Before any parse or reuse the stored original is re-verified (path, containment, SHA-256, valid PDF, page count) | **Existing:** `test_ingestion_validation.py`; `test_process_document.py::test_changed_original_is_refused_before_parsing`, `test_original_is_verified_on_the_reuse_path_too`; `tests/security/test_hostile_pdfs.py`; `tests/test_page_size_validation.py` | Tested; **SEC-F1 tests not run (unverified)** |
| R9 | **Model load or inference failure** | No approved revision: `revision_not_configured`. Not cached: `model_not_available`; no download (`local_files_only`) and no library message kept. The **index stage fails cleanly** and extraction still completes. **Copilot** fails closed. **Health** `model_cache` checks only that the snapshot files exist | **FI:** `test_r9_a_missing_model_fails_only_the_index_stage`, `test_r9_without_an_approved_revision_the_embedder_refuses_with_a_fixed_kind`, `test_r9_r10_a_retrieval_failure_fails_closed`. **Existing:** `test_retrieval_logic.py::test_a_missing_cached_model_is_model_not_available`. **H:** `model_cache` tests | Tested (not run); **REL-F2** |
| R10 | **Retrieval failure** | A search or source-check error propagates out of `ask_copilot`: no answer object and no generation. A source that fails the check is withheld (`validation_failed`) | **FI:** `test_r9_r10_a_retrieval_failure_fails_closed`, `test_r10_a_db_failure_in_the_source_check_fails_closed`. **Existing:** `test_copilot_service.py::test_an_uncited_foreign_source_fails_closed_and_shows_nothing` | Tested (not run) |
| R11 | **Workflow interruption or missing checkpoint** | The checkpointer (`InMemorySaver`) is process-local. If it is lost, the run is rebuilt from PostgreSQL. A process killed mid-prepare leaves no draft and the run becomes `failed`/`interrupted`. A raw DB error mid-prepare leaves the run `running`, which blocks a new run (`run_active`) until the 300 s on-access rule closes it | **Existing:** `test_prep_graph.py::test_a_lost_checkpoint_is_rebuilt_from_the_database`, `test_a_crash_after_commit_is_never_replayed`, `test_a_database_exception_during_a_reload_never_pauses_the_graph`; integration `test_workflows_restart.py` R1–R11. **FI:** `test_r1_r11_…` | Restart suite **12 of 12 passed** (2026-12-16, schema 0006). The first run, in Phase 7, had 11 passed, 1 failed (wrong test assumption; L3 corrected); **REL-F3** |
| R12 | **Export-session loss** | Export bytes are never stored: they are regenerated from the verified snapshot. Tampered session bytes are deleted, not offered | **Existing:** `test_workflow_ui.py` L5, L6, L11, L12; `test_appointment_prep_service.py` L2, L4–L6, `test_export_bytes_are_snapshot_worded_and_never_stored` | Tested (Phase 7 unit results; current-code rerun DEFERRED) |
| R13 | **Native crash** (Docling segfault, process killed) | No Python handler runs and Tx C does not run. The claim stays `running`, becomes stale and needs explicit recovery (R4). Published outputs are write-once and are reused after recovery | **Existing:** `test_process_document.py::test_system_exit_and_generator_exit_skip_tx_c` (the Python-level analogue only) | **Accepted:** a real native crash is not tested (ADR-028) |
| R14 | **Evaluation interruption** | `evals/heldout_guard.py` (ADR-047): the lock file is created atomically; a crash leaves the state `running`, which a later invocation reports as "running or interrupted" and **never relabels by itself**; an exception records `failed` with the exception class and error code only; partial results are appended and fsynced per item and never deleted or merged; recovery starts attempt n+1 only with the owner's single-use `recovery.authorization.json`, never from `completed`. Used by `evals/run_system.py` and `evals/run_workflows_v2.py`; the earlier runners are unchanged | **new** `tests/test_heldout_guard.py` (8-thread acquire race, crash not relabelled, failure without message, partials survive, every refused recovery, authorized recovery, authorization reuse, report-exists refusal, `completed` only after hashes match, stale-attempt updates refused) | Tested (not run) |
| R15 | **Application restart** | Everything persistent is in PostgreSQL. Lost: the checkpointer (rebuilt, R11), export bytes (regenerated, R12), Streamlit session state (re-selected) and correlation ids (new ones per rerun; §11.2) | R11, R12 tests; restart suite | Restart suite **passed** (2026-12-16) for workflow runs and export authorisations; a Streamlit or PostgreSQL restart was **not tested** |
| R16 | **Health checks under fault** | Read-only by construction (below). Database down: DB checks `warn` and skipped, fast (TCP check first). Login rejected or other DB error: `fail` with a sanitized message | **H:** existing database checks plus the new stale-claim, model-cache and read-only tests; **HI** | Tested (not run) |

## Health checks (read-only)

`uv run python -m app health` runs these checks. Exit codes: `0` ok or warnings only, `1` any `fail`.

| Check | Reads | `ok` | `warn` | `fail` |
|---|---|---|---|---|
| `python_version`, `configuration`, `env_file`, `data_dir`, `synthetic_data` | Interpreter, settings, file existence | As before | As before | As before |
| `database_tcp` | One TCP connect (≤ 1 s), no data sent | Port open | Port closed | — |
| `database_password` | Whether the setting is present (value never shown) | Set | Missing | — |
| `database_connection` | `SELECT current_user, …` on a read-only connection | Logged in | No password, or unreachable | Rejected login, other DB error |
| `database_schema` | `alembic_version` (read-only); head read from the migration files | At head | No password, unreachable, not migrated, behind | Revision unknown to the code, other DB error |
| **`stale_claims`** (new) | `SELECT count(*)` of `running` parse runs older than 1,200 s (database clock) | None | Some (nothing recovered); no password, unreachable or not migrated (skipped) | Other DB error |
| **`model_cache`** (new) | Stats files in the Hugging Face cache at `models--<org>--<name>/snapshots/<revision>/`: `config.json`, `tokenizer_config.json` and `model.safetensors` or `pytorch_model.bin` | Every configured model cached (an unset reranker is optional) | No embedding revision; a configured model missing or incomplete; cache location unknown | — |

**Read-only guarantees** (PHASE_8_PLAN R2-10) and the tests that enforce them:

| Guarantee | How | Test |
|---|---|---|
| Only `SELECT`, on read-only connections | Every DB check uses `create_db_engine(pooled=False, read_only=True)`, so every transaction is read-only (`default_transaction_read_only=on`). The stale-claim probe also opens with `SET TRANSACTION READ ONLY` and always rolls back | H: `test_every_database_check_uses_read_only_connections_and_only_selects`, `test_the_stale_claim_probe_opens_read_only_and_rolls_back` |
| A write inside the health transaction fails | PostgreSQL refuses it with SQLSTATE 25006 | HI: `test_a_write_inside_the_health_transaction_is_refused` (`medimind_test` only) |
| Database state unchanged | — | HI: `test_the_database_checks_change_nothing` (`alembic_version` and `pipeline_runs` counts before and after) |
| No migration, recovery or retry | No Alembic `command` call, no `run_upgrade`, no claim or stale-run function, no sleep | H: `test_health_never_migrates_recovers_or_loads_a_model` (runtime) and `test_health_source_never_names_a_writing_or_recovering_call` (AST, both health modules) |
| No model load or download | The cache path comes from `huggingface_hub.constants`, which resolves paths only. Verified offline on 2026-12-10 with an empty `HF_HOME`: no directory was created and neither `torch` nor `transformers` was imported. No `from_pretrained` or download call | H: `test_health_never_migrates_recovers_or_loads_a_model` (`transformers` and `torch` replaced by stand-ins that fail on use) |
| No file writes | Stat calls only | H: `test_health_writes_no_file` (write-mode `open`, `Path.write_*`, `mkdir`, `unlink` and the `os` equivalents fail on use; Python's bytecode cache is disabled for the call) |

Where the stale count lives: `app/records/health.py`. It is a system-level probe like `migrations.schema_status`, returns one integer and no identifiers, and is imported through a named entry in the `tests/test_architecture.py` records allowlist. It is **not** a repository function and does not use the single `operational_aggregates` allowlist entry reserved for `stats` (WS5 part 4); see owner decision O1 (**approved 2026-12-10:** `stale_parse_claim_count` stays in `app/records/health.py`).

## PostgreSQL integration run (2026-12-16, Phase 9 Task A2)

The corrected suite passed in two separate runs:

| | Claude Code's run | Owner's independent run |
|---|---|---|
| Shell | Git Bash on Windows 11 | Windows CMD |
| Passed | 307 | 307 |
| Failed | 0 | 0 |
| Skipped | 1 | 1 |
| Deselected | 2,746 | 2,746 |
| Duration | 331.41 s (5:31) | 314.79 s (5:14) |
| Environment variables | Recorded below | Not recorded |

The skipped test in Claude Code's run is `test_T10_F_fallback_body_keeps_every_invariant`. It is needed only if T10 fails, and T10 passed.

**Claude Code's run** (16:28 to 16:33 IST), with the application code at `4cfe0b2` and two corrected test files (see *First run* below). Exact command; only the temporary folder's path is shortened:

```
uv run --no-sync --offline pytest -m "integration and not docling" -v -p no:cacheprovider --junitxml="<temporary folder>\a2r2.xml"
```

| Setting | Value |
|---|---|
| `HF_HUB_OFFLINE` | `1` (no model downloads) |
| `PYTHONDONTWRITEBYTECODE` | `1` (no bytecode files) |
| `MEDIMIND_*` and `PG*` variables | None set; connection settings came from `.env` |
| Target | `medimind_test` on `127.0.0.1:5432`, checked read-only immediately before the run |
| Versions | Python 3.12.14, pytest 9.2.0, PostgreSQL 18.7 |

**Owner's independent run.** Exact command:

```
uv run pytest -m "integration and not docling"
```

Its environment variables were not recorded. The settings above describe Claude Code's run only.

**Verified in detail in Claude Code's run, at schema 0006:**
- **Restart recovery: 12 of 12** (`test_workflows_restart.py`). A child process is killed during preparation, approval or export authorisation, and a fresh process continues from PostgreSQL. The suite also covers changes and competing decisions while a run awaits review.
- **SEC-F3 patient isolation: 12 of 12** (`test_isolation_sweep_integration.py`; SECURITY.md).
- **Read-only health and statistics checks: 4 of 4** (`test_health_readonly_integration.py`).
- **`medimind` unchanged:** read-only snapshots before and after had the same revision (0005), structure, row counts and content checksums.

**First run the same day** (Claude Code, before the corrections): 239 passed, 68 failed, 1 skipped. Three tests still expected 0005 to be the newest migration, and one of them left the schema at 0005, so 65 later tests failed. Only `test_migrations_integration.py` and `test_clinical_integration.py` were corrected; no application code changed. The migration tests and the clinical downgrade test now restore the newest schema afterwards.

**Not verified:**
- **Schema restoration failure:** the new step that stops the run when the schema cannot be restored was not triggered in Claude Code's run. Only its normal path is proven.
- **Leftover test patient:** the first run left one fictional patient in `medimind_test`. Claude Code's corrected run left none, but the original cause is unknown.
- **Migration 0006 downgrade refusal:** no dedicated test checks that 0006 refuses to downgrade while workflow records exist. The tested refusal is that of 0005, with clinical data present.
- **Other restarts:** restarting Streamlit, the PostgreSQL container or the computer was not tested.

## Docling and model run (2026-12-21, Phase 9 Task A3)

Claude Code ran this offline on the current code (`4cfe0b2` plus the uncommitted test changes), with the owner's authorization. Evidence is kept outside the repository, in `C:\MediMind-evidence\phase9\a3\`. It is raw pytest output, not redacted, and stays private.

```
uv run --no-sync --offline pytest -m "docling or models" -v -p no:cacheprovider --junitxml=<evidence>\a3.xml
```

| | Result |
|---|---|
| Settings | `HF_HUB_OFFLINE=1`, `TRANSFORMERS_OFFLINE=1`, and uv's `--no-sync --offline`. Other environment variables were not recorded |
| Collected | 65 (in 5 files; list kept before the run) |
| Original run | **64 passed, 1 failed, 0 skipped, 0 errors** (116.59 s) |
| Database-dependent Docling tests | 3 of 3 passed on `medimind_test` |
| Model downloads | None: the Hugging Face cache and the RapidOCR model files had the same file counts and byte totals before and after |
| Git status | Unchanged during the run |

**The failure, and its correction.**
- `test_stored_original_is_unchanged_and_logs_hold_no_content` checks that the synthetic lab value `13.5` never appears in the logs. It failed because Docling's DEBUG profiling lines contain epoch timestamps such as `end=1797844413.507`, and those include `13.5` as a substring. No log line contained document content.
- The test now matches the value as a whole number, with the pattern `(?<![\d.])13\.50*(?!\d)`. Its other checks are unchanged. The change is test-only, in `tests/docling/test_docling_parser.py`.
- Ruff and the format check passed. The corrected test passed when rerun alone: 1 passed, 4 warnings, exit code 0. The full selection was not rerun.
- The original run is therefore recorded as 64 of 65, not 65 of 65.

**Unresolved observation: a Windows access-violation report.**
- During `test_real_documents_are_parsed_into_exact_page_rows[scanned]`, Python's crash reporter (`faulthandler`, enabled by pytest) printed "Windows fatal exception: access violation" with thread stacks once.
- The process did not crash: the same test passed, the remaining tests ran, and pytest finished normally and wrote its report.
- The dump marks no current thread, which suggests a native worker thread raised the exception and its library handled it. **Its cause is unknown.**

## Findings

| ID | Severity | Finding | Status |
|---|---|---|---|
| REL-F1 | Low (single user) | A stale parse claim can be recovered only through the Python API (`process_document(..., recover_stale=True)`). No UI or CLI command offers it. Until then the document shows `blocked: already_running`. | **Open; documented.** Health now reports the count (`stale_claims`). An explicit, confirmed recovery command is **deferred to Phase 9** (O2, owner decision 2026-12-10); Phase 8 adds no recovery path |
| REL-F2 | Low (UX) | `model_not_available` has no entry in `app/ui/texts.py` `REASONS`, so the UI shows the neutral fallback "Reason code: model_not_available". Nothing leaks. | **Open; documented.** A one-line text addition needs owner approval (outside WS4 scope). Not changed at Phase 8 closure |
| REL-F3 | Low | A database error that is not a lock timeout, raised mid-prepare, leaves the workflow run `running`. A new preparation for that patient is refused (`run_active`) for up to 300 s, until the existing on-access rule closes the run as `interrupted`. | **Accepted as a documented Phase 8 limitation** (O3, owner decision 2026-12-10: keep the current behaviour). Pinned by test (`test_r1_r11_…`). Making it fail immediately would mean catching database errors in `start_preparation`; not done in Phase 8 |

## Owner decisions

| # | Decision | Recommendation | Owner decision (2026-12-10) |
|---|---|---|---|
| O1 | Keep the `stale_claims` count as a health probe in `app/records/health.py`, or fold it into `operational_aggregates` in WS5 part 4 | Kept as a health probe. **As built**, `operational_aggregates` computes the same count with its own query inside its single read-only transaction (same threshold constant) instead of calling the health probe, which would open a second connection | **Approved:** `stale_parse_claim_count` stays in `app/records/health.py`. The as-built `stats` query is unchanged |
| O2 | Add an explicit, confirmed stale-claim recovery command (REL-F1) | Defer to Phase 9; document the Python call for now | **Deferred to Phase 9.** REL-F1 stays open and documented |
| O3 | Record a raw DB error mid-prepare as `failed`/`db_error` immediately (REL-F3) | Keep the current behaviour; it is safe (no draft) and self-limiting | **Keep the current behaviour in Phase 8.** REL-F3 stays a documented limitation |

## Review findings decided at closure (owner, 2026-12-16; ADR-049)

- **L3, risk accepted:** LangGraph checkpoints are kept in memory and grow until the patient's workflow history is deleted or the process restarts. PostgreSQL stays authoritative, and a lost checkpoint is rebuilt from it (R11).
- **L1, deferred:** reading one run loads its full history (extra queries).

## Known limits

- **Third-party internals:** a library could keep a broken connection or print its own diagnostics. See SECURITY.md S7.
- **Model cache location:** the check uses `huggingface_hub`'s cache location (`HF_HOME`, `HF_HUB_CACHE`). The legacy `TRANSFORMERS_CACHE` variable is not honoured, so if it is set the check can disagree with what `transformers` loads.
- **"Cached" means present, not loadable:** the check proves that the snapshot files exist, not that they are intact. Corrupt weights still fail at first use with `model_not_available` or an inference error.
- **Stale threshold:** 1,200 s by the database clock. A healthy parse that runs longer than that is reported as stale (ADR-028: the cooperative timeout is 600 s).
- **Not simulated:** real database outages, real native crashes, disk-full and power loss. WS4 tests inject faults with fakes only, by instruction.
