"""Phase 7 appointment-preparation workflow: workflow tables, per-patient record versions,
evidence-table triggers and ownership guards

Revision ID: 0006
Revises: 0005
Create Date: 2026-11-19

Frozen once applied (docs/PHASE_7_PLAN.md §11; ADR-044): literal names and values only; it never
imports application code. Every table, constraint and index here is mirrored by
``app/records/models.py`` (the integration tests compare the catalogs). Functions and triggers are
outside SQLAlchemy's metadata; ``tests/integration/test_record_versions_integration.py`` (T18)
checks them against the evidence-table list.

ADDITIVE MIGRATION WITH A GUARDED DOWNGRADE:
- upgrade: creates six new tables, three functions and the triggers on the ten evidence tables;
  it changes no existing column, constraint or row. ``patient_record_versions`` is filled with
  version 0 for every existing patient.
- downgrade: REFUSES while any workflow row exists (it never drops workflow history silently);
  otherwise it removes everything this revision created. It is not unconditionally reversible.
  (It also needs the database-name confirmation of the downgrade guard, ADR-034.)

Version protocol (docs/PHASE_7_PLAN.md §7.1-§7.3): ``medimind_bump_one(p)`` is the single place
that increments a patient's version, at most once per patient per transaction (primary body:
``ON CONFLICT ... WHERE last_xact IS DISTINCT FROM`` the current top-level transaction id). The
first increment takes the row lock, held until the writer's transaction ends; a rolled-back
transaction or savepoint rolls its increment back with it. Row triggers call it for each owner
(OLD and NEW, ascending uuid order); TRUNCATE triggers call it for every patient in ascending
``patients.id`` order. Ownership guards reject any change of ``patient_id`` (six tables) or of a
subtype ``fact_id`` (four tables) with ``evidence_owner_immutable``.

The T10-F fallback body (``FALLBACK_BUMP_ONE_BODY`` below) is NOT installed: it is used only if the
PostgreSQL 18 tests T10/T10-N fail on ``medimind_test``, and then by a new owner decision.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0006"
down_revision: str | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OWNED_TABLES = (
    "documents",
    "pages",
    "extracted_facts",
    "review_decisions",
    "conflicts",
    "conflict_members",
)
SUBTYPE_TABLES = ("observations", "medication_mentions", "allergy_mentions", "clinical_events")
EVIDENCE_TABLES = OWNED_TABLES + SUBTYPE_TABLES
WORKFLOW_TABLES = (
    "workflow_exports",
    "workflow_drafts",
    "workflow_reviews",
    "workflow_steps",
    "workflow_runs",
)
HASH = "'^[0-9a-f]{64}$'"

BUMP_ONE = """
CREATE FUNCTION medimind_bump_one(p uuid) RETURNS void
LANGUAGE plpgsql AS $$
BEGIN
    IF p IS NULL THEN
        RETURN;
    END IF;
    INSERT INTO patient_record_versions (patient_id, version, last_xact)
    VALUES (p, 1, pg_current_xact_id()::text::bigint)
    ON CONFLICT (patient_id) DO UPDATE
        SET version = patient_record_versions.version + 1,
            last_xact = EXCLUDED.last_xact
        WHERE patient_record_versions.last_xact IS DISTINCT FROM EXCLUDED.last_xact;
END
$$
"""

# T10-F fallback (not installed; docs/PHASE_7_PLAN.md §7.3, D23). Same contract via a
# transaction-local setting marker and an unconditional upsert.
FALLBACK_BUMP_ONE_BODY = """
CREATE OR REPLACE FUNCTION medimind_bump_one(p uuid) RETURNS void
LANGUAGE plpgsql AS $$
DECLARE
    marker text := 'medimind.rv_' || replace(p::text, '-', '');
    xact text := pg_current_xact_id()::text;
BEGIN
    IF p IS NULL THEN
        RETURN;
    END IF;
    IF current_setting(marker, true) IS NOT DISTINCT FROM xact THEN
        RETURN;
    END IF;
    INSERT INTO patient_record_versions (patient_id, version, last_xact)
    VALUES (p, 1, xact::bigint)
    ON CONFLICT (patient_id) DO UPDATE
        SET version = patient_record_versions.version + 1, last_xact = EXCLUDED.last_xact;
    PERFORM set_config(marker, xact, true);
END
$$
"""

BUMP_PAIR = """
CREATE FUNCTION medimind_bump_pair(a uuid, b uuid) RETURNS void
LANGUAGE plpgsql AS $$
BEGIN
    IF a IS NULL OR b IS NULL OR a = b THEN
        PERFORM medimind_bump_one(coalesce(a, b));
    ELSIF a < b THEN
        PERFORM medimind_bump_one(a);
        PERFORM medimind_bump_one(b);
    ELSE
        PERFORM medimind_bump_one(b);
        PERFORM medimind_bump_one(a);
    END IF;
END
$$
"""

BUMP_ROW = """
CREATE FUNCTION medimind_bump_record_version() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'INSERT' THEN
        PERFORM medimind_bump_one(NEW.patient_id);
    ELSIF TG_OP = 'DELETE' THEN
        PERFORM medimind_bump_one(OLD.patient_id);
    ELSE
        PERFORM medimind_bump_pair(OLD.patient_id, NEW.patient_id);
    END IF;
    RETURN NULL;
END
$$
"""

BUMP_SUBTYPE = """
CREATE FUNCTION medimind_bump_record_version_subtype() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    a uuid;
    b uuid;
BEGIN
    IF TG_OP IN ('UPDATE', 'DELETE') THEN
        SELECT patient_id INTO a FROM extracted_facts WHERE id = OLD.fact_id;
    END IF;
    IF TG_OP IN ('UPDATE', 'INSERT') THEN
        SELECT patient_id INTO b FROM extracted_facts WHERE id = NEW.fact_id;
    END IF;
    PERFORM medimind_bump_pair(a, b);
    RETURN NULL;
END
$$
"""

BUMP_TRUNCATE = """
CREATE FUNCTION medimind_bump_all_on_truncate() RETURNS trigger
LANGUAGE plpgsql AS $$
DECLARE
    p uuid;
BEGIN
    FOR p IN SELECT id FROM patients ORDER BY id LOOP
        PERFORM medimind_bump_one(p);
    END LOOP;
    RETURN NULL;
END
$$
"""

GUARD = """
CREATE FUNCTION medimind_guard_evidence_owner() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'evidence_owner_immutable' USING ERRCODE = 'check_violation';
END
$$
"""

FUNCTIONS = (
    "medimind_guard_evidence_owner()",
    "medimind_bump_all_on_truncate()",
    "medimind_bump_record_version_subtype()",
    "medimind_bump_record_version()",
    "medimind_bump_pair(uuid, uuid)",
    "medimind_bump_one(uuid)",
)


def _triggers(table: str) -> list[str]:
    subtype = table in SUBTYPE_TABLES
    function = "medimind_bump_record_version_subtype" if subtype else "medimind_bump_record_version"
    owner = "fact_id" if subtype else "patient_id"
    return [
        f"CREATE TRIGGER trg_{table}_owner_guard BEFORE UPDATE ON {table} FOR EACH ROW "
        f"WHEN (OLD.{owner} IS DISTINCT FROM NEW.{owner}) "
        "EXECUTE FUNCTION medimind_guard_evidence_owner()",
        f"CREATE TRIGGER trg_{table}_rv_insert_delete AFTER INSERT OR DELETE ON {table} "
        f"FOR EACH ROW EXECUTE FUNCTION {function}()",
        f"CREATE TRIGGER trg_{table}_rv_update AFTER UPDATE ON {table} FOR EACH ROW "
        f"WHEN (OLD.* IS DISTINCT FROM NEW.*) EXECUTE FUNCTION {function}()",
        f"CREATE TRIGGER trg_{table}_rv_truncate AFTER TRUNCATE ON {table} "
        "FOR EACH STATEMENT EXECUTE FUNCTION medimind_bump_all_on_truncate()",
    ]


def _run_fk(table: str) -> sa.ForeignKeyConstraint:
    return sa.ForeignKeyConstraint(
        ["run_id", "patient_id"],
        ["workflow_runs.id", "workflow_runs.patient_id"],
        name=op.f(f"fk_{table}_run_id_patient_id_workflow_runs"),
        ondelete="CASCADE",
    )


def _hash(table: str, column: str, *, nullable: bool) -> sa.CheckConstraint:
    rule = f"{column} ~ {HASH}"
    return sa.CheckConstraint(
        f"{column} IS NULL OR {rule}" if nullable else rule,
        name=op.f(f"ck_{table}_{column}_format"),
    )


def _created_at() -> sa.Column:
    return sa.Column(
        "created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False
    )


def upgrade() -> None:
    op.create_table(
        "patient_record_versions",
        sa.Column("patient_id", sa.Uuid(), nullable=False),
        sa.Column("version", sa.BigInteger(), nullable=False),
        sa.Column("last_xact", sa.BigInteger(), nullable=True),
        sa.CheckConstraint(
            "version >= 0", name=op.f("ck_patient_record_versions_version_non_negative")
        ),
        sa.ForeignKeyConstraint(
            ["patient_id"],
            ["patients.id"],
            name=op.f("fk_patient_record_versions_patient_id_patients"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("patient_id", name=op.f("pk_patient_record_versions")),
    )
    op.create_table(
        "workflow_runs",
        sa.Column("id", sa.Uuid(), server_default=sa.text("uuidv7()"), nullable=False),
        sa.Column("patient_id", sa.Uuid(), nullable=False),
        sa.Column("workflow_type", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("closed_reason", sa.Text(), nullable=True),
        sa.Column("review_round", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("request", postgresql.JSONB(), nullable=False),
        sa.Column("versions", postgresql.JSONB(), nullable=False),
        sa.Column("record_version", sa.BigInteger(), nullable=True),
        sa.Column("evidence_fingerprint", sa.Text(), nullable=True),
        sa.Column("included_fp", sa.Text(), nullable=True),
        sa.Column("excluded_fp", sa.Text(), nullable=True),
        sa.Column("section_hashes", postgresql.JSONB(), nullable=True),
        sa.Column("draft_hash", sa.Text(), nullable=True),
        sa.Column("changed_sections", postgresql.JSONB(), nullable=True),
        sa.Column("error_kind", sa.Text(), nullable=True),
        sa.Column("error_class", sa.Text(), nullable=True),
        _created_at(),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "workflow_type IN ('appointment_prep')",
            name=op.f("ck_workflow_runs_workflow_type_values"),
        ),
        sa.CheckConstraint(
            "status IN ('running', 'awaiting_review', 'approved', 'rejected', 'failed', "
            "'cancelled', 'stale')",
            name=op.f("ck_workflow_runs_status_values"),
        ),
        sa.CheckConstraint(
            "closed_reason IN ('rejected', 'cancelled', 'validation_failed', 'tool_denied', "
            "'db_error', 'records_busy', 'interrupted', 'evidence_changed', 'version_changed', "
            "'source_deleted')",
            name=op.f("ck_workflow_runs_closed_reason_values"),
        ),
        sa.CheckConstraint(
            "(status IN ('rejected', 'failed', 'cancelled', 'stale')) = (closed_reason IS NOT NULL)",
            name=op.f("ck_workflow_runs_closed_reason_matches"),
        ),
        sa.CheckConstraint(
            "(status IN ('approved', 'rejected', 'failed', 'cancelled', 'stale')) "
            "= (finished_at IS NOT NULL)",
            name=op.f("ck_workflow_runs_finished_at_matches"),
        ),
        sa.CheckConstraint(
            "review_round >= 0", name=op.f("ck_workflow_runs_review_round_non_negative")
        ),
        sa.CheckConstraint(
            "record_version IS NULL OR record_version >= 0",
            name=op.f("ck_workflow_runs_record_version_non_negative"),
        ),
        _hash("workflow_runs", "evidence_fingerprint", nullable=True),
        _hash("workflow_runs", "included_fp", nullable=True),
        _hash("workflow_runs", "excluded_fp", nullable=True),
        _hash("workflow_runs", "draft_hash", nullable=True),
        sa.ForeignKeyConstraint(
            ["patient_id"],
            ["patients.id"],
            name=op.f("fk_workflow_runs_patient_id_patients"),
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_workflow_runs")),
        sa.UniqueConstraint("id", "patient_id", name=op.f("uq_workflow_runs_id_patient_id")),
    )
    op.create_index(
        "ix_workflow_runs_patient_id_created_at",
        "workflow_runs",
        ["patient_id", "created_at"],
    )
    op.create_index(
        "uq_workflow_runs_one_active_per_patient",
        "workflow_runs",
        ["patient_id"],
        unique=True,
        postgresql_where=sa.text("status IN ('running', 'awaiting_review')"),
    )
    op.create_table(
        "workflow_steps",
        sa.Column("id", sa.Uuid(), server_default=sa.text("uuidv7()"), nullable=False),
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("patient_id", sa.Uuid(), nullable=False),
        sa.Column("review_round", sa.Integer(), nullable=False),
        sa.Column("seq", sa.Integer(), nullable=False),
        sa.Column("step", sa.Text(), nullable=False),
        sa.Column("attempt", sa.Integer(), nullable=False),
        sa.Column("status", sa.Text(), nullable=False),
        sa.Column("duration_ms", sa.Integer(), nullable=False),
        sa.Column(
            "counts", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False
        ),
        sa.Column(
            "issue_codes",
            postgresql.JSONB(),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
        sa.Column("error_kind", sa.Text(), nullable=True),
        sa.Column("error_class", sa.Text(), nullable=True),
        _created_at(),
        sa.CheckConstraint(
            "status IN ('succeeded', 'failed')", name=op.f("ck_workflow_steps_status_values")
        ),
        sa.CheckConstraint(
            "seq >= 0 AND attempt >= 1", name=op.f("ck_workflow_steps_seq_attempt_positive")
        ),
        sa.CheckConstraint(
            "duration_ms >= 0", name=op.f("ck_workflow_steps_duration_ms_non_negative")
        ),
        _run_fk("workflow_steps"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_workflow_steps")),
        sa.UniqueConstraint(
            "run_id", "review_round", "seq", name=op.f("uq_workflow_steps_run_id_review_round_seq")
        ),
    )
    op.create_index("ix_workflow_steps_patient_id", "workflow_steps", ["patient_id"])
    op.create_table(
        "workflow_reviews",
        sa.Column("id", sa.Uuid(), server_default=sa.text("uuidv7()"), nullable=False),
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("patient_id", sa.Uuid(), nullable=False),
        sa.Column("review_round", sa.Integer(), nullable=False),
        sa.Column("decision", sa.Text(), nullable=False),
        sa.Column("exclusion_revision", postgresql.JSONB(), nullable=True),
        sa.Column("record_version", sa.BigInteger(), nullable=True),
        sa.Column("draft_hash", sa.Text(), nullable=True),
        sa.Column("evidence_fingerprint", sa.Text(), nullable=True),
        sa.Column(
            "decided_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "decision IN ('approve', 'reject', 'revise_exclusions', 'cancel')",
            name=op.f("ck_workflow_reviews_decision_values"),
        ),
        sa.CheckConstraint(
            "(decision = 'revise_exclusions') = (exclusion_revision IS NOT NULL)",
            name=op.f("ck_workflow_reviews_exclusion_revision_matches"),
        ),
        sa.CheckConstraint(
            "(decision = 'approve') = (record_version IS NOT NULL)",
            name=op.f("ck_workflow_reviews_record_version_matches"),
        ),
        _hash("workflow_reviews", "draft_hash", nullable=True),
        _hash("workflow_reviews", "evidence_fingerprint", nullable=True),
        _run_fk("workflow_reviews"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_workflow_reviews")),
        sa.UniqueConstraint(
            "run_id", "review_round", name=op.f("uq_workflow_reviews_run_id_review_round")
        ),
        sa.UniqueConstraint(
            "id", "run_id", "patient_id", name=op.f("uq_workflow_reviews_id_run_id_patient_id")
        ),
    )
    op.create_index("ix_workflow_reviews_patient_id", "workflow_reviews", ["patient_id"])
    op.create_table(
        "workflow_drafts",
        sa.Column("id", sa.Uuid(), server_default=sa.text("uuidv7()"), nullable=False),
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("patient_id", sa.Uuid(), nullable=False),
        sa.Column("review_round", sa.Integer(), nullable=False),
        sa.Column("manifest", postgresql.JSONB(), nullable=False),
        sa.Column("record_version", sa.BigInteger(), nullable=False),
        sa.Column("draft_hash", sa.Text(), nullable=False),
        sa.Column("evidence_fingerprint", sa.Text(), nullable=False),
        sa.Column("format_version", sa.Text(), nullable=False),
        _created_at(),
        sa.CheckConstraint(
            "record_version >= 0", name=op.f("ck_workflow_drafts_record_version_non_negative")
        ),
        _hash("workflow_drafts", "draft_hash", nullable=False),
        _hash("workflow_drafts", "evidence_fingerprint", nullable=False),
        _run_fk("workflow_drafts"),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_workflow_drafts")),
        sa.UniqueConstraint(
            "run_id", "review_round", name=op.f("uq_workflow_drafts_run_id_review_round")
        ),
    )
    op.create_index("ix_workflow_drafts_patient_id", "workflow_drafts", ["patient_id"])
    op.create_table(
        "workflow_exports",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("run_id", sa.Uuid(), nullable=False),
        sa.Column("patient_id", sa.Uuid(), nullable=False),
        sa.Column("approval_review_id", sa.Uuid(), nullable=False),
        sa.Column("record_version", sa.BigInteger(), nullable=False),
        sa.Column("evidence_fingerprint", sa.Text(), nullable=False),
        sa.Column("draft_hash", sa.Text(), nullable=False),
        sa.Column("body_hash", sa.Text(), nullable=False),
        sa.Column("content_hash", sa.Text(), nullable=False),
        sa.Column("format_version", sa.Text(), nullable=False),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "record_version >= 0", name=op.f("ck_workflow_exports_record_version_non_negative")
        ),
        _hash("workflow_exports", "evidence_fingerprint", nullable=False),
        _hash("workflow_exports", "draft_hash", nullable=False),
        _hash("workflow_exports", "body_hash", nullable=False),
        _hash("workflow_exports", "content_hash", nullable=False),
        _run_fk("workflow_exports"),
        sa.ForeignKeyConstraint(
            ["approval_review_id", "run_id", "patient_id"],
            ["workflow_reviews.id", "workflow_reviews.run_id", "workflow_reviews.patient_id"],
            name=op.f("fk_workflow_exports_approval_review_workflow_reviews"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_workflow_exports")),
    )
    op.create_index(
        "ix_workflow_exports_run_id_verified_at", "workflow_exports", ["run_id", "verified_at"]
    )
    op.create_index("ix_workflow_exports_patient_id", "workflow_exports", ["patient_id"])

    # Version rows for existing patients (later patients: ensure_record_version or the triggers).
    op.execute(
        "INSERT INTO patient_record_versions (patient_id, version, last_xact) "
        "SELECT id, 0, NULL FROM patients"
    )
    for statement in (BUMP_ONE, BUMP_PAIR, BUMP_ROW, BUMP_SUBTYPE, BUMP_TRUNCATE, GUARD):
        op.execute(statement)
    for table in EVIDENCE_TABLES:
        for statement in _triggers(table):
            op.execute(statement)


def downgrade() -> None:
    op.execute(
        "DO $$ BEGIN "
        "IF EXISTS (SELECT 1 FROM workflow_runs) OR EXISTS (SELECT 1 FROM workflow_steps) "
        "OR EXISTS (SELECT 1 FROM workflow_reviews) OR EXISTS (SELECT 1 FROM workflow_drafts) "
        "OR EXISTS (SELECT 1 FROM workflow_exports) THEN "
        "RAISE EXCEPTION 'migration 0006 downgrade refused: workflow records exist'; "
        "END IF; END $$"
    )
    for table in reversed(EVIDENCE_TABLES):
        for suffix in ("rv_truncate", "rv_update", "rv_insert_delete", "owner_guard"):
            op.execute(f"DROP TRIGGER trg_{table}_{suffix} ON {table}")
    for function in FUNCTIONS:
        op.execute(f"DROP FUNCTION {function}")
    op.drop_index("ix_workflow_exports_patient_id", table_name="workflow_exports")
    op.drop_index("ix_workflow_exports_run_id_verified_at", table_name="workflow_exports")
    op.drop_table("workflow_exports")
    op.drop_index("ix_workflow_drafts_patient_id", table_name="workflow_drafts")
    op.drop_table("workflow_drafts")
    op.drop_index("ix_workflow_reviews_patient_id", table_name="workflow_reviews")
    op.drop_table("workflow_reviews")
    op.drop_index("ix_workflow_steps_patient_id", table_name="workflow_steps")
    op.drop_table("workflow_steps")
    op.drop_index("uq_workflow_runs_one_active_per_patient", table_name="workflow_runs")
    op.drop_index("ix_workflow_runs_patient_id_created_at", table_name="workflow_runs")
    op.drop_table("workflow_runs")
    op.drop_table("patient_record_versions")
