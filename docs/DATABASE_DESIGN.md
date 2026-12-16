# Database Design

> **Status: Logical design (Phase 0).** This document defines entities, key columns and rules. Physical DDL is created through Alembic migrations, phase by phase. The baseline (`patients`, `documents`) comes in Phase 1, and the clinical tables come in Phases 3–4.

## 1. Design principles

1. **Patient is the isolation boundary.** Every patient-owned row carries `patient_id`. All access goes through the patient-scoped repositories.
2. **Keep original and normalized values separate.** Raw strings are never overwritten.
3. **One fact row means one extraction from one document.** If the same real-world result appears in two documents, it is stored as two rows linked by `duplicate_group_id`. No provenance is lost.
4. **Corrections are append-only.** A user correction creates a review record. The extracted original is kept.
5. **Every derived row is versioned.** It records the extractor, prompt, model and embedding version.
6. **The database stores facts, never conclusions.** There are no diagnosis or recommendation columns.

## 2. Entity overview

```mermaid
erDiagram
    PATIENTS ||--o{ DOCUMENTS : owns
    DOCUMENTS ||--o{ PAGES : contains
    DOCUMENTS ||--o{ CHUNKS : "split into"
    DOCUMENTS ||--o{ EXTRACTED_FACTS : "source of"
    EXTRACTED_FACTS ||--o| OBSERVATIONS : "is a"
    EXTRACTED_FACTS ||--o| MEDICATION_MENTIONS : "is a"
    EXTRACTED_FACTS ||--o| ALLERGY_MENTIONS : "is a"
    EXTRACTED_FACTS ||--o| CLINICAL_EVENTS : "is a"
    EXTRACTED_FACTS ||--o{ REVIEW_DECISIONS : "reviewed by"
    CONFLICTS ||--o{ CONFLICT_MEMBERS : has
    EXTRACTED_FACTS ||--o{ CONFLICT_MEMBERS : "part of"
    ANALYTE_CATALOG ||--o{ ANALYTE_ALIASES : "known as"
    ANALYTE_CATALOG ||--o{ UNIT_CONVERSIONS : "converts"
    ANALYTE_CATALOG ||--o{ OBSERVATIONS : normalizes
    DOCUMENTS ||--o{ PIPELINE_RUNS : "processed by"
```

## 3. Why use a shared `extracted_facts` table?

Review decisions and conflicts need to point at *any* fact type. There were two options:

- **Polymorphic references** (`fact_type`, `fact_id`): the database cannot enforce foreign keys, so orphaned rows are possible.
- **Class-table inheritance** (chosen): an `extracted_facts` base table holds everything the fact types have in common (provenance, status, versions). Each subtype table uses `fact_id` as both its primary key and a foreign key to the base table. This gives real foreign keys, one place to query review status, and SQLAlchemy supports it natively (joined-table inheritance).

The cost is one join per subtype query, which is negligible at this data volume.

## 4. Tables

### 4.1 Core

**patients** (Phase 1)
`id` (UUID PK), `display_name`, `date_of_birth` (nullable), `is_synthetic` (bool, required; no database default: it must be set explicitly, ADR-033), `created_at`

**documents** (Phase 1, extended in Phase 2)
`id`, `patient_id` FK, `original_filename`, `storage_path`, `sha256` (unique per patient), `mime_type`, `page_count`, `doc_type` (enum), `doc_type_confidence`, `document_date` (nullable), `document_date_precision`, `processing_status` (`uploaded | processing | processed | failed | needs_review`), `identity_check` (`match | mismatch | unknown`), `supersedes_document_id` (nullable self-FK), `created_at`

A unique constraint on (`id`, `patient_id`) lets child tables use **composite foreign keys**. A chunk or fact then cannot claim a different patient from its document.

**pages** (Phase 2)
`id`, `document_id` FK, `page_number`, `text`, `parse_method` (`native | ocr`), `has_tables`

**pipeline_runs** (Phase 1)
`id`, `document_id` (nullable), `stage`, `status`, `started_at`, `duration_ms`, `component_versions` (JSONB), `tokens_in`, `tokens_out`, `cost_usd`, `error_kind`, `error_class`

*Correction (2026-11-17):* the error columns are `error_kind` (a fixed code) and `error_class` (a class name); no message text is stored. Migration 0004 adds `UNIQUE (id, document_id, patient_id)` as the target of the facts' run foreign keys; stage `extract` runs may be `skipped` (not a lab report).

### 4.2 Retrieval (Phase 5)

**chunks**
`id`, `patient_id`, `document_id` (composite FK with `patient_id`), `page_number`, `section`, `chunk_type` (`text | table_rows`), `content`, `embedding` (`vector(384)`), `embedding_model`, `tsv` (`tsvector`, `simple` config), `doc_type`, `doc_date`

Indexes: HNSW on `embedding`, GIN on `tsv`, B-tree on (`patient_id`, `doc_date`).

### 4.3 Extracted facts (Phases 3–6)

> **As built (2026-11-17, migration 0004; ADR-037, ADR-038, [PHASE_3_PLAN.md](PHASE_3_PLAN.md) §5):** the tables below were created by migration 0002 in Phase 1 (not in Phases 3–6). Migration 0004 adds to `extracted_facts`: `extraction_run_id` and `superseded_by_run_id` (composite foreign keys with `document_id` and `patient_id` to `pipeline_runs`), `source_locator` (`p<page>:t<table>:r<row>` or `p<page>:l<line>[:s<segment>]`), `normalizer_version`, `reference_data_version`, `quality_notes`, `superseded_at`; character offsets are required; `review_status` has no default, is never `extracted`, and `validated` has no reasons. **`validated` means only that automated checks passed** (a column comment says so). `observations` gains `effective_date_source`, `effective_time`, `time_raw`, the date's own span (`date_page_number`, `date_char_start`, `date_char_end`), the derived `ref_range_comparison` and `analyte_match`. Human corrections live in `review_decisions.corrected_values`; fact values are never updated. *Implementation notes (verified on PostgreSQL 2026-11-18):* nullable JSONB columns are mapped with `none_as_null=True`, so "no value" is SQL `NULL`, never JSON `'null'`; a colon inside a CHECK expression written as SQLAlchemy text is escaped (`\:`); a delete blocked by an `ON DELETE RESTRICT` key raises SQLSTATE `23001`.

**extracted_facts** (base table)
- **Identity and source:** `id`, `patient_id`, `document_id` (composite FK), `fact_type` (`observation | medication | allergy | event`)
- **Provenance:** `page_number`, `source_excerpt`, `char_start`, `char_end` (nullable), `bbox` (JSONB, nullable)
- **Assertion:** `assertion_type` (`direct_fact | inference | unknown`), `negated` (bool), `subject` (`patient | family | other`)
- **Status:** `review_status` (`extracted | validated | needs_review | verified | corrected | rejected`, see ADR-023), `review_reasons` (text[]: e.g. `grounding_failed`, `implausible_value`, `ambiguous_date`, `unmapped_analyte`, `unknown_unit`)
  - **Rule:** `verified`, `corrected` and `rejected` are set only by the review service, which writes a `review_decisions` row in the same transaction. A test enforces this.
- **Grouping and versions:** `duplicate_group_id` (nullable), `extractor_version`, `prompt_version`, `model_id`, `created_at`
  - *As built (2026-11-18, Phase 4; ADR-039):* `duplicate_group_id` is **not used**. Cross-document duplicates are derived at read time from the usable facts and never stored, so no fact row is updated. No migration was added in Phase 4; the longitudinal reads use the existing tables and indexes.

**observations**
- **Analyte:** `fact_id` PK/FK, `analyte_raw`, `analyte_id` FK (nullable)
- **Value:** `value_raw`, `value_num` (numeric, nullable), `comparator` (`< | <= | > | >=`, nullable), `value_qualitative` (nullable)
- **Unit:** `unit_raw`, `unit_norm` (nullable), `value_num_norm` (nullable)
- **Reference range:** `ref_range_raw`, `ref_low`, `ref_high` (nullable), `flag_as_printed` (nullable, e.g. `H`, `L`)
- **Date:** `effective_date`, `date_precision` (`day | month | year`), `date_raw`, `specimen` (nullable)

**medication_mentions**
`fact_id`, `name_raw`, `name_norm` (nullable), `strength_raw`, `dose_raw`, `route_raw`, `frequency_raw`, `duration_raw`, `instructions_raw`, `mention_context` (`prescribed | discharge_list | history | discontinued | other`), `mention_date`, `date_precision`

> This is a *documented mention* on a date. It is not a current medication list.

**allergy_mentions**
`fact_id`, `substance_raw`, `reaction_raw` (nullable), `severity_raw` (nullable), `mention_date`

"No known drug allergies" is stored as `negated = true`.

**clinical_events**
`fact_id`, `event_type` (`admission | discharge | procedure | consultation | diagnosis_documented | follow_up_instruction | other`), `description_raw`, `event_date`, `date_precision`

`diagnosis_documented` records that a document *states* a diagnosis. MediMind never generates one.

### 4.4 Review and conflicts (Phases 3 and 6)

**review_decisions** (append-only)
`id`, `fact_id` FK, `decision` (`verify | correct | reject`), `corrected_values` (JSONB), `note`, `decided_at`

**conflicts**
`id`, `patient_id`, `conflict_type` (`medication_dose_mismatch | allergy_contradiction | value_mismatch_same_date | other`), `description`, `status` (`open | acknowledged`), `detected_by_rule`, `created_at`

**conflict_members**
`conflict_id` FK, `fact_id` FK

*As built (migration 0004):* `conflicts.status` adds `closed` (with `closed_at`, `closed_reason`); history columns `analyte_id`, `effective_date`, `member_count_at_detection`; an idempotent `detection_key` (unique per patient) with `rule_version`. `description` is a template code, never values. Closed conflicts are kept as history and never reopened; deleting a document closes its conflicts (`member_deleted`) before the cascade.

### 4.5 Reference data (Phase 3)

**analyte_catalog**
`id`, `canonical_name`, `loinc_code` (nullable), `default_unit`, `plausible_min`, `plausible_max`

**analyte_aliases**
`alias` (case-insensitive unique), `analyte_id` FK

**unit_conversions**
`analyte_id` FK, `from_unit`, `to_unit`, `factor`, `offset` (default 0)

These tables are seeded from version-controlled CSV files. The MVP covers about 30–50 analytes common on Indian lab reports, including Indian and British name variants (e.g. "Haemoglobin", "Glycosylated Haemoglobin") and Indian unit spellings (`cumm`, `gm/dL`, `lakhs/cumm`). Raw units and reference ranges are always kept as printed (ADR-025).

The region profile itself (date order, digit grouping, unit spellings) is application configuration, not database data.

> **Phase 5 (2026-11-18):** no migration and no schema change. One read-only, patient-scoped repository function was added, `app/records/chunks.py::stored_chunks(patient_id, chunk_ids)`, used by the citation validator to compare a cited passage with the stored chunk. The copilot reads facts only through the Phase 4 repositories.

### 4.6 Phase 6 (migration 0005_clinical; ADR-042, [PHASE_6_PLAN.md](PHASE_6_PLAN.md) §4)

The change is additive: no table is added and no existing value changes.
- **`documents.clinical_doc_type`** (nullable): one of `prescription`, `discharge_summary`, `consultation_note`, `history_record`, `allergy_record`, `imaging_report`. Only the `clinical_extract` stage writes it, and `doc_type` (Phase 2) is never changed.
- **All three clinical subtypes** gain:
  - `date_source` (`document` = the document's own date; `stated` = a date printed for the item);
  - the date's own span (`date_page_number`, `date_char_start`, `date_char_end`, all or none, required for a dated fact).
- **`medication_mentions`** gains the normalized fields. The raw `*_raw` columns are kept, and no normalized field is ever derived from another (no route from the form, no end date from a duration):
  - `name_match` (`generic_exact | brand_alias`, paired with `name_norm`);
  - `dosage_form`;
  - `strength_value` and `strength_unit` (paired, > 0);
  - `route_norm`;
  - `frequency_per_day` (1–24);
  - `as_needed`;
  - `duration_value` and `duration_unit` (`day | week | month`, paired).
- **`allergy_mentions`** gains:
  - `allergy_status` (NOT NULL: `confirmed | suspected | none_known`);
  - `substance_norm` (NULL exactly for `none_known`);
  - `severity_norm`.

  An unknown status ("Not recorded") is **no row**.
- **`clinical_events`** gains `event_context` (NOT NULL: `encounter | history`). `event_type` is widened with `imaging` and `symptom_documented`. Family history is `subject = family`.
- **Precondition:** the upgrade raises unless the three subtype tables are empty.
- **Downgrade:** refused while any clinical fact or `clinical_doc_type` exists, on top of the database-name confirmation.
- **Clinical conflicts are not stored.** They are derived at read time (`app/clinical/compare.py`), because `_recompute_conflicts` would close any conflict whose key the observation detector does not report.
- **Verified on PostgreSQL** (`medimind_test`, 2026-11-18):
  - fresh initialization to 0005;
  - a stepwise downgrade to base and an upgrade back with an identical catalog;
  - `alembic check` with no differences;
  - the model and migration catalogs are identical;
  - the downgrade refusal with data.

## 5. Scoping and integrity rules

- Every repository method takes `patient_id` as a required argument. There is no unscoped query method.
- Composite foreign keys (`document_id`, `patient_id`) prevent rows from claiming a different patient than their document.
- Deleting a document cascades to its pages, **pipeline runs** (its processing history), chunks, facts, review decisions and conflict memberships (ADR-034). The original PDF and the parse outputs on disk are **not** deleted.
- The parent `conflicts` row has no foreign key to documents or facts, so it stays after a document deletion, status unchanged, possibly with no members, and it blocks deleting the patient (RESTRICT). Closing a conflict left with fewer than two members is planned application logic; it is not implemented yet.
- A patient can be deleted only when empty: `documents`, `pipeline_runs` and `conflicts` reference `patients` with `ON DELETE RESTRICT`, and the repository maps exactly those violations to `patient_not_empty`.
- `list_patients` and `create_patient` are the only repository functions without `patient_id` (ADR-034).
- **Tests:** For two patients, A and B, every repository and retrieval function returns only rows for the requested patient.

## 5a. Phase 7 workflow tables (migration 0006; ADR-044)

- **Migration status:**
  - `medimind_test`: **applied** on 2026-12-09.
  - `medimind`: **not applied**; deferred by owner decision (2026-12-16, ADR-049). Visit preparation and `python -m app stats` need these tables, so they do not work on `medimind` until the owner backs it up and applies the migration.
- **Tables:**
  - `patient_record_versions`: one counter per patient; cascades on patient deletion; incremented ONLY by triggers;
  - `workflow_runs`: patient RESTRICT, so workflow history makes a patient non-empty (`patient_not_empty`); at most one active run per patient;
  - `workflow_steps`, `workflow_reviews`, `workflow_drafts`, `workflow_exports`: composite FKs to the run, cascading from it.

  They hold identifiers, codes, counts and hashes only: no medical text and no export bytes.
- **Functions:** `medimind_bump_one`, `medimind_bump_pair`, `medimind_bump_record_version`, `medimind_bump_record_version_subtype`, `medimind_bump_all_on_truncate`, `medimind_guard_evidence_owner`.
- **Triggers:** four on each of the 10 evidence tables (`documents`, `pages`, `extracted_facts`, `review_decisions`, `conflicts`, `conflict_members` and the four subtype tables): an ownership guard, row increments on INSERT/DELETE and on real UPDATEs, and a TRUNCATE increment for every patient.
- **Ownership is immutable:** `patient_id` and subtype `fact_id` updates are refused.
- **Downgrade** refuses while workflow rows exist.
- **Not visible to `alembic check`:** functions and triggers. The integration test T18 checks the catalog.

## 6. Deferred or optional

- Postgres row-level security as a second isolation layer (Phase 8, optional).
- A `workspaces` or user table, only if multi-user support is ever approved (ADR-013).
- Full LOINC import: not planned. A curated subset is enough.
