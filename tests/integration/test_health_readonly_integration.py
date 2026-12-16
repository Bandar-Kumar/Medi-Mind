"""The health checks are read-only against a real PostgreSQL (Phase 8 WS4, PHASE_8_PLAN R2-10).

- A write attempted inside the health transaction fails with SQLSTATE 25006
  (``read_only_sql_transaction``). The attempt is ``CREATE TEMP TABLE``: PostgreSQL refuses every
  ``CREATE`` in a read-only transaction, and even if it were allowed it would only create a
  session-local temporary table inside a transaction that is rolled back.
- The three database checks leave ``alembic_version`` and the ``pipeline_runs`` counts unchanged.
- Phase 8 WS5: ``operational_aggregates`` (the ``stats`` command) runs its fixed queries in a
  read-only transaction, changes nothing and returns aggregates only.

Database safety: ``medimind_test`` ONLY. Every check receives settings whose database name is the
hard-coded ``TEST_DATABASE``, and the first query asserts ``current_database()``. Like the SEC-F3
sweep, this file does NOT use ``main_database_unchanged``: it never connects to ``medimind``.

Opt-in (``uv run pytest -m integration``). Written in Phase 8 and NOT run yet (verification
deferred).
"""

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import sessionmaker

from app.core.config import Settings
from app.core.health import check_database_connection, check_database_schema, check_stale_claims
from app.records.health import read_only_transaction, stale_parse_claim_count
from app.records.repositories import OpsAggregates, operational_aggregates
from tests.integration._guards import TEST_DATABASE, assert_is_test_database

pytestmark = pytest.mark.integration

READ_ONLY_SQL_TRANSACTION = "25006"
_SNAPSHOT = text(
    "SELECT (SELECT version_num FROM alembic_version),"
    " (SELECT count(*) FROM pipeline_runs),"
    " (SELECT count(*) FROM pipeline_runs WHERE status = 'running')"
)


@pytest.fixture
def test_settings(app_settings: Settings, test_engine: Engine, schema_at_head: None) -> Settings:
    return app_settings.model_copy(update={"db_name": TEST_DATABASE})


def _snapshot(engine: Engine, app_database: str) -> tuple:
    with engine.connect() as connection:
        assert_is_test_database(connection, app_database)
        return tuple(connection.execute(_SNAPSHOT).one())


def test_a_write_inside_the_health_transaction_is_refused(
    test_settings: Settings, app_settings: Settings
) -> None:
    with read_only_transaction(test_settings) as connection:
        assert_is_test_database(connection, app_settings.db_name)
        assert connection.execute(text("SHOW transaction_read_only")).scalar_one() == "on"
        with pytest.raises(DBAPIError) as caught:
            connection.execute(text("CREATE TEMP TABLE medimind_health_write_probe (x int)"))
    assert getattr(caught.value.orig, "sqlstate", None) == READ_ONLY_SQL_TRANSACTION


def test_the_database_checks_change_nothing(
    test_settings: Settings, app_settings: Settings, test_engine: Engine
) -> None:
    before = _snapshot(test_engine, app_settings.db_name)
    results = [
        check_database_connection(test_settings),
        check_database_schema(test_settings),
        check_stale_claims(test_settings),
    ]
    after = _snapshot(test_engine, app_settings.db_name)
    assert [r.status for r in results][:2] == ["ok", "ok"], [r.detail for r in results]
    assert results[2].status in ("ok", "warn")  # warn only if stale claims really exist
    assert after == before


def test_the_stale_count_is_a_non_negative_integer(test_settings: Settings) -> None:
    count = stale_parse_claim_count(test_settings)
    assert isinstance(count, int) and count >= 0


def test_the_stats_aggregates_change_nothing_and_hold_counts_only(
    test_settings: Settings, app_settings: Settings, test_engine: Engine
) -> None:
    before = _snapshot(test_engine, app_settings.db_name)
    stats = operational_aggregates(factory=sessionmaker(bind=test_engine))
    after = _snapshot(test_engine, app_settings.db_name)
    assert after == before
    assert isinstance(stats, OpsAggregates)
    assert stats.stale_parse_claims >= 0
    assert all(isinstance(v, int) and v >= 0 for v in stats.pipeline_runs.values())
