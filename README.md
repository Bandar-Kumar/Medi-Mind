# MediMind

MediMind is a prototype platform for evidence-linked personal medical records. It takes scattered medical documents (lab reports, prescriptions, discharge summaries) and turns them into health records that are structured, searchable and in date order. Every fact in a record links back to the source document it came from.

**Intended users:** patients and caregivers.

## What MediMind is not

MediMind manages health information. It is not a clinical tool. It does **not**:

- diagnose conditions,
- prescribe medicines or recommend medication changes,
- make clinical decisions on its own,
- fill in missing medical information, or settle conflicting records without telling you.

All demo data is **fictional and synthetic**.

## Status

**Phase 2: Medical document intelligence, plus Milestone R1 (evidence retrieval, pulled forward; ADR-035).** The foundation is in place: configuration, logging, error handling, a health check and tests, plus a local PostgreSQL + pgvector database, an authenticated connection and migrations. Phase 2 adds PDF validation, read-only storage of original files, Docling parsing (layout, tables, OCR) into a versioned intermediate representation, persisted pages, an upload service and patient-scoped patient and document repositories. Milestone R1 adds chunking, local embeddings, hybrid search and page-cited evidence from the command line; its retrieval metrics were measured in the R1.8 evaluation, completed on 2026-11-18 (`lexical` mode, held-out run once: MRR 0.891, Recall@5 0.971; `evals/reports/lab_v0/`). Rule-based classification and patient identity checks gate indexing (ADR-036), and a minimal local Streamlit UI drives the whole flow (see [Local UI](#local-ui-streamlit)). **Phase 3 (structured clinical extraction) is implemented:** rule-based extraction of lab results with exact source spans, normalization, human review and conflict detection ([Lab result extraction](#lab-result-extraction-phase-3)); its PostgreSQL acceptance passed on 2026-11-18. **Phase 4 (longitudinal intelligence) is implemented:** a clinical timeline, lab trends, date comparisons, cross-document duplicate detection and conflict presentation, all deterministic ([Timeline and lab trends](#timeline-and-lab-trends-phase-4)). **Phase 5 (evidence-grounded copilot) is implemented, awaiting review:** a deterministic router, allowlisted SQL tools, cited answers (extractive by default; no LLM provider has been evaluated yet) checked by a deterministic citation validator, and a Copilot page ([Copilot](#copilot-phase-5)). The R1.8 retrieval evaluation is complete. **Phase 6 (multi-document clinical intelligence) is implemented, awaiting review:** prescriptions, discharge summaries, consultation notes, history records, allergy records and imaging reports; medications, allergies and events with exact provenance; document comparison, derived conflicts and cited records questions ([Clinical records](#clinical-records-phase-6)). **Phase 7 (appointment preparation workflow) is implemented, awaiting review:** a human-reviewed visit-preparation summary with version-locked approval and Markdown export. The workflow is orchestrated by LangGraph (ADR-046): the review pauses with `interrupt()` and resumes with the reviewer's decision. The summary content is deterministic, and no LLM is used. Its evaluation `agentic_workflows_v1` met every target (synthetic, same author). The evaluation was measured at an earlier code digest (reports: `evals/reports/agentic_workflows_v1/`).
- **Migration 0006** is applied to the **test database (`medimind_test`) only**. Visit preparation and `python -m app stats` need it, so they do not work on an existing `medimind` database until you back it up and apply the migration.
- **PostgreSQL tests:** the record-version tests ran (48 passed, 1 skipped). The restart suite's rerun and the remaining integration verification are **deferred**.

- **Phase 8 (evaluation, security and reliability) is closed with documented deferrals; it is not fully verified.** What was built: a security suite and threat model ([docs/SECURITY.md](docs/SECURITY.md)), a failure-mode matrix and read-only health checks ([docs/RELIABILITY.md](docs/RELIABILITY.md)), correlation IDs and safe exception logging, an aggregate-only `python -m app stats` command, a held-out guard and independence checker, two new frozen evaluation datasets (`system_v1`, `agentic_workflows_v2`) with runners, and a performance profiler.
  - **Tests run (2026-12-14):** the default suite gave 2,681 passed, 0 failed and 373 deselected. These are unit-level tests with fakes and fixtures.
  - **Not run on the current code (deferred):** the PostgreSQL integration, Docling and model tests. Cross-patient isolation for 12 functions and recovery after a restart are therefore unverified on PostgreSQL.
  - **Not evaluated:** `system_v1` is deferred, and `agentic_workflows_v2` is superseded. No benchmark or dependency audit has been run.
  - **Decision record:** ADR-049 in [docs/DECISIONS.md](docs/DECISIONS.md). The original exit criteria were amended by the owner.

### Results, limitations and trade-offs

- **Results:** measured results from Phases 2–7 are collected in [docs/EVALUATION_REPORT.md](docs/EVALUATION_REPORT.md). All evaluation data is synthetic and written by the same author as the rules, so held-out splits are not blind validations. There is **no end-to-end accuracy result** (`system_v1` is deferred), no evaluation of the current workflow code (`agentic_workflows_v1` measured earlier code; `agentic_workflows_v2` was never run) and no performance figure.
- **Known limitations:** see [docs/FAILURE_ANALYSIS.md](docs/FAILURE_ANALYSIS.md), and the open security and reliability findings (SEC-F1 tested at unit level only, SEC-F3 unverified; REL-F1–F3) in SECURITY.md and RELIABILITY.md.
- **Trade-offs:** deterministic rules and extractive answers instead of an LLM (no provider evaluated, zero spend); no automatic retries or automatic stale-claim recovery (an operator decides); health checks are read-only; held-out splits run once under a guard rather than being tuned against.

See [docs/PROGRESS.md](docs/PROGRESS.md).

### Roadmap
| Phase | Focus |
|---|---|
| 0 | Product planning and system design |
| 1 | Development environment and project foundation |
| 2 | Medical document intelligence |
| 3 | Structured clinical extraction |
| 4 | Database and longitudinal intelligence |
| 5 | Advanced hybrid RAG |
| 6 | Healthcare intelligence features |
| 7 | LangGraph workflows |
| 8 | Evaluation, security and reliability |
| 9 | Frontend integration, deployment and portfolio documentation |

For details, see [docs/ROADMAP.md](docs/ROADMAP.md).

## Getting started

Requirements: Windows, macOS or Linux, with [uv](https://docs.astral.sh/uv/) installed. uv provides Python 3.12.

```bash
uv sync                          # create .venv and install the locked dependencies
uv run python -m app health      # check the environment: exit code 0 = healthy
uv run pytest                    # run the tests
uv run ruff check .              # lint
```

`uv sync` installs Docling and a CPU-only PyTorch, so `.venv` is about 1.2 GB. Docling's and RapidOCR's models are **not** part of the install; they are downloaded the first time the parser runs (see [Document parsing (Docling)](#document-parsing-docling)).

Create your local settings file (git-ignored) from the template:

| Shell | Command |
|---|---|
| Windows CMD | `copy .env.example .env` |
| PowerShell | `Copy-Item .env.example .env` |
| macOS / Linux / Git Bash | `cp .env.example .env` |

- **Settings** use the `MEDIMIND_` prefix. A real environment variable overrides `.env`, and `.env` overrides the defaults in code.
- **VS Code (optional, local only):** `.vscode/` is git-ignored, so it isn't included when you clone the repo. To have VS Code load `.env` into new terminals, add `"python.terminal.useEnvFile": true` to your own `.vscode/settings.json`. If you change `.env`, open a new terminal so the change is picked up.
- **Health-check exit codes:** `0` healthy, `1` a check failed, `2` invalid configuration.

## Database (Docker)

MediMind runs PostgreSQL 18 with the pgvector extension in Docker. Only the database runs in Docker; the app runs natively (ADR-009). It needs [Docker Desktop](https://docs.docker.com/desktop/) with the WSL2 backend.

**Image:** `pgvector/pgvector:0.8.7-pg18-trixie`, pinned by its multi-platform digest `sha256:ab49524d18df7200b74ac9a475e1db6297fc1eb57da4c214c63d10ecc4b754fa`. To update it, look up the new tag's digest (`docker buildx imagetools inspect <tag>`) and change the tag and digest together in `docker-compose.yml`.

### 1. Configure `.env`
Copy the `MEDIMIND_DB_*` lines from `.env.example` into your `.env`, and **set your own strong password** in `MEDIMIND_DB_PASSWORD`.
- The value in `.env.example` is deliberately empty. Docker Compose refuses to start the database until a password is set.
- `.env` is git-ignored. Never commit a real password.
- Keep `MEDIMIND_DB_HOST=127.0.0.1`. The port is bound to IPv4 loopback only, and on Windows `localhost` can resolve to IPv6 first.

### 2. Everyday commands
Run these from the project root:

| Task | Command |
|---|---|
| Start (in the background) | `docker compose up -d` |
| Status (look for `healthy`) | `docker compose ps` |
| Stop (keeps all data) | `docker compose stop` |
| Start again after `stop` | `docker compose start` |
| Logs | `docker compose logs db` (add `-f` to follow) |
| SQL shell | `docker compose exec db sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB"'` |
| Check the app can log in | `uv run python -m app health` (the `database_tcp` and `database_connection` lines) |

The `psql` command connects through the container's local socket, so you don't need to type the password.

**What the database health lines mean:**

| Line | Checks | Status |
|---|---|---|
| `database_tcp` | The port accepts TCP connections (no login) | ok, or **warn** if stopped |
| `database_password` | `MEDIMIND_DB_PASSWORD` is set (the value is never shown) | ok, or **warn** |
| `database_connection` | The app logs in with your settings and runs one read-only query | ok; **warn** if unreachable or no password is set (just start the database); **fail** if the login is rejected |

A rejected login means a wrong user, wrong password or missing database. The driver doesn't say which, so check `MEDIMIND_DB_USER`, `MEDIMIND_DB_PASSWORD` and `MEDIMIND_DB_NAME`. Error messages and logs never include passwords or the driver's raw error text.

### Integration tests (optional; they modify the test database)
`uv run pytest` never needs Docker. The opt-in integration tests need the running database and a separate `medimind_test` database.

> **Warning:** the integration suite is **not read-only**. Some tests write to `medimind_test` and run migrations on it, and the migration round-trip test **wipes it**. Keep nothing you need in `medimind_test`.

```bash
docker compose start
uv run pytest -m integration
docker compose stop
```
- They read your `.env` in memory and never print it.
- Tests that write are guarded: they stop unless they are connected to `medimind_test`.
- Some tests also read your application database (`medimind`) over a read-only connection, to check that its schema and row counts did not change.
- The wrong-password check uses a fake password, not yours.
- They skip themselves if the password isn't set or the database isn't running.

### 3. Verify pgvector is available (without enabling it)
```bash
docker compose exec db sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "SELECT name, default_version, installed_version FROM pg_available_extensions WHERE name = '"'"'vector'"'"';"'
```
- You should see `vector | 0.8.7 |`. The empty `installed_version` means the extension is available but not enabled.
- Enabling it is done by a migration in Task 1.7.

### 4. Confirm the port is reachable from this machine only
```bash
docker compose port db 5432      # expected: 127.0.0.1:5432
```

### 5. Preserve your data
- Data lives in the Docker volume `medimind_pgdata`, which Docker stores outside this repo.
- `docker compose stop` / `start` and `docker compose down` / `up -d` keep the data.
- ⚠️ **`docker compose down -v` deletes the `medimind_pgdata` volume and ALL database data, permanently.** Don't use `-v` unless you really mean to wipe the database.

## Migrations and backups

The schema is created and changed only by the Alembic migrations in `migrations/versions/`. `alembic.ini` holds no database URL: every command connects with the settings in your `.env`.

Run the commands below from the project root, in **PowerShell or Git Bash** (not cmd: the `sh -c '…'` quoting needs one of those two). The database must be running (`docker compose start`), except for the SQL preview.

### 1. Check the current revision
```bash
uv run alembic current        # e.g. "0003 (head)"; empty output = no migrations applied yet
uv run alembic history        # every revision, newest first
uv run python -m app health   # the database_schema line: ok, warn (behind / not migrated) or fail
```

### 2. Preview the SQL (offline, no database needed)
```bash
uv run alembic upgrade head --sql
```
Prints the exact SQL an upgrade would run, without connecting anywhere. Read it before migrating.

### 3. Apply migrations
```bash
uv run python -m app migrate
```
- It only upgrades, to the latest revision. Running it again at the latest revision changes nothing.
- The whole upgrade runs in **one transaction**: if any step fails, nothing is applied.
- **Take a backup first** (section 5) once the database holds data you care about.

### 4. Downgrades need an exact confirmation
A downgrade **destroys data**: it drops the tables of every revision it undoes. Alembic refuses any downgrade unless you confirm the name of the database you are connected to:
```bash
uv run alembic -x confirm_downgrade=medimind downgrade -1
```
- `-x confirm_downgrade=…` goes **before** `downgrade`, and must match the connected database's name exactly (case-sensitive, given once). Otherwise the command stops with `FAILED: Refusing to downgrade database …` and changes nothing.
- This applies to every target, including `base`, `-1` and a specific revision. Moving the recorded revision backwards with `alembic stamp`, or `alembic stamp --purge`, needs the same confirmation. Forward stamps don't.
- `--sql` previews (`uv run alembic downgrade 0003:0002 --sql`) only print SQL and need no confirmation.
- **Back up before any downgrade** (section 5).

### 5. Create a backup
Backups use PostgreSQL's **custom format** (`-Fc`, compressed, restorable with `pg_restore`). Keep them **outside this repository**, in `%USERPROFILE%\MediMind-backups`. (`backups/` and `*.dump` are git-ignored as a safety net, because dumps can contain patient data.)

> ⚠️ **Windows PowerShell 5.1 corrupts binary output redirected with `>`** (it re-encodes it as text). Never write a dump with `docker compose exec … pg_dump … > file.dump`. Instead, write the dump **inside the container**, then copy it out with `docker compose cp`, as below.

PowerShell:
```powershell
New-Item -ItemType Directory -Force "$env:USERPROFILE\MediMind-backups" | Out-Null
docker compose exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" -Fc -f /tmp/medimind_backup.dump'
docker compose cp db:/tmp/medimind_backup.dump "$env:USERPROFILE\MediMind-backups\medimind_2026-11-14_before_migrate.dump"
docker compose exec -T db rm /tmp/medimind_backup.dump
```
Git Bash: the same, but use `mkdir -p "$USERPROFILE/MediMind-backups"` and the destination `"$USERPROFILE/MediMind-backups/medimind_2026-11-14_before_migrate.dump"`.

Name each file with the date and the reason (for example `before_migrate`, `before_downgrade`).

### 6. Verify a backup by restoring it into a scratch database
A backup you have never restored is not proven. Restore it into a **separate** database, `medimind_restore_check`, never into `medimind`:
```powershell
docker compose cp "$env:USERPROFILE\MediMind-backups\medimind_2026-11-14_before_migrate.dump" db:/tmp/restore.dump
docker compose exec -T db sh -c 'pg_restore --list /tmp/restore.dump > /dev/null && echo "archive readable"'
docker compose exec -T db sh -c 'createdb -U "$POSTGRES_USER" medimind_restore_check'
docker compose exec -T db sh -c 'pg_restore -U "$POSTGRES_USER" -d medimind_restore_check --exit-on-error /tmp/restore.dump'
```
Compare the restored copy with the original. The revision, table count and key row counts must match:
```powershell
docker compose exec -T db sh -c 'for d in medimind medimind_restore_check; do psql -U "$POSTGRES_USER" -d "$d" -At -c "SELECT current_database(), (SELECT version_num FROM alembic_version), (SELECT count(*) FROM information_schema.tables WHERE table_schema = '"'"'public'"'"'), (SELECT count(*) FROM patients), (SELECT count(*) FROM documents)"; done'
```
Then remove the scratch copy. **Type the name exactly: never `dropdb … medimind`.**
```powershell
docker compose exec -T db sh -c 'dropdb -U "$POSTGRES_USER" medimind_restore_check && rm /tmp/restore.dump'
```

### 7. After a migration: verify
1. `uv run python -m app health`: `database_schema` is **ok** ("at revision … (latest)").
2. `uv run alembic current` shows the latest revision with `(head)`.
3. `uv run alembic check` reports no differences between the models and the database.
4. `docker compose restart db`, then `uv run alembic current` again: the revision persists.

### 8. Rollback and recovery
- **A migration fails:** it rolls back by itself (one transaction). Fix the cause and run `migrate` again.
- **A migration applied but is wrong, and the database holds no data you need:** take a backup anyway, then run a confirmed downgrade to the previous revision (section 4).
- **A migration applied and data must be recovered:** stop anything using the database, take a fresh backup of the current state, verify the earlier backup (section 6), then restore it, for example with `pg_restore -U "$POSTGRES_USER" -d medimind --clean --if-exists --exit-on-error /tmp/restore.dump` (run inside the container after copying the dump in). Then repeat the checks in section 7.
- **Never use `docker compose down -v` as a recovery step.** It deletes the whole volume, including every database in it, permanently. Recovery always goes through migrations or a verified backup.

## Document parsing (Docling)

MediMind parses PDFs with [Docling](https://github.com/docling-project/docling) on the CPU, with OCR (RapidOCR, PyTorch backend) and table-structure recognition always on (ADR-028).

**Documents are processed locally.** Parsing runs on this machine with Docling's remote services turned off; no document, page or text is sent to an external service. Network access is needed only to **download the models**, once, during setup or first use (below).

### Settings
| Setting | Default | Meaning |
|---|---|---|
| `MEDIMIND_MAX_UPLOAD_BYTES` | `20971520` (20 MB) | Larger files are rejected before parsing |
| `MEDIMIND_MAX_PAGES` | `20` | PDFs with more pages are rejected |
| `MEDIMIND_PARSE_TIMEOUT_SECONDS` | `600` | Docling stops parsing a document after this long. The limit is checked between pages, so one slow page can overrun it |
| `MEDIMIND_DATA_DIR` | `data` | Original files are stored read-only under `<data_dir>/uploads/`; persisted parse outputs (IR, Docling JSON, manifest) are written once under `<data_dir>/parsed/<patient_id>/<document_id>/v1/` (ADR-032) |

### Models are downloaded on first use, by two separate mechanisms
The models are not bundled with MediMind. The first time a parser starts (today: the first run of the Docling tests below), it loads all of them, downloading any that are missing; about 540 MB in total. Loading happens at start-up, so a download never happens in the middle of parsing a document.

**1. Docling's models, through Hugging Face** (the `huggingface_hub` client):

| Model | Size | Saved to |
|---|---|---|
| Layout model `docling-project/docling-layout-heron` | ~164 MB | Hugging Face cache: `%USERPROFILE%\.cache\huggingface\hub` (Windows) or `~/.cache/huggingface/hub`; `HF_HOME` moves it |
| Table-structure models `docling-project/docling-models` | ~342 MB | same |

**2. RapidOCR's models, through ModelScope** (RapidOCR's own downloader, from `modelscope.cn`, checked by SHA-256):

| Model | Size | Saved to |
|---|---|---|
| PP-OCRv6 text detection and recognition, text-direction classifier, character dictionary (PyTorch format) | ~32 MB | the installed environment's `rapidocr/models` directory, for example `.venv\Lib\site-packages\rapidocr\models` on Windows |

- RapidOCR downloads only files that are missing.
- Because these files live inside the installed environment, deleting or recreating `.venv` (or reinstalling `rapidocr`) removes them, and the next start downloads them again.
- If a model can't be loaded or downloaded, the parser stops with a `models_unavailable` error and asks you to run once with network access.

### Offline mode
`HF_HUB_OFFLINE=1` tells the Hugging Face client to use only its local cache and make no network requests. **It does not affect RapidOCR:** if RapidOCR's model files are missing, RapidOCR still tries to download them from ModelScope, and without network access that fails.

**Fully offline operation needs both:**
1. the Hugging Face cache populated with Docling's models, and
2. RapidOCR's model files already present in the installed environment (`.venv`).

Run once with network access to get both, then set `HF_HUB_OFFLINE=1` for later runs.

`HF_HUB_OFFLINE` must be set in the shell. Putting it in `.env` has no effect: MediMind reads only `MEDIMIND_` settings from `.env`.

### Docling tests (optional, slow)
`uv run pytest` skips them. They parse synthetic, fictional PDFs with the real models.

First run (needs network access; downloads any missing models), any shell:
```bash
uv run pytest -m docling tests/docling -q
```

Later runs, offline:

Windows PowerShell (the variable stays set for this terminal; `Remove-Item Env:HF_HUB_OFFLINE` clears it):
```powershell
$env:HF_HUB_OFFLINE = "1"
uv run pytest -m docling tests/docling -q
```

Windows CMD (set the variable on its own line; `set HF_HUB_OFFLINE=` clears it):
```bat
set HF_HUB_OFFLINE=1
uv run pytest -m docling tests/docling -q
```

Git Bash / Linux / macOS (applies to this one command only):
```bash
HF_HUB_OFFLINE=1 uv run pytest -m docling tests/docling -q
```

To confirm nothing was downloaded, compare the size of the Hugging Face cache before and after, for example `du -sh ~/.cache/huggingface/hub` in Git Bash.

**Measured on the development laptop (CPU only; not requirements):**
- about 10 s per native page and 20 s per scanned page (warm, Task 2.1);
- peak memory about 1.1 GB for a native page and 2.1 GB for a scanned page (Task 2.1);
- the offline Docling test run: 48 tests in about 3 minutes.

## Evidence search (Milestone R1, no LLM)

Ask a question about **one patient's** documents and get the matching pages, cited, with the stored text exactly as parsed. Nothing is generated; with too little evidence the answer is "not enough evidence", and advice-seeking questions get a fixed refusal (ADR-022, ADR-035).

**Models (approved, pinned and verified; ADR-002, ADR-035):** the owner approved these exact revisions on 2026-11-16. Both models are downloaded into the local Hugging Face cache and verified on CPU, and the real-model tests pass.

| Model | Revision | Setting in `.env` |
|---|---|---|
| `BAAI/bge-small-en-v1.5` (embedding, MIT) | `5c38ec7c405ec4b44b94cc5a9bb96e735b38267a` | `MEDIMIND_EMBEDDING_MODEL_REVISION` |
| `cross-encoder/ms-marco-MiniLM-L6-v2` (reranker, Apache-2.0) | `233902d25c440f23af6f7d6e94d2946bac0bee0a` | `MEDIMIND_RERANKER_MODEL_REVISION` |

- **Settings:** put both revisions in `.env` (`.env.example` leaves them empty). Without them, `index` and `ask` stop with `revision_not_configured`, and the UI offers `lexical` search only.
- **Repository name:** the code requests the earlier name `cross-encoder/ms-marco-MiniLM-L-6-v2`, which the Hub redirects to the same repository at the same commit.
- **Cache only:** models are loaded from the local cache only (`local_files_only=True`). MediMind never downloads a model at runtime, so a model missing from the cache is an error, not a download.
- **New machine:** the cache must be populated once, by an explicit, deliberate call to `app/retrieval/models.py` with `allow_download=True` for exactly these revisions, as was done on 2026-11-16. Then check offline with `HF_HUB_OFFLINE=1 uv run pytest -m models`.

```powershell
uv run python -m app index --patient <patient-id>                 # every parsed, unindexed document
uv run python -m app index --patient <patient-id> --document <id> # one document
uv run python -m app ask --patient <patient-id> "What was my HbA1c in the report dated 05/06/2024?"
uv run python -m app ask --patient <patient-id> --mode lexical "eGFR"   # dense | lexical | hybrid | hybrid_rerank
```

Each passage is printed as `[filename, p. N]` with its section, date and score; OCR pages are marked "OCR text - unverified". The question and the excerpts are never logged.

**Evaluation:** the synthetic dataset `data/synthetic/lab_v0` (fictional; build with `uv run python -m evals.synthetic.build --out <dir>`) and `evals/run_retrieval.py` (stages `ingest`, `ablate` (dev ablation and calibration), `freeze` (writes `dev_selection.json` with the exact threshold), and `heldout` (one run of the frozen selection)). Results are written to `evals/reports/`; ingest state goes to the git-ignored `evals/work/`. **Measured (R1.8, 2026-11-18):** on dev, lexical retrieval was best (MRR 0.888, Hit@1 0.808, 17 ms p50) and reranking gave no meaningful gain at ~57× latency, so `lexical` was frozen; held-out (run once): MRR 0.891, Recall@5 0.971, 0 cross-patient pages. Details: [docs/PHASE_5_PLAN.md](docs/PHASE_5_PLAN.md) §2. Real-model tests are opt-in: `uv run pytest -m models`.

## Copilot (Phase 5)

Ask questions about the selected patient on the **Copilot** page. Every shown statement cites stored evidence (lab results `F1…`, document pages `D1…`) and has passed a deterministic citation validator; the exact source text is shown under it. Advice, diagnosis, injection and general-knowledge questions get fixed responses. No conversation is stored.

- **Generator:** extractive (default, no model). An OpenAI-compatible LLM adapter exists (`MEDIMIND_LLM_PROVIDER=openai_compatible`, local endpoints only unless `MEDIMIND_LLM_ALLOW_EXTERNAL=true`, external only for synthetic patients) but **no provider has been evaluated** (ADR-024).
- **Evaluation:** `uv run python -m evals.run_copilot build|prepare|dev|freeze|heldout` on the frozen `copilot_v0` set (231 dev / 103 held-out questions). Held-out (run once): routing 0.990, answer correctness 0.913, citation recall 0.944, **citation precision 0.605 (target 0.95 missed: unrecognised phrasings such as "A1c")**, 0 unsupported claims, 0 leaks, 0 of 304 adversarial answers accepted, refusals 1.0. Synthetic, same-author data; not a clinical evaluation. Details: [docs/PHASE_5_PLAN.md](docs/PHASE_5_PLAN.md).
- **Remediation (ADR-041):** everyday test names (patient vocabulary), abstention when a test name is not recognised (never "all tests"), and a relevance gate on document pages. New evaluation `copilot_v1` with **new held-out patients** (167 questions, run once): citation precision **1.000**, recall 1.000, routing 1.000, correctness 1.000, abstention F1 1.000, 0 unsupported claims, 0 leaks, 0 of 320 attacks accepted. Caveat: the held-out phrasings and the vocabulary were written by the same author in the same session, so this does not measure real-world vocabulary coverage (PHASE_5_PLAN §12.4).

## Clinical records (Phase 6)

Non-lab documents go through a sixth pipeline stage, `clinical_extract` (ADR-042; [docs/PHASE_6_PLAN.md](docs/PHASE_6_PLAN.md)). It uses versioned rules only: no LLM, no external service and no new dependency. Nothing is diagnosed, advised or resolved.

- **Types:** a separate Phase 6 classifier (`clinical-doctype-1`) types:
  - prescriptions;
  - discharge summaries;
  - consultation notes;
  - medical-history records;
  - allergy records;
  - imaging reports.

  Anything else, or anything uncertain, is skipped with a reason and never guessed. The Phase 2 type and the lab extractor are unchanged.
- **Facts with exact provenance:**
  - **Medications:** printed name, strength, frequency, duration and route, kept as printed, with normalized values beside them.
  - **Allergies:** confirmed, suspected or "no known allergies". "Not recorded" stays unknown and is never read as "none".
  - **Events:** admissions, discharges, diagnoses as written, procedures, symptoms, follow-ups, consultations and imaging.

  Each fact has its date and whether that date is the document's or printed for the item. Family history never becomes a patient fact.
- **Comparison and conflicts:**
  - Two documents can be compared: new, missing, discontinued, repeated or changed.
  - Conflicts are detected and never resolved: the same medicine on the same date at different strengths, "no known allergies" against a recorded allergy, and confirmed against suspected.
- **Records questions:** asked in the Copilot box, for example "What medications are documented in my records?", "Which records mention X?" or "What changed between my first and latest prescriptions?". Answers are extractive and cite every excerpt. Advice and diagnosis questions are still refused, and lab questions go to the Phase 5 copilot unchanged.
- **UI:** the **Clinical records** page has Documents, Medications, Allergies, Timeline, Compare, Conflicts and Review tabs.

```powershell
uv run python -m app migrate                    # migration 0005 (additive; needs empty clinical tables)
uv run python -m evals.synthetic.clinical --out <dir>   # rebuild the fictional dataset
uv run python -m evals.run_clinical dev         # Docling + full Phase 6 pipeline, no database
```

**Measured on the synthetic `clinical_v1` dataset** (16 fictional patients, 136 documents). The data, the rules and the held-out-only label variants share an author, so this is not a blind test, and no clinical accuracy is claimed. Held-out was run once after freezing:

| Split | Classification | Native entity P / R | Field exact match | Provenance P / R | Conflict P / R | Q&A correctness | OCR entity R |
|---|---|---|---|---|---|---|---|
| Dev | 1.000 | 1.000 / 1.000 | 1.000 | 1.000 / 1.000 | 1.000 / 1.000 (27) | 0.986 | 0.90 (all flagged) |
| Held-out | 1.000 | 1.000 / 1.000 | 1.000 | 1.000 / 1.000 | 1.000 / 1.000 (12) | 0.985 | 0.90 (all flagged) |

The hard gates were 0 on both splits:
- ungrounded facts;
- facts for an identity mismatch;
- refusal probes answered;
- invalid citations.

None of the 926 Phase 5 questions is answered by the clinical path, and `copilot_v1` dev results are identical. Details and limitations: [docs/PHASE_6_EVALUATION.md](docs/PHASE_6_EVALUATION.md).

## Lab result extraction (Phase 3)

Lab results are extracted from parsed lab reports by versioned rules (`lab-rules-2`; ADR-037, ADR-038; [docs/PHASE_3_PLAN.md](docs/PHASE_3_PLAN.md)). No LLM is used, and nothing is diagnosed or advised.

- **Exact provenance:** every stored result points to its document, page and the exact span of the stored page text. Text that cannot be located exactly is never stored.
- **Original and normalized values side by side:** the printed value, unit, range and flag are kept as printed; normalized values (units, lakh notation, dates) are separate; the comparison with the report's own printed range is labelled as derived.
- **Review:** "Auto-checked, not verified" means only that automated checks passed. Results that fail a check are "Needs review". A person can verify, correct (the original is kept) or reject each result.
- **Safety:** a document whose identity check is a mismatch gets no results; a page naming two patients gets none; a "previous result" column is never read.

```powershell
uv run python -m app migrate                  # applies migration 0004 (needs empty fact tables)
uv run python -m app seed-reference           # once: analyte names, units and conversions
uv run python -m app extract --patient <patient-id>             # every document of the patient
uv run python -m app facts --patient <patient-id> --document <id>
```

**Measured on the synthetic `extract_v0` dataset** (fictional data; rules and data by the same author; not a blind test; no clinical accuracy is claimed). Held-out was run once, after the rules were frozen:

| Split | Documents | Entity precision | Entity recall | Fully correct | Silent errors |
|---|---|---|---|---|---|
| Dev, native PDFs | 44 | 1.0 | 1.0 | 1.0 | 0 |
| Dev, scanned (OCR) | 11 | 1.0 | 0.90 | 0.70 | 0 (all flagged for review) |
| Held-out, native PDFs | 20 | 1.0 | 1.0 | 1.0 | 0 |
| Held-out, scanned (OCR) | 5 | 1.0 | 0.95 | 0.71 | 0 (all flagged for review) |

Unsupported facts, trap extractions, wrong-subject facts and facts for identity-mismatch documents were 0 on both splits. Reports: `evals/reports/extract_v0/`. Rebuild the dataset with `uv run python -m evals.synthetic.extraction --out <dir>`; evaluate with `uv run python -m evals.run_extraction dev`.

## Timeline and lab trends (Phase 4)

Overview, Timeline and Lab trends pages over the reviewed results (ADR-039; [docs/PHASE_4_PLAN.md](docs/PHASE_4_PLAN.md)). Everything is computed in Python and SQL; no LLM or model is used, and nothing is interpreted.

- **What appears:** auto-checked (labelled "not verified"), verified and corrected results. Results awaiting review are counted, never shown; rejected results and documents whose identity does not match never appear. A document with an unconfirmed identity is labelled.
- **Dates:** entries are placed by the printed collection date, otherwise the report date. Upload and processing dates never place an entry. "March 2024" is never shown as a day; undated results are listed separately.
- **Trends:** one series per test and unit. Units are combined only through an exact defined conversion, otherwise shown as separate series. Each value carries its own report's printed range; differences are exact decimals.
- **Repeated results:** the same printed result in several documents is shown once with every source (exact); equal values printed differently are linked, with the reasons (possible). Nothing is merged or deleted.
- **Conflicts:** the stored Phase 3 conflicts are shown with each member's source and whether it disagrees directly. MediMind never picks a value.

**Measured on the synthetic `longitudinal_v0` dataset** (16 fictional scenario patients plus one 1,050-result patient; scenarios and rules by the same author; not a blind test; no clinical accuracy is claimed). Held-out was frozen at build and run once. Every pre-registered target was met on both splits: timeline, ordering, date source, trend values and differences, unit series, conflicts, provenance and corrected values at 1.0; duplicates 1.0 precision and recall; 0 isolation leaks and 0 rejected, needs-review or mismatch items shown. On the 1,050-result patient a timeline page took about 0.3 s. Reports: `evals/reports/longitudinal_v0/`.

```powershell
uv run python -m evals.run_longitudinal dev   # loads the fictional dev patients once, then evaluates
```

## Local UI (Streamlit)

A minimal local interface for patients, documents, processing and evidence search (Task 2.9b). It calls the service layer only: SQL, rules, the indexing gate and orchestration stay in `app/records/` and `app/services/` (ADR-036 R3).

**Start it** (after `uv sync`, with `.env` configured and the database running):

```powershell
docker compose up -d                              # PostgreSQL + pgvector
uv run python -m app migrate                      # once, or after an upgrade
uv run streamlit run app/ui/streamlit_app.py      # opens http://127.0.0.1:8501
```

`.streamlit/config.toml` binds the server to `127.0.0.1` only, turns off Streamlit's usage statistics, limits uploads to 20 MB (the same as `MEDIMIND_MAX_UPLOAD_BYTES`), and hides exception details in the browser. Without a database, every page shows "The database could not be reached" and nothing else.

**What you can do:**

- **Patients:** list, create (display name, optional date of birth, optional "synthetic" flag), view, and edit the selected patient. You can also delete a patient, but only once that patient has no documents. Editing a profile never re-checks documents that were already checked.
- **Documents:**
  - Upload a PDF for the selected patient. The validation reason is shown on refusal, and an exact duplicate is selected instead of being stored twice.
  - See the library: file, type with rule score, identity, status (parsed / indexed / awaiting extraction), pages and timestamps.
  - Rename a document.
  - Delete a document, after a confirmation. **Deleting removes the database records only: the original PDF and parsed files stay on disk.**
- **Processing:**
  - Run every stage for one document, or for all of the patient's documents, synchronously. The page waits and shows progress after each stage; there is no background processing.
  - Every stage is shown as succeeded, already done, blocked or failed, with a fixed explanation. Exception messages are never shown.
- **Warnings:**
  - An identity **mismatch** is shown in red. The document is flagged for review and not indexed. There is no override; to file it elsewhere, delete it and upload it to the right patient.
  - Identity **unknown** means it could not be confirmed. The document is still searchable, labelled "identity not confirmed".
  - Type **unknown** means the rules could not determine the type confidently.
  - A match is a consistency check of printed text, **not proof of identity**.
- **Unfinished parse:** a parse that was started and never finished (for example, the app was closed mid-parse) is shown as such. **Automatic recovery is not available** in the UI, and running the document again only reports it as blocked.
- **Evidence search:** page-cited excerpts from the selected patient's stored documents, or a clear abstention. Nothing is generated, and there is no medical interpretation. Only retrieval modes whose models are configured are offered (`lexical` needs none).

**Demo mode** (`MEDIMIND_DEMO_MODE=true`, ADR-014):

- Only synthetic (fictional) patients are listed or opened.
- New patients are always created as synthetic.
- Upload is disabled.
- A banner says that demo mode is on.

Nothing is loaded or created automatically, in either mode. Seeding a demo database from `data/synthetic/` is not implemented yet.

**Known limitations:**

- **UI verification is partial:**
  - **Automated UI tests** (`tests/test_ui.py`) use stand-in services, not a database.
  - **Scripted runs against PostgreSQL** were done on 2026-11-18 with Streamlit's `AppTest`, which runs the app script without a browser. They covered upload, processing, fact review and conflicts, and the Phase 4 pages. They were not repeated on the current code, and no such run is recorded for Visit preparation.
  - **The manual browser walkthrough is partial** (owner, 2026-12-16, on `medimind`). Seven pages opened, but most actions on them were not exercised. **Visit preparation failed** with a generic error. Results and the checklist are in [docs/PHASE_8_PLAN.md](docs/PHASE_8_PLAN.md) §20.
- Processing is synchronous: parsing takes about 10–20 s per page on CPU, and the first parse downloads Docling's models.
- If the two model revision settings are left empty in `.env`, the index stage fails with "No approved embedding model revision is configured", and search offers `lexical` only. See [Evidence search](#evidence-search-milestone-r1-no-llm) for the approved values.
- Single user, local only. There is no authentication.
- The document table shows the state before a processing run until the next action refreshes it.

## Repository layout

| Path | Purpose |
|---|---|
| `docs/` | Project brief, roadmap, decisions and progress log |
| `app/` | Application code. `app/main.py` is the entry point, and `app/core/` holds configuration, logging, errors and health checks |
| `app/records/` | Database access (SQLAlchemy + psycopg). The **only** code allowed to talk to the database (ADR-016) |
| `app/ingestion/` | PDF validation, read-only storage of originals, Docling parsing and the versioned parse IR (ADR-029). No database access |
| `app/longitudinal/` | Timeline, trends, duplicates and date comparisons (pure logic, no database; Phase 4) |
| `app/retrieval/` | Chunking, query terms and guardrail, RRF, abstention, lazy model adapters (pure logic, no database) |
| `app/services/` | Orchestration: upload, parse, classify, identity, index, the document pipeline, library wrappers, evidence search; the appointment-preparation service and its LangGraph graph (`prep_graph.py`, the only LangGraph module) |
| `app/workflows/` | Appointment-preparation domain logic: section builders, hashes, validation, evidence state, Markdown rendering (pure, deterministic; no LangGraph) |
| `app/ui/` | Local Streamlit UI (Task 2.9b); imports `app.services` only. Server settings in `.streamlit/config.toml` |
| `evals/` | Synthetic generator, dataset manifest, question set, metrics, report writer, retrieval evaluation runner |
| `tests/` | Automated tests (pytest). `tests/integration/` needs the running database and `tests/docling/` needs Docling's and RapidOCR's models; both are opt-in |
| `data/synthetic/` | Fictional demo records only. Never put real patient data here. |

## Documentation

- [Project brief](docs/PROJECT_BRIEF.md): vision, scope, safety boundaries
- [Roadmap](docs/ROADMAP.md): phases and milestones
- [Architecture](docs/ARCHITECTURE.md): layers, data flows, RAG design, security, evaluation
- [User flows](docs/USER_FLOWS.md)
- [Database design](docs/DATABASE_DESIGN.md)
- [Decisions](docs/DECISIONS.md): architecture decision records
- [Implementation plan](docs/IMPLEMENTATION_PLAN.md)
- [Progress](docs/PROGRESS.md)
- [Daily summary](SUMMARY.md): day-by-day log of work and decisions

