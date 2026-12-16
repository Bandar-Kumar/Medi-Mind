# Failure analysis (Phase 8, WS6)

> **Update (2026-12-16):** Phase 8 is closed with documented deferrals ([ADR-049](DECISIONS.md)). `agentic_workflows_v2` is superseded and was never evaluated; the `system_v1` evaluation and the performance profile are deferred. FA-10 is closed, and FA-11 is new.
>
> **Status (2026-12-10):** seeded from the frozen reports and from Phase 8 build findings. The `system_v1`, `agentic_workflows_v2` and performance runs have **not** happened. Their sections are placeholders, and no failure is reported for them yet. The numbers here are copied from the reports named in [EVALUATION_REPORT.md](EVALUATION_REPORT.md) §2.

Each entry gives:
- what was observed;
- where it was observed;
- the cause, as far as it is known (unknown causes are marked so, not guessed);
- what was done about it;
- what remains open.

## Evaluation-process findings

### FA-1: Earlier held-out markers are check-then-write, not atomic
- **Observed:** every earlier runner checks `exists()` on a `.done` marker, then writes it. They differ in when they write it:
  - **Before evaluating:** classification, extraction, identity v0/v1, clinical and workflows v1. A crash consumes the split with no report.
  - **After the reports:** retrieval, copilot v0/v1 and longitudinal. A crash between writing the reports and writing the marker would allow a second run that overwrites them.
  - **No held-out split:** `clinical_safety_v1` is a regression suite.
- **Cause:** a simple marker pattern, with no lock and no state machine.
- **Action:**
  - The earlier runners are **not changed**. Their held-out splits are complete, and changing frozen tooling gains nothing (ADR-047).
  - The new versions use `evals/heldout_guard.py`: an atomic lock, recorded states, persisted partial results, completion only after the report hashes are verified, and owner-only recovery.
  - The inventory is embedded in `evals/scorecard.py` (`GUARD_INVENTORY`).
- **Open:** none for the earlier suites. All their markers are present, and the reports exist once each.

### FA-2: `agentic_workflows_v1` no longer describes the current code
- **Observed:** the v1 held-out ran on code digest `41f0cf55…`. LangGraph orchestration was added afterwards (ADR-046).
- **Action:** `agentic_workflows_v2` was built to re-measure the current code (EVALUATION_REPORT §3.2).
- **Open:** ~~the v2 run (pending verification).~~ *2026-12-16:* still open. v2 is superseded and was never evaluated (FA-11), and v3 is deferred. No evaluation covers the current workflow code.

### FA-3: Value-free gold repeats across dataset versions
- **Observed (2026-12-10, at the first `agentic_workflows_v2` build):** `evals/independence.py` refused the build. Three v2 gold fingerprints equalled v1 gold:
  - `validation` in both splits;
  - `identity` with a mismatch count of 1.
- **Cause:** these scenarios' expected output holds only template IDs, keys and counts, with no values. Fresh names and dates therefore cannot make the gold differ.
- **Action:**
  - **Before anything was frozen:** a control lab document was added to v2's validation scenarios, and a new mismatch count used for identity.
  - **Observation scenarios:** the held-out observation scenarios now select different sections, so their gold differs from dev.
  - **Evidence:** the refused staging output is kept in `evals/work/agentic_workflows_v2/refused-build-1/`.
- **Lesson:** fresh values do not make a scenario structurally new. v2 states that it is not structurally independent of v1.

### FA-11: `agentic_workflows_v2` gold describes behaviour that was later corrected
- **Observed (2026-12-16, by reading the source; v2 was never run):** three scenarios per split conflict with the current code.
  - **W14:** XD12/XH12 expect "none found" for medications that only await review (observation #1). XD14/XH14 expect the status question of an excluded medication to stay (observation #3).
  - **Not W14:** XD04/XH04 (`review_and_family`) expect the same "none found" line as XD12/XH12.
- **Cause:** v2 was frozen before observations #1–#3 were fixed. XD04/XH04 come from a v1 scenario builder that v2 reuses unchanged.
- **How it was missed:** the default suite stayed green because the v2 unit tests check the gold only, and never compare it with the composer. The first review looked at W14 only and missed XD04/XH04.
- **Action:** v2 stays frozen and is superseded. No gold was edited. Nothing was measured; the expected effect is in EVALUATION_REPORT §3.2, marked as inference.
- **Open:** `agentic_workflows_v3` with corrected gold, deferred (ADR-049).
- **Lesson:** fix known behaviour issues before freezing a dataset that pins them.

## Model and rule failures seen in the frozen reports

### FA-4: Copilot citation precision (`copilot_v0`)
- **Observed:** held-out citation precision **0.6054** against a target of ≥ 0.95, over 103 questions. Every other `copilot_v0` target was met.
- **Action:** the Phase 5 remediation (ADR-041) changed routing and the patient vocabulary, abstains on unrecognised test names, and relevance-gates passages. `copilot_v1`, on fresh questions, measured citation precision 1.0 over 167 questions.
- **Open:** `system_v1` E11 re-measures citation precision end to end (pending).

### FA-5: Retrieval abstention recall (`lab_v0`, R1.8)
- **Observed:** abstention recall **0.375** (precision 1.0) over 92 questions. MRR was 0.8909 and Recall@5 0.9706.
- **Cause (documented, DECISIONS.md ADR-040):** R1.8 selected `lexical` retrieval with **no abstention threshold** (frozen `dev_selection.json`). The recorded trade-off is "no calibrated abstention threshold for lexical", so an unanswerable question that matches some words still returns pages.
- **Action:** accepted as a known weakness (PHASE_5_PLAN). The copilot adds its own abstention gates: it abstains on unrecognised test names and relevance-gates passages (ADR-041). E14 in `system_v1` is reported only, with no target.

### FA-6: Classification abstention (`doctype_v0`)
- **Observed:** accuracy 0.9643, unknown rate 0.0357 and decided accuracy 1.0, over 28 documents. One document was left `unknown`, and no document was misclassified.
- **Cause:** the rule score fell below both thresholds. Abstaining is the designed outcome when evidence is weak.
- **Open:** none. The sample is small.

### FA-7: Identity checks that stay `unknown` (`identity_v1`)
- **Observed:** unknown rate **0.3214** over all 336 document–profile pairs. There were 0 false matches on swapped profiles and 0 own-profile false mismatches.
- **Cause:** by design, a check stays `unknown` when a document lacks enough identifiers. `unknown` never blocks indexing, and the timeline labels it.
- **Open:** none (identity rules v2 unchanged).

### FA-8: Extraction completeness on harder documents (`extract_v0`)
- **Observed:**
  - **All documents:** fully-correct recall 0.9058 and entity recall 0.9843.
  - **Native documents:** fully-correct recall 1.0.
  - **Hard gates:** all 0.
- **Cause:** not analysed in Phase 8. The per-group breakdown is in `evals/reports/extract_v0/extraction_heldout_lab-rules-2.md`.
- **Open:** `system_v1` E4–E9 measure fields end to end, including raster scans (pending).

### FA-9: Ambiguous-date review load
- **Observed:** 129 of 394 extracted dev facts (32.7%) carry `ambiguous_date` (Q12, DECISIONS.md).
- **Action:** the owner decided to keep the review flag (2026-11-18).
- **Effect on `system_v1`:** gold marks such facts `needs_review` (E9), and `lab_value` questions are asked only about reports with unambiguous dates.

## Known behaviours pinned, not fixed

### FA-10: Phase 7 observations #1–#3 (prep composer)
> **Closed.** All three were fixed after this entry was written (`compose-2`, `templates-3`), with unit tests in `tests/test_workflows_domain.py`:
> - #1: a section that is empty only because its items await review now says so;
> - #2: the wording is now "First documented in the records considered for this summary";
> - #3: excluding a medication also removes its status question.
>
> The effect on the v2 gold is in FA-11. The original entry follows.

These were recorded in PHASE_8_PLAN WS0 §9a:
- a review-only medication section shows a gap notice;
- an earlier out-of-window mention does not stop an in-window fact from being "first";
- excluding a medication line keeps its status question.

The behaviour was **not changed** in Phase 8. W14 pins the current behaviour, so any unreviewed change is caught. Whether to change it is an owner decision (PHASE_8_PLAN Status).

## Pending (deferred by owner decision, 2026-12-16; filled only if the runs happen)

- **`system_v1` dev and held-out:** failures by metric E1–E18, with document- and question-level IDs from the partial and final reports. Counts and IDs only, never content.
- ~~**`agentic_workflows_v2`:** scenarios that are not exact, and failing mutations.~~ Superseded; will not be run (FA-11).
- **Performance:** stages above expectation, and the parse-time distribution.
