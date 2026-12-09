"""Shared helpers for the Phase 7 PostgreSQL tests (``medimind_test`` ONLY).

- ``Sql``: one-statement helper on a guarded connection (name guard first, then the statement).
- ``Session``: an explicit second/third connection for concurrency tests (each checked by the
  name guard before use), with ``wait_until_blocked`` (a condition wait on ``pg_stat_activity``,
  bounded, never a fixed sleep used as synchronisation).
- ``HookedStore``: the production ``RecordsStore`` with test-only hooks run BEFORE a locked
  operation (to commit a writer between the computation and the lock) or to kill the process
  (``os._exit``) at a named point. Production code has no fault-hook switch.
- ``child_main``: entry point for the child-process restart tests (R1-R11, L1, L9, L10). It
  redirects the records layer to ``medimind_test`` exactly as ``test_db_session_factory`` does
  (NullPool engine, per-connection database-name check) and refuses anything else.
"""

import json
import os
import sys
import time
import uuid
from collections.abc import Callable
from contextlib import contextmanager
from typing import Any

from sqlalchemy import Connection, Engine, event, text
from sqlalchemy.orm import sessionmaker

from app.services import appointment_prep as svc
from tests.integration._guards import TEST_DATABASE, assert_is_test_database

KILL_EXIT_CODE = 137


class Sql:
    def __init__(self, engine: Engine, app_database: str) -> None:
        self.engine, self.app_database = engine, app_database

    def __call__(self, statement: str, **params: object) -> list:
        with self.engine.begin() as connection:
            assert_is_test_database(connection, self.app_database)
            result = connection.execute(text(statement), params)
            return list(result) if result.returns_rows else []

    def version(self, patient: uuid.UUID) -> int | None:
        rows = self("SELECT version FROM patient_record_versions WHERE patient_id = :p", p=patient)
        return rows[0][0] if rows else None


@contextmanager
def session(engine: Engine, app_database: str) -> Any:
    """An explicit connection inside one transaction; the caller commits or rolls back."""
    with engine.connect() as connection:
        transaction = connection.begin()
        assert_is_test_database(connection, app_database)
        try:
            yield connection
        finally:
            if transaction.is_active:
                transaction.rollback()


def backend_pid(connection: Connection) -> int:
    return connection.execute(text("SELECT pg_backend_pid()")).scalar_one()


def wait_until_blocked(sql: Sql, pid: int, *, timeout: float = 10.0) -> None:
    """Return once backend ``pid`` waits on a lock; fail after ``timeout`` (condition wait)."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        rows = sql("SELECT wait_event_type FROM pg_stat_activity WHERE pid = :pid", pid=pid)
        if rows and rows[0][0] == "Lock":
            return
        time.sleep(0.02)
    raise AssertionError(f"backend {pid} never waited on a lock")


def cleanup_workflows(sql: Sql, *patients: uuid.UUID) -> None:
    """Workflow history RESTRICTs patient deletion (D6): remove it before the fixtures do."""
    for patient in patients:
        sql("DELETE FROM workflow_runs WHERE patient_id = :p", p=patient)


class HookedStore(svc.RecordsStore):
    """``RecordsStore`` with test-only hooks before locked operations and kill points."""

    def __init__(self) -> None:
        self.before: dict[str, Callable[[], None]] = {}
        self.kill_at: set[str] = set()

    def _hook(self, name: str) -> None:
        if name in self.kill_at:
            sys.stdout.flush()
            os._exit(KILL_EXIT_CODE)  # a hard kill: no cleanup, no commit
        hook = self.before.pop(name, None)
        if hook is not None:
            hook()

    def add_step(self, patient_id, run_id, **kw):  # type: ignore[override]  # noqa: ANN001, ANN201
        result = svc.RecordsStore.add_step(patient_id, run_id, **kw)
        self._hook(f"after_step_{kw['seq']}")
        return result

    def finalize_prepare(self, patient_id, run_id, **kw):  # type: ignore[override]  # noqa: ANN001, ANN201
        self._hook("before_finalize")
        return svc.RecordsStore.finalize_prepare(patient_id, run_id, **kw)

    def approve_run(self, patient_id, run_id, **kw):  # type: ignore[override]  # noqa: ANN001, ANN201
        self._hook("before_approve")
        return svc.RecordsStore.approve_run(patient_id, run_id, **kw)

    def authorize_export(self, patient_id, run_id, **kw):  # type: ignore[override]  # noqa: ANN001, ANN201
        self._hook("before_authorize")
        render = kw["render"]

        def rendering(export_id, verified_at):  # noqa: ANN001, ANN202
            self._hook("inside_authorize")  # inside the open locked transaction
            return render(export_id, verified_at)

        kw["render"] = rendering
        result = svc.RecordsStore.authorize_export(patient_id, run_id, **kw)
        self._hook("after_authorize_commit")
        return result


def redirect_records_to_test_database(engine: Engine, app_database: str) -> None:
    """The ``test_db_session_factory`` redirection, for a child process."""
    from app.records import db

    def check_database(dbapi_connection: object, _record: object) -> None:
        cursor = dbapi_connection.cursor()  # type: ignore[attr-defined]
        try:
            cursor.execute("SELECT current_database()")
            name = cursor.fetchone()[0]
        finally:
            cursor.close()
        dbapi_connection.rollback()  # type: ignore[attr-defined]
        if name != TEST_DATABASE or name == app_database:
            raise RuntimeError(f"Refusing a repository connection to {name!r}")

    event.listen(engine, "connect", check_database)
    factory = sessionmaker(bind=engine, expire_on_commit=False)
    db._get_session_factory = lambda: factory  # type: ignore[assignment]

    def no_application_engine() -> Engine:
        raise RuntimeError("The application engine must not be used in a test child")

    db.get_engine = no_application_engine  # type: ignore[assignment]


def child_main(argv: list[str]) -> int:
    """``python -m tests.integration._workflow_support <json>``: one step of a restart test."""
    from app.core.config import get_settings
    from app.records import db

    spec = json.loads(argv[0])
    settings = get_settings()
    engine = db.create_db_engine(
        settings.model_copy(update={"db_name": TEST_DATABASE}), pooled=False
    )
    with engine.connect() as connection:
        assert_is_test_database(connection, settings.db_name)
    redirect_records_to_test_database(engine, settings.db_name)
    store = HookedStore()
    store.kill_at = set(spec.get("kill_at", ()))
    patient = uuid.UUID(spec["patient"])
    action = spec["action"]
    if action == "prepare":
        run = svc.start_preparation(patient, svc.make_request(None, None, svc.SECTION_CHOICES),
                                    store=store)  # fmt: skip
        print(json.dumps({"run": str(run.id), "status": run.status}))
    elif action == "approve":
        run = svc.RecordsStore.get_run(patient, uuid.UUID(spec["run"]))
        result = svc.approve(patient, run.id, run.review_round, run.draft_hash, store=store)
        print(json.dumps({"status": result.status}))
    elif action == "export":
        prepared = svc.authorize(patient, uuid.UUID(spec["run"]), prepared_seq=0, store=store)
        print(json.dumps({"export": str(prepared.export_id)}))
    else:
        raise ValueError(action)
    return 0


if __name__ == "__main__":
    raise SystemExit(child_main(sys.argv[1:]))
