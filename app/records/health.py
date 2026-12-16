"""Read-only database probes for the health check (Phase 8 WS4, PHASE_8_PLAN R2-10).

What this module guarantees:
- every query runs in a transaction that is read-only TWICE over: the connection is opened with
  ``default_transaction_read_only=on`` (``create_db_engine(read_only=True)``), and the first
  statement of the transaction is ``SET TRANSACTION READ ONLY``;
- that transaction is always rolled back, never committed;
- only ``SELECT`` statements run after it; nothing is migrated, recovered, retried or written;
- results are counts only: no identifiers, no patient data.

``stale_parse_claim_count`` reports how many parse claims would be recoverable. It never
recovers them: recovery stays an explicit call (``process_document(..., recover_stale=True)``,
ADR-032). The stale rule is the repository's own (``_running_parse_runs``): a ``running`` parse run
whose ``started_at`` is older than ``STALE_CLAIM_SECONDS`` by the database clock.

This is a system-level probe, like ``migrations.schema_status``: it is deliberately NOT a
patient-scoped repository function, and it returns one integer across all patients. The planned
``operational_aggregates`` (WS5 part 4, PHASE_8_PLAN §11.4) is a separate, owner-allowlisted
function for the ``stats`` command.

Errors are sanitized like the other probes: a ``DatabaseError`` with a category and class name,
raised outside the ``except`` block so no driver message is chained.
"""

import datetime as dt
from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import Connection, func, select, text
from sqlalchemy.exc import DBAPIError

from app.core.config import Settings
from app.core.errors import DatabaseError
from app.records.db import (
    DbErrorInfo,
    DbErrorKind,
    classify_with_reachability,
    create_db_engine,
    database_port_is_open,
)
from app.records.models import PipelineRun, RunStatus
from app.records.repositories import PARSE_STAGE, STALE_CLAIM_SECONDS

SET_READ_ONLY = "SET TRANSACTION READ ONLY"
_TABLE_EXISTS = text("SELECT to_regclass('public.pipeline_runs') IS NOT NULL")


@contextmanager
def read_only_transaction(settings: Settings) -> Iterator[Connection]:
    """A throwaway connection in a read-only transaction that is always rolled back.

    Raises whatever the driver raises (callers classify it); the engine is always disposed.
    """
    engine = create_db_engine(settings, pooled=False, read_only=True)
    try:
        with engine.connect() as connection:
            connection.execute(text(SET_READ_ONLY))  # first statement of the transaction
            try:
                yield connection
            finally:
                connection.rollback()  # never commit: there is nothing to keep
    finally:
        engine.dispose()


def _unreachable() -> DatabaseError:
    info = DbErrorInfo(DbErrorKind.UNREACHABLE, "PortClosed", None)
    return DatabaseError(info.describe(), kind=info.kind.value)


def stale_parse_claim_count(
    settings: Settings, *, stale_after_seconds: int = STALE_CLAIM_SECONDS
) -> int | None:
    """How many parse claims are stale (recoverable) right now; ``None`` if not migrated.

    Read-only: counts, never recovers.

    Raises:
        ValueError: ``stale_after_seconds`` is not positive.
        DatabaseError: sanitized; ``kind`` tells unreachable from other failures.
    """
    if stale_after_seconds < 1:
        raise ValueError("stale_after_seconds must be positive")
    # Same fast path as schema_status: one bounded TCP check instead of a 2 s connect timeout.
    if not database_port_is_open(settings.db_host, settings.db_port):
        raise _unreachable()

    stale_before = func.now() - dt.timedelta(seconds=stale_after_seconds)
    query = (
        select(func.count())
        .select_from(PipelineRun)
        .where(
            PipelineRun.stage == PARSE_STAGE,
            PipelineRun.status == RunStatus.RUNNING.value,
            PipelineRun.started_at < stale_before,
        )
    )
    failure: DbErrorInfo | None = None
    count: int | None = None
    try:
        with read_only_transaction(settings) as connection:
            if connection.execute(_TABLE_EXISTS).scalar_one():
                count = int(connection.execute(query).scalar_one())
    except DBAPIError as exc:
        failure = classify_with_reachability(exc, settings)

    if failure is not None:
        # Raised outside the except block: no chained driver exception.
        raise DatabaseError(failure.describe(), kind=failure.kind.value)
    return count
