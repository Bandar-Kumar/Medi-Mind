# Roadmap

> **Status:** The 10-phase sequence was set in the master project brief. Adjustments marked ⚙ reference their ADRs in [DECISIONS.md](DECISIONS.md). **Durations are estimates, assuming full-time work that includes learning time. They are not deadlines.** Task-level detail is in [IMPLEMENTATION_PLAN.md](IMPLEMENTATION_PLAN.md).

## Strategy

- **Vertical slice first ⚙ (ADR-019).** Phases 2–5 deliver **lab reports end to end**: upload → extract → store → trend → cited answer. Phase 6 then broadens to other document types.
- **Evaluation from the start ⚙ (ADR-010).** Ground-truth synthetic data and the evaluation harness start in Phase 1. Every AI phase reports measured metrics. Phase 8 runs the final held-out evaluation.
- **The UI grows with each phase.** Every phase adds its own Streamlit page. Phase 9 polishes the UI, but the UI is not first built there.
- **Portfolio checkpoint at the MVP ⚙ (ADR-027, Proposed).** At the end of Phase 5, the project is presentable: demo mode, a README with measured results, and a walkthrough video. Job applications can start then.

## Estimated timeline (full-time)

| Phase | Estimate | Cumulative |
|---|---|---|
| 1 Foundation | 4–5 days | ~1 week |
| 2 Document intelligence | 5–7 days | ~2.5 weeks |
| 3 Clinical extraction | 8–10 days | ~4.5 weeks |
| 4 Longitudinal | 4–5 days | ~5.5 weeks |
| 5 Hybrid RAG + portfolio checkpoint | 10–14 days | **~7–8 weeks (MVP)** |
| 6 Healthcare features | 7–10 days | ~10 weeks |
| 7 LangGraph | 5–7 days | ~11.5 weeks |
| 8 Evaluation and security | 5–7 days | ~13 weeks |
| 9 Final polish and deployment | 4–5 days | **~14 weeks** |

These estimates will be revised with actual progress after Phase 1.

## Phases

| # | Phase | Objective | Depends on | Milestone | Effort | Introduces |
|---|---|---|---|---|---|---|
| 0 | Product planning and system design | Agree on scope, architecture, data model, evaluation | — | Eight docs approved | S | `docs/` |
| 1 | Development environment and project foundation | Reproducible environment, **database baseline ⚙ (ADR-020)**, config, logging, tests, synthetic generator v0, evaluation skeleton | 0 | `pytest` passes; database migrates; shell UI runs | M | `pyproject.toml`, `docker-compose.yml`, `app/core`, `app/records`, `app/ui`, `migrations/`, `evals/` |
| 2 | Medical document intelligence | Upload → parsed pages, classification, duplicates, identity check | 1 | Synthetic lab reports parsed with page provenance | M | `app/ingestion`, `app/services` |
| 3 | Structured clinical extraction | Grounded, normalized lab observations with review status | 2 | Extraction F1 reported on the dev set | L | `app/extraction`, `app/llm`, fact tables |
| 4 | Database and longitudinal intelligence | Timeline, trends, comparisons between dates (deterministic) | 3 | **First vertical slice complete** | M | `app/longitudinal` |
| 5 | Advanced hybrid RAG | Router, SQL tools, hybrid retrieval, reranking, citations, abstention | 4 | Ablation and retrieval metrics reported; **MVP** | L | `app/retrieval`, `app/answering`, `chunks` |
| 6 | Healthcare intelligence features | Prescriptions and discharge summaries; medications, allergies, conflicts, comparison | 5 | Conflict precision and recall reported | L | Conflict tables |
| 7 | LangGraph workflows | Appointment preparation with retries, human review and export | 6 | Graph tested path by path | M | `app/workflows` |
| 8 | Evaluation, security and reliability | Final held-out evaluation, security tests, hardening | 7 | Evaluation report published | M | — |
| 9 | Frontend integration, deployment and portfolio documentation | Polish, demo mode, hosting, write-up | 8 | Public synthetic-only demo | M | — |

> **Phase 3 status (2026-11-17):** implemented under [PHASE_3_PLAN.md](PHASE_3_PLAN.md) with rule-based extraction instead of the LLM-first outline (ADR-037); extraction metrics measured on dev and held-out; database acceptance pending (Docker unavailable). The phase gate needs the owner's approval.
>
> **Update (2026-11-18):** Phase 3's PostgreSQL acceptance passed. **Phase 4** was implemented on the owner's instruction under [PHASE_4_PLAN.md](PHASE_4_PLAN.md) (ADR-039): timeline, trends, date comparison, derived duplicates, conflict presentation. Its pre-registered targets were met on dev and held-out (`longitudinal_v0`; synthetic, not blind). Both phase gates still need the owner's approval.

> **Phase 5 (2026-11-18):** implemented on the owner's instruction under [PHASE_5_PLAN.md](PHASE_5_PLAN.md) (ADR-040): R1.8 completed (lexical selected; held-out run once), deterministic router, allowlisted SQL tools, extractive answers with deterministic citation validation, Copilot page, `copilot_v0` evaluation (held-out run once; citation-precision target missed). LLM provider evaluation (ADR-024) **blocked**: no credentials or local model server. Awaiting the owner's review; the portfolio checkpoint items (demo seed, video) are not done.

> **Phase 5 remediation (2026-11-18, ADR-041):** rules-based routing confirmed; unrecognised test names abstain; `copilot_v1` held-out (new patients) run once. LLM provider evaluation still deferred. See PHASE_5_PLAN §12.

> **Phase 6 (2026-11-18):** implemented on the owner's instruction under [PHASE_6_PLAN.md](PHASE_6_PLAN.md) (ADR-042). It covers:
> - prescriptions, discharge summaries, consultation notes, medical-history records, allergy records and imaging reports;
> - medications, allergies and events with exact provenance (rule-based, no model);
> - additive migration 0005;
> - document comparison and derived clinical conflicts;
> - records Q&A behind the Phase 5 gate;
> - a Clinical records page;
> - the `clinical_v1` evaluation.
>
> Measured results are in [PHASE_6_EVALUATION.md](PHASE_6_EVALUATION.md). The phase gate needs the owner's approval.

> **Phase 8 (2026-12-16): closed with documented deferrals** (ADR-049). It is not fully verified.
> - **Run:** the default suite on 2026-12-14 (2,681 passed, 0 failed, 373 deselected).
> - **Not done:** the final held-out evaluation named in the table above, the PostgreSQL integration checks, the performance profile and the dependency audit.
>   - *Update 2026-12-16 (Phase 9 Task A2):* the PostgreSQL integration checks have since run: 307 passed, 0 failed, 1 skipped. The held-out evaluation, the performance profile and the dependency audit are still not done.
> - **Gate:** the owner amended the original exit criteria ([PHASE_8_PLAN.md](PHASE_8_PLAN.md) §17a). Gates 1 and 2 below are met only as amended.
>
> **Phase 9 is not authorized.** *(Written at Phase 8 closure; it no longer describes the current state. See the Phase 9 note below.)*

> **Phase 9 planning (2026-12-16):** the plan is [PHASE_9_PLAN.md](PHASE_9_PLAN.md), with decisions in ADR-050.
> - **Authorized and run (2026-12-16):** Task 9.0 (planning documentation, completed), then Tasks A1 (database target check) and A2 (PostgreSQL integration suite: 307 passed, 0 failed, 1 skipped). The acceptance evidence for A1 and A2 is incomplete; see [PHASE_9_PLAN.md](PHASE_9_PLAN.md) §1. *When this note was first written, only Task 9.0 was authorized.*
> - **Not authorized:** A3 and every later task. Each needs its own approval.
> - *Update (2026-12-21):* the later Phase 9 tasks were authorized in owner-approved batches and run. **The owner approved the Phase 9 gate on 2026-12-21; Phase 9 is closed with documented deferrals** ([PHASE_9_PLAN.md](PHASE_9_PLAN.md) §10a).
> - **Milestone change:** for Phase 9, ADR-050 replaces the "Public synthetic-only demo" in the table above with a local synthetic demo and a recorded walkthrough. The table is kept as originally written.

## Phase gates

A phase is complete only when:
1. its acceptance criteria are met;
2. its tests pass;
3. its docs and `PROGRESS.md` are updated;
4. the owner approves.

Future phases are not started early.
