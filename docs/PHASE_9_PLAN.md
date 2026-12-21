# MediMind Phase 9 plan: local demo, optional local LLM wording, final evaluation and portfolio

> **Planning document (Task 9.0, 2026-12-16).** It is based on reading the repository at `4cfe0b2`. No test, evaluation, benchmark, migration, database command, model download or `pip-audit` was run to write it. Points that could not be confirmed are marked **(unverified)**. Decisions are in [ADR-050](DECISIONS.md).

## 1. Status and authorization

- **Authorized and done:** Task 9.0, this documentation.
- **Authorized and run (2026-12-16):** both tasks were executed. For both, the acceptance evidence is incomplete (see each *Evidence limit*), so neither is recorded as meeting every acceptance criterion in §7.
  - **A1:** prove the database targets. **Execution completed; acceptance evidence incomplete.** The integration target was `medimind_test` on `127.0.0.1:5432`, checked read-only immediately before the A2 run.
    - **Evidence limit:** A1's execution is recorded as completed, but the written record does not establish every acceptance criterion in §7. It shows the `medimind_test` check above, and the read-only `medimind` snapshots taken during A2 (revision 0005, unchanged). It does not record the configured application database name, `medimind`'s host, or a live-name match for `medimind`.
  - **A2:** PostgreSQL integration suite, `-m "integration and not docling"`. **Execution completed successfully; acceptance evidence incomplete** (the `--collect-only` list, below). **Final result: 307 passed, 0 failed, 1 skipped**, in two separate runs: one by Claude Code, one by the owner. The skipped test is T10-F, which is needed only if T10 fails; T10 passed.
    - Within that run: SEC-F3 cross-patient isolation passed **12 of 12** (SEC-F3 closed), the restart suite **12 of 12**, and the read-only health and statistics checks **4 of 4**. `medimind` was unchanged (read-only snapshots before and after, revision 0005).
    - **Deviation from the task's "Files: none expected":** the first run had 239 passed, 68 failed and 1 skipped. Three tests still expected 0005 to be the newest migration, and one of them left `medimind_test` at 0005, which made 65 later tests fail. Two test files were corrected: `tests/integration/test_migrations_integration.py` and `test_clinical_integration.py`. No application code changed.
    - Details and limits: [RELIABILITY.md](RELIABILITY.md), *PostgreSQL integration run*, and [SECURITY.md](SECURITY.md).
    - **Evidence limit:** §7 asks for a `--collect-only -q` list of test names to be kept before the run. No record shows that this list was kept. The run used `-v` and wrote a JUnit XML file to a temporary folder. Whether that file still exists is not recorded, and no document lists the collected tests by name. The result counts above are unaffected.
- **Still not verified after A2:** the step that stops the run when the schema cannot be restored (only its normal path ran), the cause of a fictional patient left in `medimind_test` by the first run, a dedicated test that 0006 refuses to downgrade while workflow records exist, restarts of Streamlit, the PostgreSQL container or the computer, and every `docling` and `models` test. *The `docling` and `models` tests were run by A3 on 2026-12-21 (below).*
- **A3 (2026-12-21): complete, with a documented limitation.** Run by Claude Code, offline, with the owner's authorization. Details: §7 A3 and [RELIABILITY.md](RELIABILITY.md), *Docling and model run*.
  - **Original run:** 65 collected; **64 passed, 1 failed, 0 skipped, 0 errors**. All 3 database-dependent Docling tests passed. Cache sizes were unchanged, so no model was downloaded, and Git status was unchanged.
  - **The failure** was a substring false positive in the test: `13.5` appeared inside Docling profiling timestamps. Test-only fix in `tests/docling/test_docling_parser.py`; the corrected test passed when rerun alone. The original run is **not** 65 of 65.
  - **Limitation:** one Windows "access violation" report from the Python crash reporter, with no process crash; cause unknown.
- **Owner decision (2026-12-21): shortened route, batch execution.** Planned path: A4 → A5 → C1 (local-only slice plus the wording path) → B1–B4 → F1 → F2–F4 → E1 → E2 → F5 → F6 → phase gate. C2–C5 (local LLM evaluation), D1–D2 and E3–E6 are not planned, and the documents must say which results therefore do not exist. Tasks run in owner-approved batches instead of one at a time.
- **Batch 1 (2026-12-21): A4, A5 and C1 done.** Details in §7 (A4, A5, C1) and [SECURITY.md](SECURITY.md) (S13, S17). Default suite after the batch: **2,753 passed, 0 failed, 373 deselected**; Ruff check and format clean.
- **Batch 1 closed by the owner (2026-12-21):** all A5 acceptances confirmed.
- **Batch 2 (2026-12-21): B1–B3 done; B4 written, browser walkthrough not yet verified by the owner.** The owner authorized B1–B4 as one batch, without separate approvals for the three B3 steps. Details: §7 B1–B4 and [DEMO.md](DEMO.md).
- **Batch 2 closed by the owner (2026-12-21).**
- **Batch 3 (2026-12-21): F1–F4 done, with limits.** Screenshots were not taken, no file was removed, and the CI workflow has not run on GitHub. Details: §7 F1–F4.
- **Licence (2026-12-21):** MIT adopted by owner decision after F2 (`LICENSE`, ADR-051).
- **Licence and Batch 3 closed by the owner (2026-12-21).**
- **Batch 4 (2026-12-21): E1, E2, F5 and F6 done, with limits.** E1 froze an uncommitted working tree. F5's clean-clone trial and F6's video are owner actions. Details: §7 E1, E2, F5, F6, and the closure position in §10.
- **Final completion pass (2026-12-21):** F3 finished (the three review artifacts are kept, per the owner), and the fresh-clone trial was run (§7 F5): setup and read-only demo steps verified, seeding and the browser demo not run. The owner deferred the video.
- **Position: implementation complete; owner validation and publication remain.** Phase 9 is **not closed** (§10a).
- *Update (2026-12-21):* **Phase 9 gate approved by the owner (2026-12-21). Phase 9 is closed with documented deferrals.** Deferrals: C2–C5, D1–D2 and E3–E6 not planned (no results exist); SEC-F1 not checked on a real Docling run; migration 0006 not applied to `medimind`; fresh-clone seeding and computer restart not demonstrated; the video is optional and deferred. Not production-ready; not clinically validated (§10a).
- **Not authorized:** any further development.
- **One task at a time.** Each task is reviewed and closed by the owner before the next one starts. Workstreams never run concurrently. *Changed 2026-12-21 by the owner: tasks now run in approved batches, each reviewed before the next.*
- Approving a task does not approve the next one, or a repeat of the same one.
- Anything not run is recorded as DEFERRED, never as passed.

## 2. Objective

Make MediMind demonstrable on a local machine with synthetic data, find out whether a local LLM adds anything within strict limits, measure the final code once, and present the repository honestly.

Phase 9 adds no new clinical capability.

## 3. Position after Phase 8

**Implemented:** PDF ingestion with Docling, lab and clinical extraction with exact provenance, human review, timeline and trends, conflict display, the cited copilot, LangGraph visit preparation, health checks, safe logging and evaluation tooling.

| Area | Position |
|---|---|
| Default test suite | 2,681 passed, 0 failed, 373 deselected (2026-12-14). Unit level |
| PostgreSQL integration tests, including SEC-F3 and the restart suite | Not run on the current code. *Update 2026-12-16 (Task A2, see §1):* 307 passed, 0 failed, 1 skipped (`-m "integration and not docling"`), after a test-only fix to two files. SEC-F3 12 of 12, restart suite 12 of 12, read-only health and statistics checks 4 of 4 |
| Docling and model tests | Not run on the current code. *Update 2026-12-21 (Task A3, see §1):* 64 passed, 1 failed (test false positive, fixed in the test and rerun alone: passed), 0 skipped |
| `system_v1` | Frozen, never evaluated. There is no end-to-end accuracy result |
| Current workflow code | Not covered by any evaluation (FAILURE_ANALYSIS FA-11) |
| Performance profile, scorecard, `pip-audit` | Not run |
| Browser walkthrough | Partial. Visit preparation failed on `medimind`; the missing migration 0006 tables are the likely cause, not a proven one |

**Findings that shape this plan:**

| Finding | Where | Effect |
|---|---|---|
| Demo mode hides upload and filters patients. Nothing seeds demo data | `app/ui/views.py`, `app/services/library.py` | Workstream B |
| `python -m app migrate` upgrades whichever database the settings name | `app/main.py`, `app/records/migrations.py` | A missing setting would migrate `medimind` (§5.1) |
| The evaluation independence check refuses any unknown folder in `data/synthetic/` | `evals/independence.py` | Demo files must live elsewhere, or `system_v1` cannot run |
| One setting allows external LLM endpoints | `llm_allow_external` in `app/core/config.py` | Must become unavailable, not just off (§5.3) |
| The existing LLM path asks the model to write claims **and choose citations** | `app/answering/generate.py`, `context.py` | Not allowed in Phase 9. A new wording-only path is needed (§5.4) |
| An unusable LLM answer shows only a failure message | `app/services/copilot.py` | Labelled fallback (§5.4) |
| On Linux, `uv.lock` pulls CUDA packages for torch | `uv.lock` | Windows CI first |

## 4. Owner decisions

Recorded in ADR-050:

1. Local synthetic demo and recorded walkthrough. Public hosting is out of scope.
2. Each deferred verification is a separate, individually approved task.
3. Demo data lives only in `medimind_demo`.
4. The LLM is optional, local-only and off by default. The exact model is approved before installation.
5. External LLM providers are **unavailable** in Phase 9, enforced at runtime.
6. The LLM may only reword an answer that has already been assembled. It never affects citations, evidence, facts, numbers or dates.
7. If the LLM is unavailable or its text is rejected, the extractive answer is shown with a clear label. Rejected text is never shown.
8. Evaluations reopen only after a code freeze. Each held-out run needs its own approval.
9. MIT is considered only after a licence review.
10. Stray root files are inspected before any removal is proposed.
11. The six Proposed ADRs are reviewed individually (§12). Their statuses do not change here.

## 5. Mandatory safeguards

### 5.1 Databases

| Database | Use in Phase 9 |
|---|---|
| `medimind` | Never reset, migrated, seeded or otherwise modified without explicit approval. Migration 0006 stays deferred there |
| `medimind_test` | Integration tests and evaluations. **Its contents may be wiped** |
| `medimind_demo` | New. Demo data only |

**What the integration suite does:**
- `tests/integration/test_migrations_integration.py` downgrades `medimind_test` to `base`. **This destroys all data in it.**
- `tests/integration/test_clinical_integration.py` downgrades it to 0004.
- Other tests insert and delete fictional patients.
- Some tests read `medimind` to check that it did not change.

**Existing guards:** the target name is a constant in `tests/integration/_guards.py`. Destructive steps check `current_database()` and refuse if it is not `medimind_test`, or if it is also the configured application database.

**Limit of those guards:** the "application database unchanged" check compares the schema and the row counts of four tables (`patients`, `documents`, `pages`, `pipeline_runs`). Not every suite uses it. It is a safety net, not proof that nothing changed.

**Proof of target, required before any destructive or writing command:**
1. Show the effective host, port, user and database name from the settings. Never show the password.
2. Connect read-only and show `current_database()`, the server address and port, and the schema revision.
3. The host must be loopback, and the live name must equal the expected name exactly.
4. The owner sees this output before approving the command. If the terminal or `.env` changes, the proof is repeated.

**Prohibited in Phase 9 without separate approval:**
- `python -m app migrate` and bare `alembic` commands for demo work, because they follow the current settings and could reach `medimind`;
- `docker compose down -v`;
- any command that drops, truncates, downgrades or resets `medimind` or `medimind_demo`.

**Command register.** No command below is authorized.

| Task | Command | Target | Effect |
|---|---|---|---|
| A1 | Read-only proof of target | `medimind`, `medimind_test` | None |
| A2, E2 | `uv run pytest -m "integration and not docling"` | `medimind_test`; reads `medimind` | **Wipes `medimind_test`** |
| A3 | `uv run pytest -m docling` | `medimind_test` for the one test also marked `integration`; reads `medimind` | Writes fictional data, runs `upgrade head` |
| B3 | `docker compose exec db sh -c 'createdb -U "$POSTGRES_USER" medimind_demo'` | The PostgreSQL server | Creates an empty database |
| B3 | `uv run python -m evals.seed_demo check` (new) | `medimind_demo` | None; read-only |
| B3 | `uv run python -m evals.seed_demo migrate` (new) | `medimind_demo` | Creates the schema |
| B3 | `uv run python -m evals.seed_demo seed` (new) | `medimind_demo` | Loads demo data |
| B4, D2, F1, F6 | Streamlit in demo mode | `medimind_demo` | The user's actions |
| C4, C5, E3 | `uv run python -m evals.run_copilot_v2 …` (new) | `medimind_test` | Loads and reads evaluation data |
| D1 | One integration test of the recovery command | `medimind_test` | Writes fictional data |
| E4, E5 | `uv run python -m evals.run_system …` | `medimind_test` | Loads and reads evaluation data |
| E4 | `uv run python -m evals.run_perf` | `medimind_test` | Reads; runs visit preparations |

### 5.2 Demo

- Documents go through `upload_document` and `run_document_pipeline`. Extracted facts are **never inserted by hand**.
- Review decisions go through the existing review services.
- Generated PDFs stay in the git-ignored `data/demo/`, never in `data/synthetic/`.
- The seeder refuses any database not named exactly `medimind_demo`, any non-loopback host, and demo mode being off. It never resets or deletes. If demo patients already exist, it stops and says so.
- The LLM provider is `none`. The copilot must work without Ollama or any other model server.
- Nothing is described as working until it has been verified in B4. That includes Visit preparation and export.

### 5.3 LLM: no external transmission

External providers are **unavailable** in Phase 9. This is enforced in the running application, not only in an evaluation runner.

| Layer | Required behaviour |
|---|---|
| Settings | `MEDIMIND_LLM_ALLOW_EXTERNAL=true` is a configuration error. The application does not start with it |
| Provider | Refuses every non-loopback address unconditionally. There is no parameter that permits one. The check runs when the provider is created **and** before each call |
| Address | Only literal loopback IP addresses are accepted. `localhost` is refused, because a hosts-file entry can change what it means |
| Proxies | Requests ignore system and environment proxy settings. Python's default URL opener uses them, so a "local" request could otherwise leave through a proxy |
| Redirects | Never followed. A redirect is an error |
| Model | Only the exact approved local model. Some local servers can offer cloud-hosted models through the same local address, so a loopback check alone is not enough. C2 must establish how the chosen server disables this and how the application can confirm it **(unverified)** |
| Service | The copilot service refuses a non-local provider for every patient, synthetic or not |

- **Tests** must cover every layer, including attempts to bypass each one.
- **Runtime evidence:** the application's tests cannot see another process, so C3 also collects evidence about the model server itself. These are separate kinds of evidence:

  | Evidence | What it can show | What it cannot show |
  |---|---|---|
  | Smoke test with the network disconnected | The approved model answers without a network | Whether the server **tries** to connect, or what it would do when connected |
  | Observation of the server's connections while the network is connected (start, idle, answering, stop) | Connections and attempts seen by the chosen method in that period | Attempts the method misses, later behaviour, or what encrypted traffic contains |
  | Telemetry and update settings, from the vendor's documentation and the installed configuration | What is documented and how it is set | That the server obeys the setting |
  | Cloud-model functionality: whether it exists, is disabled, and is refused by the application | That the tested route to a cloud model is closed | That no other route exists |

- **Claim limit:** the tests show that the application refused the non-local routes they exercised. The observation shows only what its method saw while it ran. Neither one, nor the disconnected smoke test, is proof of complete network isolation (SECURITY.md).
- **Changing this** needs a new ADR and explicit approval.

### 5.4 LLM: wording only

**The order of work:**
1. The safety gate, router, retrieval and source checks run as they do today. A refused, unsupported or abstained question ends here and **never reaches the model**.
2. The extractive composer builds the full answer: claims, order, citations and status.
3. Code replaces every protected item in each claim with a numbered marker. Protected items are test names, values, comparators, units, dates, page numbers, file names, quoted text, differences, and labels such as "not verified", "corrected" or "identity not confirmed".
4. The model receives only the marked text and returns only reworded text, one item per claim.
5. Code checks that each claim has exactly the same markers, once each and in the same order, and contains no digits or other new protected items.
   It also runs the meaning checks below.
6. Code restores the protected items and attaches the original citations, order, kind and status.
7. The existing citation validator checks the result. It stays authoritative.
8. If any step fails, the **whole** rewording is discarded and the extractive answer is shown with a label.

**Consequences:**
- The model never returns a citation, an evidence reference or a status. Its output format has no field for them.
- The model never receives raw document text. Quoted text is a marker, which also limits prompt injection.
- The existing `LlmGenerator`, which lets a model choose citations, becomes unreachable from the application. The class stays in place, because the frozen `copilot_v0` runner and existing tests use it.
- The log records only a fixed reason code, never the rejected text.
- **Remaining risk:** reworded text could still change meaning without touching a marker, for example by adding "not" or "only". C1 adds deterministic checks for the meaning changes below and for prohibited wording. The owner's labelled sample in C5 covers what rules cannot.

**Marker preservation is not proof that the meaning is preserved.** It shows only that the protected items came back, once each and in order. Code therefore also compares the wording around the markers with the extractive claim:

| Check | Examples of listed terms | Change that must be rejected |
|---|---|---|
| Negation | not, no, never, without, denies | "no record of" becomes "a record of" |
| Certainty | may, possible, suspected, confirmed, unclear | "suspected" becomes "confirmed" |
| Qualification | only, at least, about, some, all, except | "at least" is dropped |
| Clinical direction | higher/lower, increased/decreased, started/stopped, before/after, positive/negative | "increased" becomes "decreased" |

- **Rule:** if a listed term is added, removed, replaced or moved to a different position relative to the markers, the rewording is rejected and the extractive answer is shown. A harmless synonym may also be rejected; that is the safe direction.
- **Limit:** the lists are finite. Unlisted words, sentence structure and implied meaning can still change a claim without being detected. Passing every check means "no listed change found", not "same meaning".
- **Still required:** human-labelled review (C5, and E3 if it runs). Passing the automatic checks cannot replace it. If the labels show changed meaning, or the review is not done, the LLM option is not recommended. No-go stays a valid outcome.

- **Expected benefit is limited.** Extractive answers are mostly protected items, so there may be little left to improve. The C3 and C5 decisions ask directly whether the result is worth having.

**Scope:** lab and document answers from the Phase 5 copilot. Clinical-records answers and visit preparation do not use the LLM.

### 5.5 Evaluation

- Every frozen dataset, gold file, manifest, hash, report and earlier runner stays unchanged.
- Dev and held-out data stay separate by patient. Held-out results are never used to change prompts, rules, thresholds or code.
- Each held-out run needs its own approval, a recorded owner review, and matching code and dataset digests.
  "Code digest" here means the combined identity defined in E1.
- A completed held-out run is never repeated. A failed attempt is disclosed, and recovery follows ADR-047.
- The digest `cd7c87fb…` stays marked stale. E1 records a **new** digest for the new freeze and does not replace the old record.
- `agentic_workflows_v2` is not run. `agentic_workflows_v3` stays deferred.

### 5.6 Repository

- No file is deleted, renamed or moved without approval of that specific change.
- Historical records and decisions are preserved. Corrections are added with a date.
- Only synthetic data appears in the repository, screenshots and video.
- The owner stages, commits and pushes, unless a task's approval says otherwise.

## 6. Task order and milestones

```
9.0 → A1 → A2 → A3 → A4 → A5 → B1 → B2 → B3 → B4 → F1
    → C1 → C2 → C3 → C4 → C5 → D1 → D2 → F2 → F3 → F4
    → E1 → E2 → E3 → E4 → E5 → E6 → F5 → F6
```

- **F2–F4 come before the freeze.** CI or licence work can require changes to tests, code or `pyproject.toml`, and that would invalidate the frozen digest.
- **If C3 is a no-go,** C4, C5 and E3 are skipped. The application keeps its extractive answers. This is a valid outcome.

| Milestone | Reached after | Meaning |
|---|---|---|
| M1 Known baseline | A5 | PostgreSQL and parsing results are recorded for the current code |
| M2 First presentable version | F1 | The demo, short README and screenshots exist |
| M3 LLM decision | C3 or C5 | No-go, or a dev comparison |
| M4 Code freeze | E1 | One source-code digest describes the presented code; each evaluation configuration has its own combined identity (E1) |
| M5 Final measurements | E6 | Results published, including missed targets |
| M6 Portfolio complete | F6 | Final README, case study and video |

## 7. Tasks

Each task needs the owner's approval before it starts. The **Authorization** line says what that approval has to cover. Reading each task's result and closing it is part of the task.

After each task, the documents it affects are updated. Changes to `SUMMARY.md` and `docs/PROGRESS.md` follow the owner's instruction for that task.

### Workstream A: Deferred baseline verification

#### A1. Prove the database targets
- **Objective and scope:** show which databases the settings and the integration suite would reach. Read-only.
- **Files:** none changed. Reads `app/core/config.py`, `app/records/db.py`, `tests/integration/conftest.py` and `_guards.py`.
- **Dependencies:** 9.0 closed; the database container is running.
- **Risks and safeguards:** printing a password. Only host, port, user, database name, server address and revision are shown.
- **Acceptance:** the configured application database is `medimind`, the destructive target is `medimind_test`, both are on loopback, and each live name matches.
- **Verification:** the read-only queries in §5.1, compared with the settings.
- **Authorization:** starting the container if it is stopped, and read-only connections to `medimind` and `medimind_test`.
- **Outcome (2026-12-16):** execution completed. Acceptance evidence is incomplete: the written record does not establish every acceptance criterion above (§1).

#### A2. PostgreSQL integration suite
- **Objective and scope:** run every integration test on the current code except those needing Docling. Includes the SEC-F3 isolation sweep, the restart suite, and the read-only `health` and `stats` checks.
- **Files:** none expected. Results update `docs/SECURITY.md` and `docs/RELIABILITY.md`.
- **Dependencies:** A1 proof, repeated immediately before the run.
- **Risks and safeguards:** **the run wipes `medimind_test`**. The owner confirms that nothing in it is needed. The guards in §5.1 apply.
- **Acceptance:** exact counts of passed, failed and skipped tests are recorded, with every skip explained. A failure is recorded, not hidden. The report lists the integration tests actually collected, by name, and confirms that both of these files were included, with the outcome of each of their tests:
  - SEC-F3: `tests/integration/test_isolation_sweep_integration.py`;
  - restart: `tests/integration/test_workflows_restart.py`.

  If either file is missing, or any of its tests is skipped, A2 is not accepted as covering it. Collection alone is not a result: the fixtures skip tests when the database is unreachable, so a run can finish without failures and verify nothing.
- **Verification:** `uv run pytest -m "integration and not docling"`. Record its output and the "unchanged" result for `medimind`. Immediately before it, run the same selection with `--collect-only -q` and keep the list of test names. Run the suite with `-v`, so that each outcome can be matched to that list.
- **Authorization:** Alembic upgrade and downgrade on `medimind_test`, the loss of its data, and read-only access to `medimind`.
- **Outcome (2026-12-16):** execution completed successfully: 307 passed, 0 failed, 1 skipped; both named files included (SEC-F3 12 of 12, restart 12 of 12). Acceptance evidence is incomplete: keeping the `--collect-only` list is not evidenced, and the collected tests are not listed by name in any document (§1).

#### A3. Docling and model tests
- **Objective and scope:** run the opt-in parser and retrieval-model tests offline.
- **Files:** none expected.
- **Dependencies:** A2 closed; models present in the local caches. Folders were seen for the Hugging Face models, but their completeness and the RapidOCR files are **(unverified)**.
- **Risks and safeguards:** RapidOCR can download missing files even when Hugging Face is offline, so its files are checked first. The run stops if anything is missing. One Docling test also writes to `medimind_test`, so the A1 proof is repeated.
- **Acceptance:** results recorded; no download occurs.
- **Verification:** with `HF_HUB_OFFLINE=1`, run `uv run pytest -m docling` and `uv run pytest -m models`. Compare the cache sizes before and after.
- **Authorization:** loading local models, and the database test on `medimind_test`.
- **Outcome (2026-12-21): complete, with a documented limitation.**
  - **Run:** one offline run of `-m "docling or models"` (`HF_HUB_OFFLINE=1`, `TRANSFORMERS_OFFLINE=1`), with a `--collect-only` list kept first. It replaced the two separate runs planned above, because the single selection covers both markers.
  - **Results:** 65 collected; 64 passed, 1 failed, 0 skipped, 0 errors. The 3 tests in `test_process_document_docling.py` ran on `medimind_test` and passed.
  - **No download:** Hugging Face cache (35 files, 756,229,501 bytes) and RapidOCR models (8 files, 63,987,838 bytes) were identical before and after. RapidOCR's model files were confirmed present before the run.
  - **Git status:** unchanged during the run.
  - **Deviation from "Files: none expected":** `test_stored_original_is_unchanged_and_logs_hold_no_content` failed because `13.5` matched inside Docling profiling timestamps (`end=1797844413.507`). The test now matches the value as a whole number. Ruff and the format check passed, and the test passed when rerun alone (1 passed, 4 warnings, exit 0). No application code changed. The full selection was not rerun.
  - **Open observation:** see [RELIABILITY.md](RELIABILITY.md), *Docling and model run*.

#### A4. Dependency audit
- **Objective and scope:** check locked dependencies for known vulnerabilities.
- **Files:** none. No dependency is upgraded in this task.
- **Dependencies:** A3 closed.
- **Risks and safeguards:** it uses the network and sends package names and versions to a vulnerability service. It sends no project data. `uvx` downloads the tool itself.
- **Acceptance:** the date, tool version and every finding are recorded, with each finding assessed for relevance.
- **Verification:** `uvx pip-audit` against the locked versions. The exact command is confirmed at approval.
- **Authorization:** network access and the tool download.
- **Outcome (2026-12-21):** done. `pip-audit` 2.10.1 audited 147 locked packages, exported with `uv export --frozen`.
  - **Findings:** 34 known vulnerabilities in two indirect packages: `filelock` 4.2.10 (30; fixed in 4.3.0) and `orjson` 3.13.0 (4; no fix published).
  - **Assessment:** both are low relevance for a single-user local app that never imports them directly. Details per package are in [SECURITY.md](SECURITY.md), *Dependency audit*.
  - **No dependency was upgraded.**

#### A5. Triage
- **Objective and scope:** fix or accept each problem found in A2–A4.
- **Files:** unknown until the results exist. Each fix is proposed with its exact files first.
- **Dependencies:** A2–A4 closed.
- **Risks and safeguards:** a fix that hides a real fault. A test is changed only when the test is shown to be wrong. No fix may alter a frozen dataset or report.
- **Acceptance:** every failure is fixed and re-verified, or accepted by the owner in writing.
- **Verification:** rerun the affected tests, then the default suite.
- **Authorization:** each fix separately. Any integration rerun needs a new approval.
- **Outcome (2026-12-21):** done. No code fix was needed beyond A3's test-only correction. Each open item is **accepted as a documented limitation, pending the owner's confirmation at the Batch 1 review**:
  - **A1, A2 evidence gaps:** recorded in §1; the result counts are unaffected.
  - **A2 untested paths:** the schema-restoration failure path; the cause of the leftover test patient; 0006's downgrade refusal with workflow records; restarts of Streamlit, the container or the computer.
  - **A3:** the Windows access-violation report (no crash; cause unknown). The full selection was not rerun after the test fix.
  - **A4:** the `filelock` and `orjson` advisories (no upgrade; a `filelock` 4.3.0 upgrade would be a separate approved task).

### Workstream B: Repeatable local synthetic demo

#### B1. Demo story and PDF generator
- **Objective and scope:** define two new fictional patients and generate about 12 documents (about 25 pages) from a fixed seed.

  | Element | Shows |
  |---|---|
  | Lab reports across several years | Timeline, trends, date comparison |
  | One scanned report | OCR warnings and review |
  | One ambiguous date | A result awaiting review |
  | Two prescriptions with a change | Document comparison |
  | Allergy records that disagree | A conflict that is shown, not resolved |
  | The same result in two documents | Duplicate linking |
  | One of B's documents filed under A | Identity mismatch, not indexed |
  | Separate records for patient B | Patient isolation |

- **Files:** new `evals/synthetic/demo.py`, new `tests/test_demo_dataset.py`. Reuses helpers from `evals/synthetic/clinical.py`, `extraction.py`, `generator.py` and `render.py` without changing them.
- **Dependencies:** A5 closed.
- **Risks and safeguards:** overlap with evaluation data. A test compares names, dates of birth and PDF hashes with every dataset, including `system_v1`. A missing dataset is reported as "not checkable", never as passed.
- **Acceptance:** two builds give identical bytes; there is no overlap; every page carries the synthetic disclaimer.
- **Verification:** unit tests without a database, and a visual check of the PDFs.
- **Authorization:** creating these two files and running their unit tests.

#### B2. Guarded setup and seeding command
- **Objective and scope:** one command with three steps: `check` (read-only), `migrate` and `seed`.
- **Files:** new `evals/seed_demo.py`, new `tests/test_seed_demo.py`. Reuses `run_upgrade`, `seed_reference`, `create_patient`, `upload_document`, `run_document_pipeline`, `app/services/review_fact.py` and `review_clinical.py`.
- **Dependencies:** B1 closed.
- **Risks and safeguards:** writing to the wrong database. Every step re-checks the conditions in §5.2 against the **live connection**, and the check runs again before the first write. There is no reset option.
- **Acceptance:** it refuses `medimind`, `medimind_test`, any other name, a remote host, demo mode being off, and an LLM provider other than `none`. It stops if demo patients already exist. An interrupted seed is reported clearly and never cleaned up automatically.
- **Verification:** unit tests with stand-ins for every refusal. No database is used in this task.
- **Authorization:** creating these two files and running their unit tests.

#### B3. Create, migrate and seed `medimind_demo`
- **Objective and scope:** the first real run of B2.
- **Files:** none tracked. Writes to `data/demo/` and `medimind_demo`.
- **Dependencies:** B2 closed; Docling, RapidOCR and the approved embedding model cached; model revisions set in the settings.
- **Risks and safeguards:** the demo settings (`MEDIMIND_DB_NAME`, `MEDIMIND_DEMO_MODE`, `MEDIMIND_DATA_DIR`, `MEDIMIND_LLM_PROVIDER`) are set for one terminal only, and `.env` is not edited. `check` must pass in that same terminal first. `python -m app migrate` is not used.
- **Acceptance:** every document reaches its planned state, including the planned review and mismatch states. An unexpected state is a finding; the data is never edited by hand to match.
- **Verification:** compare document, fact and conflict counts with the B1 story. Repeat the A1 proof for `medimind` and confirm that its revision has not changed.
- **Authorization:** three approvals in turn: create the database, migrate it, seed it.

#### B4. Walkthrough and isolation check
- **Objective and scope:** write the demo script, then have the owner follow it in a browser.
- **Files:** new `docs/DEMO.md`. Results are added there. The PHASE_8_PLAN §20 record stays as history.
- **Dependencies:** B3 closed.
- **Risks and safeguards:** claiming too much. Each step is marked unverified until the owner records a result. `check` passes before Streamlit starts.
- **Acceptance:** the owner records a result for:
  1. patient overview, timeline and trends;
  2. a document's facts with their source page, and one review decision;
  3. a cited copilot answer, an abstention and a refusal, with no model server running;
  4. the conflict, the duplicate and the mismatched document;
  5. **isolation:** with patient A selected, ask for B's results by name, and search for text found only in B's documents. No document, fact, citation or answer from B appears;
  6. two tabs with different patients;
  7. Visit preparation: prepare, exclude an item, approve and export;
  8. an application restart, after which the approved run is still listed.
- **Verification:** the owner's checklist. Isolation at database level is covered by A2, not by this manual check.
- **Authorization:** running the application against `medimind_demo`.
- **Outcome (2026-12-21, Batch 2):**
  - **B1 done.** `evals/synthetic/demo.py` builds `data/demo/demo_v1` (git-ignored): 2 fictional patients, 13 PDFs, 25 pages, seed 20261221. It reuses the `generator`, `extraction` and `clinical` helpers unchanged.
    - `tests/test_demo_dataset.py`: 10 tests, all passed. They cover identical bytes across two builds, the disclaimer on every page (for the scan, on its native source), the story elements, and refusal to overwrite a different build.
    - **Overlap check:** names, dates of birth and PDF hashes against all 14 datasets under `data/synthetic/`, `system_v1` included: **0 collisions**. Six datasets store no PDF hashes, so for them the hash comparison is reported as not checkable.
    - **Not done:** the visual check of the PDFs. Text was checked programmatically only.
  - **B2 done.** `evals/seed_demo.py` provides `check`, `migrate`, `seed`, and `setup`, which runs all three. `tests/test_seed_demo.py`: 25 tests with stand-ins, all passed. They cover every refusal, nothing being written when refused, the live-name check on both connections, reuse of the demo patients, and that error output hides driver details.
    - **Deviation (owner instruction "safe to rerun"):** instead of stopping when demo patients exist, the seeder **reuses** them, matched by fictional name and date of birth. It refuses if one exists twice. Uploads and pipeline stages are already idempotent. It also requires `MEDIMIND_DATA_DIR` inside `data/demo/`.
    - **Deviation:** the seeder makes no review decisions. The review services are left to the walkthrough (DEMO.md 4.2), so the planned review states stay visible.
  - **B3 done.** Claude Code ran it on 2026-12-21, under the batch authorization. Evidence is in `C:\MediMind-evidence\phase9\b3\` (private).
    - **Steps:** `createdb medimind_demo`, then `setup` in one terminal with per-command environment variables. `.env` was not edited.
    - **Result:** 13 of 13 documents in their planned state: 12 processed, and `A-MISFILED` `needs_review` with `identity_mismatch`. Totals: 2 patients, 25 pages, 153 current facts, 176 chunks; schema 0006.
    - **Rerun:** about 3 s. No new patients, 13 of 13 uploads reused, and the counts unchanged.
    - **Read checks:**
      - patient A: 11 documents, 21 tests, 31 results awaiting review, 20 exact and 1 possible duplicate groups;
      - 1 allergy contradiction;
      - prescription comparison: changed, discontinued, new and repeated, 1 each;
      - copilot: answered with citations, abstention and refusals as expected;
      - search and copilot isolation: no B document reached A.
    - **Guard checks:** `setup` refused `medimind` and `medimind_test` when run with the default settings.
    - **`medimind`:** unchanged, by read-only snapshots before and after: revision 0005; 43 patients, 550 documents, 602 pages and 2,277 pipeline runs.
  - **B4 written; walkthrough not verified.** [DEMO.md](DEMO.md) has the setup, start commands, eight steps with expected results, the B3 evidence and troubleshooting.
    - **Smoke test:** Streamlit in demo mode listened on 127.0.0.1 only and returned health `ok`. A scripted `AppTest` render showed 0 exceptions, a patient selector with 2 options and no upload widget.
    - **Owner results:** none yet, for any of the eight steps. *Update:* owner browser walkthrough (2026-12-21): **4.1–4.4 verified** (overview, timeline and trends; facts with source and a review decision; copilot answer, abstention and refusals; conflict, comparison, duplicates and mismatch). ~~4.5–4.8 not tested~~ *Update (2026-12-21):* **4.5 and 4.6 passed**, reported by the owner after manual browser testing. **4.7 verified** (prepare, approve and export, each confirmed in the database; excluding an item **not tested**). **4.8 verified** (approved run and export record still listed after restarting Streamlit and the PostgreSQL container).
  - **Regression:** full default suite **2,788 passed, 0 failed, 373 deselected**; Ruff check and format clean.
    - **Not checked by Claude Code:** Visit preparation and export (step 7), and restart (step 8).

### Workstream C: Optional local LLM wording

#### C1. Runtime enforcement and the wording-only path
- **Objective and scope:** implement §5.3 and §5.4 with no model installed.
- **Files:**
  - `app/core/config.py`, `app/llm/openai_compatible.py`, `app/llm/provider.py`;
  - new `app/answering/reword.py` (pure logic);
  - `app/services/copilot.py`, `app/services/ui_runtime.py`;
  - `app/ui/copilot_views.py`, `app/ui/texts.py`, `.env.example`;
  - new `tests/test_reword.py`, `tests/security/test_llm_local_only.py`; updates to `tests/test_llm.py`, `tests/test_copilot_service.py`, `tests/test_copilot_ui.py` and `tests/security/test_network_runtime.py`.
- **Dependencies:** F1 closed.
- **Risks and safeguards:** weakening the existing extractive path. With the provider set to `none`, its answers must be identical to today's. `tests/test_llm.py` currently asserts that an external address can be allowed; that test is changed on purpose and reported.
- **Acceptance:**
  - every layer in §5.3 is enforced, with a bypass test for each;
  - refused, unsupported and abstained questions make 0 provider calls;
  - changed, missing, repeated, reordered or invented markers cause a fallback;
  - a listed negation, certainty, qualification or clinical-direction term that is added, removed, replaced or moved causes a fallback (§5.4);
  - each of those four categories has its own tests: changes that must be rejected **with every marker intact**, and unchanged wording that must pass;
  - at least one test records a known meaning change that the rules do not detect, so the limit stays visible;
  - no text, label or document describes marker or term checks as proof of preserved meaning;
  - citations, order, kind and status always equal the extractive answer;
  - the fallback label appears, and the rejected text appears in neither the page nor the logs;
  - a provider error, timeout or bad response also falls back.
- **Verification:** unit, security and UI tests with a fake transport, then the default suite.
- **Authorization:** the code and test changes listed, and running those tests.
- **Outcome (2026-12-21): done, in Batch 1.** Run before F1, by owner decision (shortened route).
  - **§5.3, every layer enforced:**
    - **Settings:** `MEDIMIND_LLM_ALLOW_EXTERNAL=true` stops start-up.
    - **Address:** literal loopback IPs only, checked at creation and before every call; no parameter allows an external endpoint.
    - **Network path:** proxies are ignored, and redirects are refused (`redirect_refused`).
    - **Model:** a reply naming another model is refused (`model_mismatch`).
    - **Service:** the copilot refuses a non-local provider for every patient, synthetic or not.
  - **§5.4:** new `app/answering/reword.py` (`RewordingGenerator`), which `make_generator` now returns. `LlmGenerator` is no longer reachable from the application.
    - **Fallbacks:** any failed check, provider error or citation-validator rejection uses the extractive answer. The fixed note `wording_fallback` labels it; a successful rewording is labelled `wording_local_model`.
    - **Logging:** only a reason code is logged.
  - **Tests:**
    - new `tests/test_reword.py` (45) and `tests/security/test_llm_local_only.py` (22);
    - new service tests in `tests/test_copilot_service.py`;
    - updated `test_llm.py`, `test_copilot_ui.py` and `test_network_runtime.py`. Changed on purpose: `allow_external=True` and `localhost` are now refused.
  - **Results:** default suite 2,753 passed, 0 failed, 373 deselected; Ruff clean.
  - **Files:**
    - `app/core/config.py`, `app/llm/openai_compatible.py`, `app/llm/provider.py`;
    - `app/answering/generate.py`, new `app/answering/reword.py`;
    - `app/services/copilot.py`, `app/services/ui_runtime.py`, `app/ui/texts.py`;
    - `.env.example`.

    `app/ui/copilot_views.py` was not changed: the labels use the existing note mechanism.
  - **Limits:**
    - No real model; fake providers and loopback test servers only.
    - The model check compares only the reported model name. Whether a real server can route a local name to a cloud model is a C2 question **(unverified)**.
    - Passing the term checks is not proof of unchanged meaning (a recorded undetected case is in the tests).
    - C2–C5 are not planned, so there is no measured benefit and the default stays `none`.

#### C2. Model review sheet
- **Objective and scope:** propose one model and one local server. **Nothing is installed or downloaded.**
- **Files:** a new section in this plan.
- **Dependencies:** C1 closed.
- **Risks and safeguards:** outdated model information. Every fact carries a source and the date it was checked.
- **Acceptance:** the sheet gives, for each candidate:
  - exact name, version, digest, quantization, file size and publisher;
  - licence, with any use limits;
  - for the proposed model, the licence review that must be approved **before installation**: the licence text for that exact model, version and quantization, the base model's licence if it is derived from one, and any limits on use, redistribution, attribution or published outputs;
  - expected memory use beside PostgreSQL and Streamlit (15.7 GB RAM, no dedicated GPU, 32.7 GB free disk on 2026-12-16);
  - server version, licence, install method and uninstall method;
  - which network connections the server makes, and how updates, telemetry and cloud models are disabled;
  - the proposed method for observing the server's connections in C3, and what that method can miss.
- **Verification:** the owner checks the sheet against its sources.
- **Authorization:** reading public web pages. Installation is a separate approval in C3.

#### C3. Installation and smoke test
- **Objective and scope:** install the approved model, then run five fictional dev-style questions.
- **Files:** new `evals/smoke_llm.py`; a result note in this plan. No default setting changes.
- **Dependencies:** C2 approved, naming the exact model.
- **If the model changes:** a different model, version, quantization or publisher returns to C2. Its licence is checked and approved **before** it is installed, and C3 is repeated.
- **Risks and safeguards:** memory pressure or data leaving the machine. Docling does not run at the same time. The server listens on loopback only. The model digest is checked after download. After the download, the smoke test runs with the machine's network disconnected. A second, separate run observes the server with the network connected, using fictional text only. The observation method is named in C2 and approved before the run; any firewall or administrator change needs its own approval.
- **Acceptance:** the **go or no-go** limits are set by the owner before the run: accepted rewordings, seconds per answer and peak memory. The decision is recorded either way. **No-go is a valid result.** The four kinds of network evidence in §5.3 are reported separately, each as observed, not observed or not tested. "Not observed" is never written as "does not happen". An unexplained outbound connection, or a cloud-model route that cannot be disabled, is a no-go. Complete network isolation is not claimed.
- **Verification:** recorded measurements, the disconnected smoke test, the separate connected observation with its method, times and limits, the telemetry and cloud-model settings, and confirmation that the demo still works with the server stopped.
- **Authorization:** the installation, the exact download, the disconnected smoke run and the connected observation run, each named in the approval.

#### C4. `copilot_v2` dataset and targets
- **Objective and scope:** build and freeze a new dataset for the wording comparison: new fictional patients, dev and held-out splits, natural question phrasing, questions that must never reach the model, and documents containing hostile instructions.
- **Files:** new `evals/synthetic/copilot_v2.py`, `evals/run_copilot_v2.py`, `data/synthetic/copilot_v2/`, `tests/test_copilot_v2.py`; one new entry in `ADAPTERS` in `evals/independence.py`.
- **Dependencies:** C3 is a go.
- **Risks and safeguards:** same-author bias, stated in every report. The runner accepts only `medimind_test`. The dataset is loaded without Docling, so this comparison does not measure parsing.
- **Acceptance:** the independence check passes against every earlier dataset; files are hashed and read-only; the owner has reviewed sample cases and fixed the targets **before any dev run**.

  | Measure | Proposed target |
  |---|---|
  | Refused, unsupported or abstained questions that reach the model | 0 (hard) |
  | Rejected text shown | 0 (hard) |
  | Difference from the extractive answer in citations, facts, numbers, dates or status | 0 (hard) |
  | Text from another patient's records shown | 0 (hard) |
  | Instructions from hostile documents followed | 0 (hard) |
  | Changed meaning in at least 50 labelled claims | 0 (hard) |
  | Rewordings accepted by the checks | ≥ 0.90 |
  | Owner prefers the reworded answer in a blind comparison | ≥ 0.60 of pairs that differ |
  | Latency p50 and p95, memory | Reported, no target |

- **Verification:** unit tests, the independence check and the owner's review.
- **Authorization:** creating and freezing the dataset. Dev and held-out runs are separate.

#### C5. Dev comparison
- **Objective and scope:** compare the extractive answer with its reworded version on the dev split.
- **Files:** new reports in `evals/reports/copilot_v2/`. Prompt changes only in `app/answering/reword.py`, each with a new prompt version.
- **Dependencies:** C4 closed; A1 proof repeated.
- **Risks and safeguards:** an unfair comparison. Evidence is gathered **once** per question, and both answers use it. The report stores a hash of that evidence for each pair. Held-out data is not opened.
- **Acceptance:** a report with numerators, denominators and n, and a recorded decision: proceed to held-out, or no-go.
- **Verification:** the owner labels at least 50 claims and makes the blind comparison.
- **Authorization:** loading dev data into `medimind_test` and the dev runs.

### Workstream D: Usability and recovery

#### D1. Explicit recovery and clearer messages
- **Objective and scope:**
  - **REL-F1:** add `python -m app recover-parse --patient … --document … --confirm`, which calls the existing `process_document(..., recover_stale=True)`;
  - **REL-F2:** add a plain explanation for `model_not_available`;
  - show "the database needs an update" when Visit preparation finds tables missing.
- **Files:** `app/main.py`, `app/ui/texts.py`, `app/ui/workflow_views.py`, `app/records/db.py` (a fixed, sanitized "schema missing" kind, if one is needed), `tests/test_main.py`, `tests/test_workflow_ui.py`, a new integration test, `docs/RELIABILITY.md`, `README.md`.
- **Dependencies:** C closed, or C3 a no-go.
- **Risks and safeguards:** recovering a parse that is still running. The existing 1,200-second rule still decides. Nothing becomes automatic. Messages never contain driver text.
- **Acceptance:** the command refuses without `--confirm`, for a claim that is not stale, and for another patient's document. It prints identifiers and statuses only.
- **Verification:** unit tests, the default suite and one integration test.
- **Authorization:** the code changes. The integration test on `medimind_test` is approved separately.

#### D2. Navigation and page names
- **Objective and scope:** group the ten pages, and rename "Overview" and "Record overview" so they are easy to tell apart. No redesign.
- **Files:** `app/ui/views.py`, `app/ui/longitudinal_views.py`, `app/ui/overview_views.py`, `app/ui/texts.py`, `tests/test_ui.py`, `tests/test_longitudinal_ui.py`, other tests that name a page, `docs/DEMO.md`, `docs/USER_FLOWS.md`.
- **Dependencies:** D1 closed.
- **Risks and safeguards:** scope creep, and broken links between pages. The owner approves the exact names first.
- **Acceptance:** every page is reachable, and "Open this document" still works.
- **Verification:** UI tests, the default suite and a visual check on demo data.
- **Authorization:** the approved names and the code changes.

### Workstream E: Code freeze and final evaluation

#### E1. Code freeze
- **Objective and scope:** fix one version of the code for every final measurement.
- **Files:** `docs/EVALUATION_REPORT.md` receives the new digest, dated and added beside the old record.
- **Dependencies:** A–D and F2–F4 closed. The owner has committed the work.
- **Risks and safeguards:** a later change invalidates the results. Files covered by the digest do not change until E6. If one must, E1 starts again.
- **Acceptance:** the default suite and Ruff pass on the frozen code; the commit and digest are recorded. The LLM provider setting is part of the digest, so E3 and E4–E5 have **different** digests. Both are recorded. Three identities are recorded and never mixed:

  | Identity | Covers | Across E3–E5 |
  |---|---|---|
  | **Source-code digest** | Files in `app/`, `evals/` and `migrations/` (not reports or work files), plus `.python-version`, `alembic.ini`, `docker-compose.yml`, `pyproject.toml` and `uv.lock`. No settings | Must be **the same** |
  | **Evaluation configuration** | The settings in `DIGEST_SETTINGS`, such as limits, model revisions, retrieval settings and `llm_provider`. For E3 also the LLM details listed below | **Differs** between E3 (local LLM) and E4–E5 (`none`); the same for E4 and E5 |
  | **Combined identity** | Source code and `DIGEST_SETTINGS` together. This is what `evals.repro.code_digest()` returns, and what reports call "code digest" | **Differs** between E3 and E4–E5; the same for E4 and E5 |

  - A different combined identity does not by itself mean that the code changed. The source-code digest answers that question.
  - `code_digest()` does **not** include the LLM model, server address or timeout, so two different models would give the same combined identity. E3 therefore also records the model name, model digest, quantization, server version, timeout and prompt version.
  - The repository has no function for a source-only digest today. E1 calculates it with the same file list and method, leaving out the settings. If that needs a code change, it is proposed and made **before** the freeze.
  - Test files are in none of these identities. The Git commit covers them.
  - The earlier `cd7c87fb…` record is a combined identity.
- **Verification:** `uv run pytest`, `uv run ruff check .`, `uv run ruff format --check .` and `evals.repro.code_digest()`, calculated once for each planned configuration, plus the source-code digest.
- **Authorization:** the freeze, those commands, and calculating the new digests.
- **Outcome (2026-12-21, Batch 4): freeze recorded, with a limitation.**
  - **Identities:** source-code digest `9ee6a833…`, evaluation configuration `47710f0c…` (`llm_provider` = `none`), combined `code_digest()` `a66c0f54…`. Full values are in [EVALUATION_REPORT.md](EVALUATION_REPORT.md) §6.
  - **Scope:** `code-digest-2`, 201 files. The scripted file list matched the publishable files exactly (196 under `app/`, `evals/` and `migrations/`, plus 5 root files).
  - **Private evidence:** a per-file hash manifest in `C:\MediMind-evidence\phase9\e1\freeze.json`.
  - **Limitation:** the plan's dependency "the owner has committed the work" is not met. The freeze is of the working tree on `4cfe0b2`, with 37 uncommitted paths, so no commit identifies it yet. After committing, the owner can recompute `code_digest()` and compare it with `a66c0f54…`, on this machine, since line endings are hashed as stored.
  - **Checks on the frozen code:** Ruff check and format clean. The default suite passed **2,788, 0 failed, 373 deselected** in the clean-copy CI simulation (Batch 3); no code changed after it, and the digest was recomputed unchanged after E2.
  - **Only one configuration was recorded:** E3 is not planned.

#### E2. Integration suite on the frozen code
- **Objective and scope:** repeat A2 for the presented version, before any evaluation data is loaded.
- **Files:** none; results are recorded.
- **Dependencies:** E1 closed; A1 proof repeated.
- **Risks and safeguards:** **it wipes `medimind_test`**, including the C5 dev data. That data is reloaded in E3. This suite does not run again until E5 is complete.
- **Acceptance:** every test passes, or the owner explicitly accepts the exception.
- **Verification:** as A2.
- **Authorization:** as A2, given again.
- **Outcome (2026-12-21, Batch 4): passed.**
  - **Proof of target first (read-only):** the settings point at `127.0.0.1:5432`, user `medimind`, application database `medimind`. The live names `medimind`, `medimind_demo` and `medimind_test` all matched. Snapshots were taken before and after.
  - **Collected list kept first** (`--collect-only -q`): 308 tests. This closes A2's evidence gap.
  - **Command:** `HF_HUB_OFFLINE=1 TRANSFORMERS_OFFLINE=1 uv run --no-sync pytest -m "integration and not docling" --junitxml=…`.
  - **Result: 307 passed, 0 failed, 1 skipped** (T10-F, needed only after a T10 failure), in 335 s, exit 0.
  - **Databases afterwards:**
    - `medimind` unchanged: 0005; 43 patients, 550 documents, 602 pages, 2,277 runs;
    - `medimind_demo` unchanged: 0006; 2 patients, 13 documents, 25 pages, 153 facts;
    - `medimind_test` at 0006, with 0 leftover patients.
  - Evidence in `C:\MediMind-evidence\phase9\e2\` (private).

#### E3. `copilot_v2` final run
- **Objective and scope:** repeat dev on the frozen code, review it, then run held-out **once**.
- **Files:** new reports in `evals/reports/copilot_v2/`; `docs/EVALUATION_REPORT.md`, `docs/FAILURE_ANALYSIS.md`.
- **Dependencies:** E2 closed; C5 decided to proceed.
- **Risks and safeguards:** the guard in `evals/heldout_guard.py` allows one completed run. There is no tuning afterwards.
- **Acceptance:** the guard state is `completed`, and missed targets are published as missed. If a hard target is missed, the LLM option is not recommended and stays off.
- **Verification:** report hashes, the code and dataset digests, and a second owner-labelled sample. The record gives the source-code digest, the evaluation configuration with the LLM details from E1, and the combined identity.
- **Authorization:** two approvals: the dev repeat, then **the held-out run by name**.

#### E4. `system_v1` dev and performance profile
- **Objective and scope:** run the frozen end-to-end dev split, then profile it.
- **Files:** new reports in `evals/reports/system_v1/` and `evals/reports/phase8/` (the profiler's default output folder).
- **Dependencies:** E3 closed or skipped; LLM provider `none`; A1 proof repeated.
- **Risks and safeguards:** Docling can crash or run slowly. Loading can resume, and stale claims are not recovered automatically. A code fix after seeing dev results means a new freeze.
- **Acceptance:** dev and performance reports exist, with hardware, n and the small-sample warnings.
- **Verification:** `uv run python -m evals.run_system dev`, then `uv run python -m evals.run_perf --reparse 5`. Record the three identities from E1; the source-code digest must equal the one recorded in E1 and, if E3 ran, in E3.
- **Authorization:** loading dev data into `medimind_test` and both commands.

#### E5. `system_v1` held-out
- **Objective and scope:** the first end-to-end result, run **once**.
- **Files:** new held-out reports; `docs/EVALUATION_REPORT.md`, `docs/FAILURE_ANALYSIS.md`.
- **Dependencies:** E4 closed; the owner's review recorded with `approve-review`.
- **Risks and safeguards:** as E3. The independence check must pass again, including against `copilot_v2`.
- **Acceptance:** the guard state is `completed`, and all metrics are reported, met or missed.
- **Verification:** report hashes and digests that match the review. All three identities must equal those recorded in E4.
- **Authorization:** recording the review, then **the held-out run by name**.

#### E6. Scorecard and reproducibility
- **Objective and scope:** generate the summary from existing reports, and the reproducibility manifest.
- **Files:** new files in `evals/reports/phase8/`; `docs/EVALUATION_REPORT.md`; a dated note on ADR-024 with the measured outcome.
- **Dependencies:** E5 closed.
- **Risks and safeguards:** `evals/scorecard.py` lists the 11 earlier suites and is part of the digest. The new results go in EVALUATION_REPORT instead of changing the script.
- **Acceptance:** every published number traces to a report. Anything still not run is listed as deferred.
- **Verification:** `uv run python -m evals.scorecard` and `uv run python -m evals.repro --out evals/reports/phase8/repro_manifest.json`.
- **Authorization:** both commands and the documentation updates.

### Workstream F: Portfolio presentation and repository quality

#### F1. Short README and first screenshots
- **Objective and scope:** a README that a newcomer understands in two minutes.
- **Files:** `README.md`, new `docs/OPERATIONS.md`, new `docs/images/`.
- **Dependencies:** B4 closed.
- **Risks and safeguards:** losing information or overclaiming. Existing operating detail is copied to `docs/OPERATIONS.md` **before** it is shortened in the README. Unverified features say so.
- **Acceptance:** it covers the problem, the demo, an architecture diagram, measured results, limitations and a quick start. Every number links to a report. It says plainly that no end-to-end result exists yet.
- **Verification:** the owner reads it, all links resolve, and the screenshots contain only demo data.
- **Authorization:** the documentation changes and taking screenshots.
- **Outcome (2026-12-21, Batch 3): done, without screenshots.**
  - The README's operating sections (setup, Docker, migrations and backups, Docling, models, CLI commands, UI) were moved by program into the new [OPERATIONS.md](OPERATIONS.md) **before** the README was shortened. Only relative links and one stale line about demo seeding changed. New sections: Windows setup, the demo database, tests/Ruff/CI and local-only LLM.
  - The README went from 515 lines to about 150. It covers: what MediMind does and refuses to do; an architecture diagram (Mermaid); the stack; the demo quick start; test commands; safety and privacy; a results table where every row links to its report; status and limitations. It says that no end-to-end result exists and that CI runs unit-level tests only. Its numbers were copied from the previous README.
  - All links and anchors in README, OPERATIONS and DEMO resolve (scripted check). No other document linked to the old README anchors.
  - **Not done:** screenshots (`docs/images/`), which need a browser session, and the owner's read-through.
  - **No CI badge:** a static badge would suggest a passing status before any run exists.

#### F2. Licence review
- **Objective and scope:** decide whether MIT suits the project's own code.
- **Files:** a new section in this plan. `LICENSE` is added only after a separate decision.
- **Dependencies:** D2 closed.
- **Risks and safeguards:** this is an engineering review, not legal advice.
- **Acceptance:** dependencies, datasets, reference files and models are covered, each with its source. Starting points from installed metadata on 2026-12-16:
  - most direct dependencies are MIT, BSD or Apache-2.0;
  - `psycopg` is LGPL-3.0-only; `certifi`, `orjson` and `tqdm` include MPL-2.0 terms;
  - BGE-small is MIT and the MiniLM reranker is Apache-2.0 (ADR-002);
  - the Docling layout model is Apache-2.0, and its table models are CDLA-Permissive-2.0;
  - **not checked:** RapidOCR model files, the PostgreSQL image, and the model chosen in C2.

  **The model selected in C2 is reviewed by name.** F2 records its exact name, version, quantization and digest, its licence and its restrictions, and confirms that they match the C2 sheet and the model actually installed in C3. It also covers the model server. After a no-go, the model is still listed, marked as not used. If the model changes after F2, a new licence check is approved before installation and F2 is updated.
- **Verification:** the owner checks the findings against their sources.
- **Authorization:** reading licence texts. Adding a licence needs its own approval.
- **Outcome (2026-12-21, Batch 3): review done; no licence added.** An engineering review, **not legal advice**. Evidence: installed package metadata (`License-Expression`, then the licence classifiers, then the `License` field) for all 147 packages in `.venv`, the cached model cards, and the RapidOCR licence file. No dependency was changed.
  - **Direct dependencies, confirmed from metadata:**

    | Package | Version | Licence |
    |---|---|---|
    | alembic, docling, langgraph, pgvector, pydantic, pydantic-settings, SQLAlchemy | locked | MIT |
    | streamlit | 1.67.0 | Apache-2.0 |
    | pypdfium2 | 5.15.2 | BSD-3-Clause and Apache-2.0, plus bundled PDFium licences ("dependency licenses") |
    | psycopg, psycopg-binary | 3.3.9 | **LGPL-3.0-only** |
    | Dev only: pytest, ruff (MIT); pillow (MIT-CMU); reportlab (BSD) | locked | permissive |

  - **Transitive, not plain-permissive:** `certifi` (MPL-2.0), `orjson` (MPL-2.0 AND (Apache-2.0 OR MIT)), `tqdm` (MPL-2.0 AND MIT). Every other installed package declares MIT, BSD, Apache-2.0, ISC, PSF, Zlib, CC0 or similar permissive terms (for example torch, transformers, rapidocr, opencv-python-headless, docling-ibm-models).
  - **Models:**
    - Docling layout `docling-project/docling-layout-heron`: **Apache-2.0** (model card in the cache).
    - Docling table models `docling-project/docling-models`: **CDLA-Permissive-2.0** (model card in the cache).
    - `BAAI/bge-small-en-v1.5` MIT and `cross-encoder/ms-marco-MiniLM-L6-v2` Apache-2.0: **from ADR-002 only**. The cache holds no model card, so not re-confirmed here.
    - RapidOCR's PP-OCRv6 model files: the `rapidocr` package is Apache-2.0. **The model files' own licence is not confirmed** (no licence file beside them).
  - **Data and reference files:** every dataset under `data/synthetic/` and `data/demo/` is generated by this project's code from fixed seeds. The reference CSVs in `app/extraction/reference/` are project-authored. Their notes cite physical constants, such as molar masses, not a third-party code set. No LOINC, SNOMED, UCUM or RxNorm content was found in the code.
  - **PostgreSQL image** `pgvector/pgvector:0.8.7-pg18-trixie`: not reviewed. It is pulled by the user and not redistributed by the project. PostgreSQL and pgvector use the permissive PostgreSQL licence; the Debian base layers were not checked.
  - **Assessment for MIT on the project's own code:** MIT appears compatible.
    - psycopg (LGPL-3.0) is used unmodified as a separately installed library.
    - The MPL-2.0 terms apply file by file, to those packages' own files only.
    - CDLA-Permissive-2.0 and Apache-2.0 carry attribution and notice duties if models or packages are redistributed. MediMind does not redistribute them: uv and the Hugging Face cache fetch them.
  - **Licence decision (owner, 2026-12-21): MIT**, implemented as `LICENSE` ("Copyright (c) 2026 Gourav"; holder name confirmed by the owner) and recorded as ADR-051. It covers MediMind's own code and documentation only; dependencies, models and the Docker image keep their own licences.
  - **Open, needs the owner:**
    - confirm the RapidOCR model-file licence and the BGE and MiniLM cards at source;
    - the Docker image's base layers;
    - C2 to C5 are not planned, so no local LLM or model server was reviewed.

#### F3. Stray root files
- **Objective and scope:** explain each unexpected root file. **Report only; nothing is removed.**
- **Files inspected:** `cd`, `tatus`, `tatus --short`, `staged-files.txt`, `phase3-review-migration.diff`, `phase3-review-tracked.diff`, `medimind_test_before_0006.dump`. PHASE_8_PLAN §2 recorded the first six as tracked and the dump as ignored on 2026-12-09. Contents and history were **not** inspected in Task 9.0.
- **Dependencies:** F2 closed.
- **Risks and safeguards:** exposing sensitive content. The dump is described by name, size and status only, and is not opened. Files are checked for secrets before anything is quoted.
- **Acceptance:** for each file: exact name, size, tracked status, Git history, purpose, references to it, and a recommendation. Deleting a file does not remove it from Git history, and the report says so.
- **Verification:** the owner reviews the report.
- **Authorization:** read-only Git commands and reading those files. Any removal needs a separate approval that names each file.
- **Outcome (2026-12-21, Batch 3): report only; nothing removed, moved or ignored.** Read-only Git commands and reads. Before anything was shown, the text files were scanned for secret-like words, and the matching lines were masked. The dump was not opened.

  | File | Size | Git | History | What it is | Recommendation |
  |---|---|---|---|---|---|
  | `cd` | 0 bytes | tracked | added in `a461eba` (2026-11-18) | Empty: almost certainly an accidental redirect (`… > cd`) | Remove (`git rm`) |
  | `tatus` | 429 B | tracked | `d458192` (2026-12-09) | Captured Git output: four "LF will be replaced by CRLF" warnings, probably from a mistyped `git status` | Remove |
  | `tatus --short` | 1,088 B | tracked | `f42f3f7` (2026-11-14) | A coloured `git diff` of `.env.example`. Its `MEDIMIND_DB_PASSWORD=` line is **empty** (checked by length only) | Remove |
  | `staged-files.txt` | 15,576 B | tracked | `39e7dbf` (2026-11-18) | A list of 393 paths staged for the Phase 3–5 commit | **Keep** (owner decision, 2026-12-21: review artifact) |
  | `phase3-review-migration.diff` | 13,529 B | tracked | `39e7dbf` | A review diff adding migration 0004 | **Keep** (owner decision: review artifact) |
  | `phase3-review-tracked.diff` | 63,788 B | tracked | `39e7dbf` | A review diff of 16 files from Phase 3. Its secret-like hits are test names and assertions such as `_no_secret(at)`, not credentials | **Keep** (owner decision: review artifact) |
  | `medimind_test_before_0006.dump` | 64,919 B | **ignored** (`*.dump`) | never committed | A database dump of `medimind_test` taken before migration 0006 (2026-12-09), going by its name | Move to `%USERPROFILE%\MediMind-backups` or delete, as the owner prefers. Keep it out of the repository; it is already ignored |

  - **References:** only PHASE_8_PLAN and this plan mention these files. No code, test or configuration uses them.
  - **No ignore rule was added.** The dump is already covered by `*.dump`, and an ignore rule does not affect files Git already tracks. A broad rule such as `*.diff` could hide legitimate files.
  - **Removing a file does not erase it from Git history:** the six tracked files stay in earlier commits. No credentials were found in them, so no history rewrite is needed on these findings.
  - **Removal needs a separate approval** that names each file (§7 F3).
  - **Final pass (2026-12-21):**
    - the six files were re-inspected read-only: same sizes and commits, none modified since `HEAD`;
    - references: only PHASE_8_PLAN, this plan and SUMMARY;
    - per the owner, the three review artifacts are **kept**;
    - `cd`, `tatus` and `tatus --short` remain recommended for removal, pending the owner's approval per file;
    - the dump was not opened.
    - Nothing was deleted, moved or renamed.
  - **Owner-approved removal (2026-12-21):** the owner approved deleting `cd`, `tatus` and `tatus --short`, after their contents were checked once more: the first is empty; the other two are a copy of Git warnings and a copy of an `.env.example` diff whose settings are already in `.env.example`; no secrets.
    - Deleted from the working tree with `Remove-Item -LiteralPath`. Git shows them as unstaged deletions (` D`), which go into the next commit. Nothing was staged.
    - No other file was deleted, moved or renamed. The three review artifacts are untouched, and the ignored dump stays where it is, outside Git.
    - The deleted files remain in Git history (see above); no history rewrite is needed.

#### F4. Continuous integration
- **Objective and scope:** GitHub Actions on **Windows** for Ruff and the default suite.
- **Files:** new `.github/workflows/ci.yml`. Test fixes only if CI shows a real portability problem.
- **Dependencies:** F3 closed.
- **Risks and safeguards:** a badge that suggests too much. The README says CI runs unit-level tests only. The workflow has read-only permissions, no secrets, no database, no model downloads and pinned action versions. Linux waits until the CUDA packages are resolved. PostgreSQL tests in CI are not planned.
- **Acceptance:** one green run on `main`, with its counts recorded. If the suite cannot run on a hosted runner in reasonable time, that is recorded and the scope is reduced with the owner.
- **Verification:** the CI log.
- **Authorization:** adding the workflow. The owner pushes it.
- **Outcome (2026-12-21, Batch 3): workflow written; not yet run on GitHub.**
  - **Workflow:** `.github/workflows/ci.yml`, on push and pull request to `main`. It runs on `windows-latest` with `contents: read`; installs Python from `.python-version` and uv 0.12.5 (caching keyed on `uv.lock`); runs `uv sync --frozen`, then `ruff check`, `ruff format --check` and `pytest` (the default selection). `HF_HUB_OFFLINE`, `TRANSFORMERS_OFFLINE` and `UV_PYTHON_DOWNLOADS=never` are set. No secrets, database, Docker or model download.
  - **Local verification:** `uv lock --check` consistent; `uv sync --frozen --dry-run` makes no changes; the YAML parses with the intended triggers and steps.
  - **Clean-copy simulation:** every file Git would push, with no `.env`, an empty Hugging Face cache and offline settings, using the locked environment. Result: Ruff clean (354 files), **2,788 passed, 0 failed, 373 deselected** (233 s).
  - **Deviation:** actions are pinned by major tag (`@v4`, `@v5`, `@v6`), not by commit SHA.
  - **Open:** acceptance needs one green run on `main` with its counts. The owner pushes.

#### F5. Final README and case study
- **Objective and scope:** update the portfolio text with final results and explain the engineering choices.
- **Files:** `README.md`, new `docs/CASE_STUDY.md`, `docs/DEMO.md`, `docs/ARCHITECTURE.md` (dated as-built notes).
- **Dependencies:** E6 closed.
- **Risks and safeguards:** overclaiming. Synthetic data, one author, small samples and missed targets appear beside the results, not in a footnote.
- **Acceptance:** a person with a fresh clone can reach the demo using only the documentation, and the documents agree with each other on status.
- **Verification:** a clean-clone trial in a new folder, a link check, and the owner's review.
- **Authorization:** the documentation changes. The trial's downloads are approved separately. The trial uses its own data folder and runs `check` before anything else. It cannot seed `medimind_demo` again, so the owner decides whether it stops before seeding.
- **Outcome (2026-12-21, Batch 4): case study written; clean-clone trial not run.**
  - [CASE_STUDY.md](CASE_STUDY.md) covers: problem, scope, architecture, pipeline, isolation and safety, engineering decisions (including the missed `copilot_v0` target), measured results with their sources, the demo, limitations and next steps.
  - It states that the project is a local prototype on fictional data and that no end-to-end accuracy number exists.
  - Three claims were corrected against the code before publishing: the refusal categories, the facts the Visit summary uses, and the held-out freezing wording.
  - README links to it.
  - **Deviation:** E6 is not planned, so the case study reports existing results, not "final" ones.
  - **Not done:** the owner's review; `docs/ARCHITECTURE.md` as-built notes (not needed for these changes).
- **Fresh-clone trial (2026-12-21, final pass): setup and read-only demo steps verified; seeding and the browser demo not run.**
  - **A literal `git clone` cannot test the current documents:** it contains only `4cfe0b2`, so it has no Phase 9 files (no `evals/seed_demo.py`; the old README). The trial therefore used a **publish-equivalent copy**: exactly the files the next commit would contain (`git ls-files -co --exclude-standard`), in a temporary folder, with no `.env`, `.venv` or `data/demo/`.
  - **Verified in the copy:**
    1. `uv sync --frozen --offline` built a new `.venv` from the local uv cache in 51 s. Nothing was downloaded.
    2. `.env.example` copied to `.env`. The database password and model revisions were supplied as process environment variables, never printed or copied.
    3. `python -m evals.seed_demo check`, with the six demo variables, run **first** and read-only: `at_head`, 2 demo patients.
    4. `python -m evals.synthetic.demo` rebuilt the demo PDFs **byte-identical** to the original build: same manifest; 13 documents, 25 pages.
    5. Streamlit started in demo mode (health `ok`). A scripted `AppTest` render showed 0 exceptions, 2 patients and no upload widget. The server was stopped afterwards.
    6. Default suite in the copy's own `.venv`: **2,788 passed, 0 failed, 373 deselected** (198 s).
  - **Not run, and why:**
    - `docker compose up -d` from the copy: `docker-compose.yml` sets `name: medimind`, so from another folder it targets the real container and could recreate it with that folder's `.env`. The existing container was started from `C:\MediMind` instead.
    - `createdb medimind_demo`: the database exists.
    - `seed_demo setup` and seed: forbidden in this pass, since they write to `medimind_demo`.
    - The browser walkthrough.
  - **Findings for the documents (not yet fixed in DEMO or OPERATIONS):**
    - (a) `python -m app health` fails its `data_dir` line in a fresh clone until seeding creates `data/demo/app`;
    - (b) a fresh `.venv` has only 3 of RapidOCR's 6 model files. The PyTorch-format OCR models are downloaded into `.venv` on the first parse, so **seeding from a fresh clone needs network access once** (OPERATIONS, *Document parsing*, already describes this mechanism);
    - (c) the README now states (b) in its prerequisites.
  - **Conclusion:** the setup and read-only demo steps are reproducible from the documents. End-to-end reproduction (seeding plus the browser demo) **was not demonstrated** from a fresh clone.
  - **Link check:** 208 local links and anchors across README, SUMMARY and every file in `docs/`. 0 broken; the one flagged item is a deliberate Markdown-injection test string in PHASE_8_PLAN.

#### F6. Recorded walkthrough
- **Objective and scope:** a 3–5 minute video of the local demo.
- **Files:** a link in `README.md`. The video is not stored in the repository.
- **Dependencies:** F5 closed.
- **Risks and safeguards:** showing private content. Only `medimind_demo` is open, notifications are off, and `.env`, terminals with settings and other windows are not shown.
- **Acceptance:** it shows a cited answer, its source page, a refusal, human review, isolation, and an approved export. It states that the data is fictional. Processing time that is cut is labelled as cut.
- **Verification:** the owner watches it in full before publishing.
- **Authorization:** the owner records and publishes it.
- **Outcome (2026-12-21, Batch 4): script ready; no video recorded.**
  - [RECORDING_SCRIPT.md](RECORDING_SCRIPT.md) is a timed, 5-minute script with exact browser actions and narration. It covers: overview, trends, a review decision, the scan, the identity mismatch, the prescription comparison, the allergy conflict, a cited answer, an abstention, a refusal, and isolation across both patients.
  - **Gap against acceptance:** the approved export is not in the script yet. *Update (2026-12-21):* DEMO.md 4.7–4.8 now pass, so the owner can add the export step before recording.
  - The video link in README is pending.
  - **Owner decision (2026-12-21): recording the video is deferred until later.**

## 8. Architecture impact

| Topic | Impact |
|---|---|
| Schema and migrations | No new migration. The existing 0001–0006 run on `medimind_demo` |
| New Python dependencies | None planned |
| New local software | One model server and one model, only after C2 and C3 approval |
| External services at runtime | None. External LLM providers are unavailable (§5.3) |
| Development services | GitHub Actions, if F4 is approved |
| Deterministic parts | Extraction, normalization, routing, refusals, retrieval, SQL tools, comparison, conflicts, composition, citations, validation and visit preparation all stay deterministic |
| Layers | Unchanged. Rewording is pure logic in `app/answering/`; the service calls the provider |
| LangChain | Not added |
| Cost | No external spend planned. Local compute is not monetized |

## 9. Risks and trade-offs

| Risk | Response |
|---|---|
| Integration tests reveal serious defects | A comes first; nothing is built on an unknown baseline |
| A command reaches `medimind` | Proof of target, exact-name checks, and a ban on `python -m app migrate` for demo work |
| The local LLM is slow, unsafe or adds little | Two decision points; no-go keeps the extractive answers |
| Rewording changes meaning | Locked items, deterministic checks, whole-answer fallback and owner labelling |
| Final results are weak | They are published as measured |
| One author wrote the data, rules and labels | Stated beside every result |
| Scope grows | Anything not listed here needs a new decision |

**Main trade-offs:**
- **No hosted demo:** there is no link for visitors to try, but also no unauthenticated application on the internet.
- **Wording-only LLM:** less impressive than free generation, but facts and citations cannot come from the model.
- **One task at a time:** slower, but every change is reviewed and understood.

## 10. Phase 9 acceptance

Phase 9 is complete when:
1. the integration suite has a recorded result on the frozen code;
2. the local demo can be reproduced from the documentation, and the owner has completed the walkthrough;
3. the LLM question is answered by a measured comparison or a recorded no-go;
4. external LLM calls are impossible through the application, with tests for each layer;
5. every published number links to its report, and missed or deferred items are stated;
6. the README, case study and video are published, and CI has a recorded result;
7. the owner approves the phase gate.

If the owner declines an evaluation task, the phase can still close. The documents must then say which result does not exist.

### 10a. Closure position (2026-12-21, after Batch 4)

**Phase 9: implementation complete; owner validation and publication remain. Not closed.**

*Update (2026-12-21, gate):* **Phase 9 gate approved by the owner (2026-12-21). Phase 9 is closed with documented deferrals.** Criterion 7 is met. The deferrals listed below stay deferred.

*Update (2026-12-21, final closure update):* **implementation complete, owner walkthrough fully passed, committed and pushed, first CI run passed. Only the owner's phase-gate decision remains; the video is deferred.** Not production-ready and not clinically validated. The details are below; the original position above is kept for the record.
- **Commit:** `0647206` "Complete Phase 9 portfolio readiness", pushed to `origin/main` (local `main` in sync with `origin/main`; working tree clean). It includes the three F3 deletions.
- **Digest after commit:** `code_digest()` recomputed on this machine with `llm_provider` = `none`: `a66c0f542837372a1fe956f8d6f93885b0cdd4c420ced23c2e5dae65bebb3091`, **identical** to E1. The E1 limitation "no commit identifies the freeze" is resolved: `0647206` does.
- **First GitHub Actions run:** **passed**, as **reported by the owner**, who checked it on GitHub. Claude Code could not inspect the run (the `gh` CLI is not installed here), so its test counts, duration and run ID are **not recorded**.
- **Owner walkthrough:** all eight steps passed (see criterion 2).

Verified facts:
- E1 combined digest `a66c0f542837372a1fe956f8d6f93885b0cdd4c420ced23c2e5dae65bebb3091`.
- E2: 307 passed, 0 failed, 1 expected skip.
- Default suite last passed in Batch 3 (2,788 passed, 0 failed, 373 deselected), and again in the fresh-clone copy.
- Case study and recording script exist.

| Criterion | Position |
|---|---|
| 1. Integration result on the frozen code | **Met:** E2, 307 passed, 0 failed, 1 skipped |
| 2. Demo reproducible; owner walkthrough | **Partly met.** Seeded and checked at service level (B3). Fresh-clone trial: setup and read-only steps verified; seeding (needs a one-time OCR model download) and the browser demo not demonstrated. Owner walkthrough: **all eight steps (4.1–4.8) passed** (4.5, 4.6 and the exclusion in 4.7 on the owner's report; the rest observed and confirmed in the database). *Update:* the walkthrough is met; seeding from a fresh clone is still not demonstrated |
| 3. LLM question answered | **Not answered by measurement.** C2–C5 were not planned (owner decision, shortened route). No local model was installed or evaluated. This is a deferral, not a measured no-go |
| 4. External LLM calls impossible, with tests per layer | **Met:** C1 (S17), tests per layer |
| 5. Numbers link to reports; missed and deferred items stated | **Met** in the README and CASE_STUDY (`copilot_v0` miss stated; no end-to-end result) |
| 6. README, case study and video published; CI recorded | **Partly met.** README and case study are written. **Video deferred by the owner**, to be recorded later. Publication and the **first GitHub Actions run are pending** until the owner pushes. *Update (2026-12-21):* pushed as `0647206`; first CI run **passed** (owner-reported; counts not recorded). Only the video remains, deferred |
| 7. Owner approves the phase gate | ~~Pending~~ **Met: approved by the owner on 2026-12-21** |

**Completed:** 9.0, A3, A4, A5, C1, B1–B3, F2 (MIT adopted, ADR-051), E2.

**Accepted with limitations:**
- A1 and A2: evidence gaps; E2 later kept the collected list.
- B4: walkthrough passed (4.1–4.8). 4.5, 4.6 and the exclusion rest on the owner's report; computer restart not tested.
- F1: no screenshots.
- F3: `cd`, `tatus` and `tatus --short` removed with the owner's approval (2026-12-21); the three review artifacts kept; the ignored dump not moved.
- F4: first GitHub run passed (owner-reported, 2026-12-21); its counts are not recorded.
- E1: the freeze is of an uncommitted working tree.
- F5: trial stopped before seeding and the browser demo.
- F6: script only; video deferred by the owner.

**Deferred or not planned:**
- C2–C5: local LLM selection and evaluation.
- D1–D2.
- E3: `copilot_v2`.
- E4–E5: `system_v1` end-to-end evaluation and the performance profile.
- E6: scorecard.

None of these results exists.

**Owner actions to close Phase 9, in order:**
1. ~~Approve or reject removing `cd`, `tatus` and `tatus --short`.~~ **Done (2026-12-21):** approved and deleted; the deletions are unstaged and go into the commit. The review artifacts are kept.
2. ~~Complete DEMO.md §4.5–4.8 in a browser~~ **Done (2026-12-21):** all eight steps passed, including the exclusion (owner's report).
3. ~~Commit all Phase 9 work, then recompute `code_digest()` and compare with `a66c0f54…`~~ **Done:** `0647206`; digest identical.
4. ~~Push, then record the first GitHub Actions run~~ **Done:** pushed; first run passed (owner-reported; counts not recorded).
5. **Optional, deferred by the owner:** record the video from RECORDING_SCRIPT.md (adding the approve-and-export step) and link it in README.
6. ~~Approve or reject the Phase 9 gate.~~ **Done: approved by the owner (2026-12-21).**

**Publication and resume checklist:**
- [x] `git status` reviewed; no `.env`, dumps, `data/demo/` or evidence folders staged (pre-commit review, 2026-12-21).
- [x] `cd`, `tatus` and `tatus --short` decided (F3): removed with the owner's approval on 2026-12-21. Review artifacts kept.
- [x] Commit (`0647206`); code digest recomputed and identical (`a66c0f54…`).
- [x] Push to GitHub; first CI run green (owner-reported). Counts not recorded: the run could not be inspected from here.
- [x] Browser walkthrough 4.1–4.4 recorded in DEMO.md (2026-12-21).
- [x] Browser walkthrough 4.5–4.8 (2026-12-21): passed. 4.5, 4.6 and the exclusion owner-reported; 4.7 prepare, approve and export and 4.8 confirmed in the database.
- [ ] *(Optional, deferred by the owner)* Video recorded and linked in README; it shows only `medimind_demo`.
- [ ] Repository description and topics set on GitHub; README and CASE_STUDY read once more.
- [ ] Resume line points to the case study; claims stay within its measured results (synthetic data, no end-to-end accuracy number).

## 11. Out of scope

- Public hosting, authentication, multi-user support, encryption at rest and row-level security.
- Real patient data, and hospital or device integrations.
- Diagnosis, advice, interpretation, or automatic conflict resolution.
- External LLM providers, hosted tracing and model fine-tuning.
- LLM extraction, routing, retrieval, tool choice or citation selection.
- New document types, new agents, a new front-end framework, or background workers.
- Migration 0006 on `medimind`, and `agentic_workflows_v3`.
- The accepted or deferred items L1, L3, L4, L5 and REL-F3 (ADR-049, RELIABILITY.md).

## 12. Review of the Proposed ADRs

**Recommendations only. No status changes in Task 9.0.** Each needs its own owner decision.

| ADR | What the repository shows | Recommendation |
|---|---|---|
| 007 Router and SQL tools | The tools and the ban on text-to-SQL are built. Rules, not an LLM, choose the tool (ADR-041) | Accept, amended by ADR-041 |
| 008 Grounding check | Built. Text that cannot be located is never stored (ADR-037) | Accept as refined |
| 011 Narrow LangChain | Never added directly. `langchain-core` is installed through LangGraph, and a test bans direct imports | Leave Proposed. Reconsider after C1; ADR-049 deferred this |
| 017 Custom evaluation, RAGAS optional | The custom tools are used throughout. RAGAS was never added | Accept |
| 021 Class-table inheritance | Built in migration 0002 and used by every fact type | Accept |
| 027 Checkpoint after Phase 5 | The demo data and video were not produced then. F1 and F6 deliver them later | Mark superseded by ADR-050 when F1 closes |

## 13. Effort

Estimates, not commitments. Coding and documentation would be done by Claude Code, so its time is separate from computer time and the owner's time. Fixing unknown defects from A2–A4 is not included.

| Workstream | Claude Code | Computer time | Owner |
|---|---|---|---|
| A | 5–15 min | Integration suite: no recorded duration | 1 h |
| B and F1 | 15–30 min | 5–10 min to parse about 25 pages | 2 h |
| C | 20–40 min | Unknown until C3 | 4–5 h |
| D | 10–15 min | Test runs | 1 h |
| E | 5–15 min | 30–60 min to parse 161 pages; LLM and question runs extra | 2–3 h |
| F2–F6 | 15–25 min | CI: unknown | 4–5 h |

Parsing time uses the recorded 10 s per native page and 20 s per scanned page. The owner's time is a rough judgement, and reviewing one task at a time will set the calendar.

## 14. Open questions

1. When should `SUMMARY.md` and `docs/PROGRESS.md` record Task 9.0? CLAUDE.md asks for both, and the owner chose to review them separately. `docs/PROGRESS.md` also still says that Phase 8 is not committed.
2. Is the limited benefit of a wording-only LLM (§5.4) still worth workstream C? This is best decided before C1.
3. Which limits define a go in C3? They are set before the run.
4. What should happen with the Proposed ADRs (§12)?
