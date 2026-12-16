import ast
import builtins
import os
import sys
from collections.abc import Callable
from pathlib import Path

import pytest

from app.core import health
from app.core.config import SAFE_TO_DISPLAY, Settings
from app.core.errors import DatabaseError
from app.core.health import (
    TCP_ONLY_NOTE,
    CheckResult,
    check_database_connection,
    check_database_password,
    check_database_schema,
    check_database_tcp,
    check_model_cache,
    check_python_version,
    check_stale_claims,
    format_report,
    overall_status,
    run_health_checks,
)
from app.retrieval.models import EMBEDDING_MODEL_ID, RERANKER_MODEL_ID

FAKE_PASSWORD = "FAKE-DB-PASSWORD-for-tests-only-5d8e"
EMBEDDING_REVISION = "a" * 40  # fictional pinned revisions (40 hex characters)
RERANKER_REVISION = "b" * 40
MODEL_FILES = ("config.json", "tokenizer_config.json", "model.safetensors")


def _by_name(results: list[CheckResult]) -> dict[str, CheckResult]:
    return {result.name: result for result in results}


@pytest.fixture
def fake_stale_claims(monkeypatch: pytest.MonkeyPatch) -> Callable[..., None]:
    """Replace the read-only stale-claim probe with a fake count (or error); no database."""
    from app.records import health as records_health

    def install(count: int | None = 0, *, error: DatabaseError | None = None) -> None:
        def fake(settings: object, **kwargs: object) -> int | None:
            if error is not None:
                raise error
            return count

        monkeypatch.setattr(records_health, "stale_parse_claim_count", fake)

    return install


@pytest.fixture
def model_cache(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Callable[..., Path]:
    """A temporary Hugging Face hub cache; ``add(model_id, revision, files)`` fills a snapshot."""
    cache = tmp_path / "hf-cache"
    cache.mkdir()
    monkeypatch.setattr(health, "_hub_cache_dir", lambda: cache)

    def add(model_id: str, revision: str, files: tuple[str, ...] = MODEL_FILES) -> Path:
        snapshot = cache / f"models--{model_id.replace('/', '--')}" / "snapshots" / revision
        snapshot.mkdir(parents=True)
        for name in files:
            (snapshot / name).write_bytes(b"{}")
        return snapshot

    return add


def _complete_settings(port: int) -> Settings:
    return Settings(
        db_port=port,
        db_password=FAKE_PASSWORD,
        embedding_model_revision=EMBEDDING_REVISION,
        reranker_model_revision=RERANKER_REVISION,
    )


def test_all_checks_pass_in_a_complete_setup(
    data_dir: Path,
    env_file: Path,
    tcp_listener: int,
    fake_probe,
    fake_schema_status,
    fake_stale_claims,
    model_cache,
) -> None:
    fake_probe()  # successful authenticated probe, no real connection
    fake_schema_status()  # schema at the latest revision, no real connection
    fake_stale_claims(0)  # no stale claim, no real connection
    model_cache(EMBEDDING_MODEL_ID, EMBEDDING_REVISION)
    model_cache(RERANKER_MODEL_ID, RERANKER_REVISION)
    settings = _complete_settings(tcp_listener)
    results = run_health_checks(settings)
    assert {r.status for r in results} == {"ok"}
    assert overall_status(results) == "ok"


def test_database_tcp_ok_when_port_accepts_connections(tcp_listener: int) -> None:
    result = check_database_tcp(Settings(db_port=tcp_listener))
    assert result.status == "ok"
    assert TCP_ONLY_NOTE in result.detail


def test_database_tcp_is_a_warning_when_port_is_closed(closed_port: int) -> None:
    result = check_database_tcp(Settings(db_port=closed_port))
    assert result.status == "warn"
    assert "docker compose up -d" in result.detail
    assert TCP_ONLY_NOTE in result.detail


def test_closed_database_port_does_not_fail_the_overall_health(
    data_dir: Path, env_file: Path, closed_port: int, fake_probe
) -> None:
    fake_probe(error=DatabaseError("Database unreachable or timed out", kind="unreachable"))
    results = run_health_checks(Settings(db_port=closed_port, db_password=FAKE_PASSWORD))
    assert overall_status(results) == "warn"


@pytest.mark.parametrize("password", [None, ""])
def test_missing_or_empty_database_password_is_a_warning(password: str | None) -> None:
    result = check_database_password(Settings(db_password=password))
    assert result.status == "warn"
    assert "MEDIMIND_DB_PASSWORD" in result.detail


def test_database_password_value_never_appears_in_the_health_report(
    data_dir: Path, env_file: Path, closed_port: int, fake_probe
) -> None:
    fake_probe(error=DatabaseError("Database unreachable or timed out", kind="unreachable"))
    settings = Settings(db_port=closed_port, db_password=FAKE_PASSWORD)
    results = run_health_checks(settings)
    assert _by_name(results)["database_password"].status == "ok"
    assert FAKE_PASSWORD not in format_report(results, settings)


def test_missing_env_file_is_a_warning_not_a_failure(data_dir: Path) -> None:
    settings = Settings()
    results = run_health_checks(settings)
    assert _by_name(results)["env_file"].status == "warn"
    assert overall_status(results) == "warn"
    assert "Overall: OK" in format_report(results, settings)


def test_missing_required_data_dir_fails(env_file: Path) -> None:
    results = run_health_checks(Settings())
    assert _by_name(results)["data_dir"].status == "fail"
    assert overall_status(results) == "fail"


def test_missing_optional_synthetic_data_is_a_warning(tmp_path: Path, env_file: Path) -> None:
    (tmp_path / "data").mkdir()
    results = _by_name(run_health_checks(Settings()))
    assert results["data_dir"].status == "ok"
    assert results["synthetic_data"].status == "warn"


@pytest.mark.parametrize(
    ("version", "expected"),
    [((3, 12, 14), "ok"), ((3, 12, 0), "ok"), ((3, 11, 9), "fail"), ((3, 13, 0), "fail")],
)
def test_python_version_check_matches_supported_range(
    version: tuple[int, ...], expected: str
) -> None:
    assert check_python_version(Settings(), version).status == expected


def test_configuration_check_shows_only_allow_listed_fields() -> None:
    detail = _by_name(run_health_checks(Settings()))["configuration"].detail
    shown = {part.split("=", 1)[0] for part in detail.split(", ")}
    assert shown == set(SAFE_TO_DISPLAY)


@pytest.mark.parametrize(
    ("statuses", "expected"),
    [(["ok", "ok"], "ok"), (["ok", "warn"], "warn"), (["warn", "fail", "ok"], "fail")],
)
def test_overall_status(statuses: list[str], expected: str) -> None:
    results = [CheckResult(f"c{i}", status, "") for i, status in enumerate(statuses)]  # type: ignore[arg-type]
    assert overall_status(results) == expected


# --- database_connection (authenticated health, Task 1.6) -------------------------------------


@pytest.mark.parametrize("password", [None, ""])
def test_database_connection_is_skipped_with_a_warning_without_password(
    password: str | None,
) -> None:
    # No fake_probe: if this tried to connect, the conftest guard would raise.
    result = check_database_connection(Settings(db_password=password))
    assert result.status == "warn"
    assert "skipped" in result.detail


def test_database_connection_ok_reports_user_database_and_version(fake_probe) -> None:
    fake_probe()
    result = check_database_connection(Settings(db_password=FAKE_PASSWORD))
    assert result.status == "ok"
    assert "authenticated as medimind to medimind" in result.detail
    assert "18.7" in result.detail


def test_unreachable_database_is_a_warning(fake_probe) -> None:
    fake_probe(error=DatabaseError("Database unreachable or timed out", kind="unreachable"))
    result = check_database_connection(Settings(db_password=FAKE_PASSWORD))
    assert result.status == "warn"
    assert "Database unreachable or timed out" in result.detail
    assert "docker compose up -d" in result.detail


@pytest.mark.parametrize(
    "kind", ["connection_rejected", "authentication_failed", "database_missing", "unexpected"]
)
def test_reachable_but_misconfigured_database_fails(fake_probe, kind: str) -> None:
    fake_probe(error=DatabaseError("sanitized message", kind=kind))
    result = check_database_connection(Settings(db_password=FAKE_PASSWORD))
    assert result.status == "fail"
    assert FAKE_PASSWORD not in result.detail


def test_rejected_login_fails_end_to_end_without_leaking(
    failing_engine, tcp_listener: int, caplog: pytest.LogCaptureFixture
) -> None:
    """Real probe + classification with the measured psycopg 3.3.9 shape of a rejected login."""
    import psycopg
    from sqlalchemy.exc import OperationalError

    caplog.set_level("DEBUG")
    failing_engine(
        OperationalError(
            "SELECT 1", None, psycopg.OperationalError(f"password failed {FAKE_PASSWORD}")
        )
    )
    settings = Settings(db_port=tcp_listener, db_password=FAKE_PASSWORD)
    result = check_database_connection(settings)
    assert result.status == "fail"
    assert result.detail.startswith("Database rejected the connection")
    assert "docker compose up -d" not in result.detail  # starting it again would not help
    for text in (result.detail, caplog.text, format_report([result], settings)):
        assert FAKE_PASSWORD not in text
        assert "password failed" not in text


def test_real_driver_against_closed_port_is_unreachable_and_leaks_nothing(
    allow_real_db_connections: None,
    closed_port: int,
    caplog: pytest.LogCaptureFixture,
) -> None:
    # Uses the real psycopg driver (no Docker): a closed local port. On Windows this surfaces as
    # ConnectionTimeout after the 2 s libpq minimum (measured in Task 1.6).
    caplog.set_level("DEBUG")
    settings = Settings(db_port=closed_port, db_password=FAKE_PASSWORD)
    result = check_database_connection(settings)
    assert result.status == "warn"
    assert result.detail.startswith("Database unreachable or timed out (")
    assert FAKE_PASSWORD not in result.detail
    assert FAKE_PASSWORD not in caplog.text
    assert FAKE_PASSWORD not in format_report([result], settings)


# --- database_schema (Task 1.7) ------------------------------------------------------------------


def test_database_schema_is_skipped_without_password() -> None:
    result = check_database_schema(Settings(db_password=None))
    assert (result.status, result.detail) == (
        "warn",
        "skipped: MEDIMIND_DB_PASSWORD is not set",
    )


@pytest.mark.parametrize(
    ("state", "current", "status", "fragment"),
    [
        ("at_head", "HEAD", "ok", "(latest)"),
        ("not_migrated", None, "warn", "no migrations applied; run `uv run python -m app migrate`"),
        ("behind", "0001", "warn", "at revision 0001, latest is 0006"),
        ("unknown_revision", "9999", "fail", "revision 9999 is not known to this code"),
    ],
)
def test_database_schema_severity(
    fake_schema_status, state: str, current: str | None, status: str, fragment: str
) -> None:
    fake_schema_status(state, current)
    result = check_database_schema(Settings(db_password=FAKE_PASSWORD))
    assert result.status == status
    assert fragment in result.detail


def test_database_schema_unreachable_is_a_skipped_warning(fake_schema_status) -> None:
    fake_schema_status(error=DatabaseError("Database unreachable or timed out", kind="unreachable"))
    result = check_database_schema(Settings(db_password=FAKE_PASSWORD))
    assert result.status == "warn"
    assert result.detail.startswith("skipped: Database unreachable")


def test_database_schema_rejected_login_fails(fake_schema_status) -> None:
    fake_schema_status(
        error=DatabaseError("Database rejected the connection", kind="connection_rejected")
    )
    result = check_database_schema(Settings(db_password=FAKE_PASSWORD))
    assert result.status == "fail"
    assert FAKE_PASSWORD not in result.detail


def test_database_schema_real_closed_port_is_fast_and_does_not_connect(closed_port: int) -> None:
    import time

    started = time.perf_counter()
    result = check_database_schema(Settings(db_port=closed_port, db_password=FAKE_PASSWORD))
    assert result.status == "warn"
    assert result.detail == "skipped: Database unreachable or timed out (PortClosed)"
    assert time.perf_counter() - started < 1.0  # TCP check only (0.1 s in tests)


# --- stale_claims (Phase 8 WS4): counts only, never recovers -----------------------------------


def test_stale_claims_is_skipped_without_password() -> None:
    result = check_stale_claims(Settings(db_password=None))
    assert (result.status, result.detail) == ("warn", "skipped: MEDIMIND_DB_PASSWORD is not set")


def test_no_stale_claim_is_ok(fake_stale_claims) -> None:
    fake_stale_claims(0)
    result = check_stale_claims(Settings(db_password=FAKE_PASSWORD))
    assert result.status == "ok"
    assert "no parse claim running longer than 1200 s" in result.detail


@pytest.mark.parametrize(("count", "noun"), [(1, "claim "), (3, "claims ")])
def test_stale_claims_are_a_warning_and_nothing_is_recovered(
    fake_stale_claims, count: int, noun: str
) -> None:
    fake_stale_claims(count)
    result = check_stale_claims(Settings(db_password=FAKE_PASSWORD))
    assert result.status == "warn"
    assert result.detail.startswith(f"{count} parse {noun}running longer than 1200 s")
    assert "nothing was recovered" in result.detail
    assert "docs/RELIABILITY.md" in result.detail


def test_stale_claims_without_the_table_is_skipped(fake_stale_claims) -> None:
    fake_stale_claims(None)
    result = check_stale_claims(Settings(db_password=FAKE_PASSWORD))
    assert (result.status, result.detail) == ("warn", "skipped: schema not migrated")


def test_stale_claims_unreachable_is_a_skipped_warning(fake_stale_claims) -> None:
    fake_stale_claims(error=DatabaseError("Database unreachable or timed out", kind="unreachable"))
    result = check_stale_claims(Settings(db_password=FAKE_PASSWORD))
    assert result.status == "warn"
    assert result.detail.startswith("skipped: Database unreachable")


def test_stale_claims_other_database_error_fails_without_leaking(fake_stale_claims) -> None:
    fake_stale_claims(error=DatabaseError("Unexpected database error", kind="unexpected"))
    result = check_stale_claims(Settings(db_password=FAKE_PASSWORD))
    assert result.status == "fail"
    assert FAKE_PASSWORD not in result.detail


def test_stale_claims_real_closed_port_does_not_connect(closed_port: int) -> None:
    # No fake: the real probe must stop at the TCP check (the conftest blocks real connections).
    result = check_stale_claims(Settings(db_port=closed_port, db_password=FAKE_PASSWORD))
    assert result.status == "warn"
    assert result.detail == "skipped: Database unreachable or timed out (PortClosed)"


def test_stale_claim_probe_refuses_a_non_positive_threshold() -> None:
    from app.records.health import stale_parse_claim_count

    with pytest.raises(ValueError):
        stale_parse_claim_count(Settings(db_password=FAKE_PASSWORD), stale_after_seconds=0)


# --- model_cache (Phase 8 WS4): files only, never loads ----------------------------------------


def test_model_cache_ok_when_both_pinned_models_are_cached(model_cache) -> None:
    model_cache(EMBEDDING_MODEL_ID, EMBEDDING_REVISION)
    model_cache(RERANKER_MODEL_ID, RERANKER_REVISION)
    result = check_model_cache(_complete_settings(5432))
    assert result.status == "ok"
    assert result.detail.count(": cached") == 2


def test_an_unset_reranker_is_optional(model_cache) -> None:
    model_cache(EMBEDDING_MODEL_ID, EMBEDDING_REVISION)
    result = check_model_cache(Settings(embedding_model_revision=EMBEDDING_REVISION))
    assert result.status == "ok"
    assert "reranker: not configured" in result.detail


def test_an_unset_embedding_revision_is_a_warning(model_cache) -> None:
    result = check_model_cache(Settings())
    assert result.status == "warn"
    assert "embedding: not configured" in result.detail


@pytest.mark.parametrize(
    "files",
    [
        (),  # snapshot folder never created
        ("config.json", "tokenizer_config.json"),  # no weights
        ("tokenizer_config.json", "model.safetensors"),  # no config
    ],
)
def test_an_incomplete_snapshot_is_missing_and_a_warning(model_cache, files) -> None:
    if files:
        model_cache(EMBEDDING_MODEL_ID, EMBEDDING_REVISION, files)
    result = check_model_cache(Settings(embedding_model_revision=EMBEDDING_REVISION))
    assert result.status == "warn"
    assert "embedding: missing" in result.detail


def test_older_weight_format_counts_as_cached(model_cache) -> None:
    model_cache(
        EMBEDDING_MODEL_ID,
        EMBEDDING_REVISION,
        ("config.json", "tokenizer_config.json", "pytorch_model.bin"),
    )
    assert check_model_cache(Settings(embedding_model_revision=EMBEDDING_REVISION)).status == "ok"


def test_a_snapshot_of_another_revision_does_not_count(model_cache) -> None:
    model_cache(EMBEDDING_MODEL_ID, "c" * 40)
    result = check_model_cache(Settings(embedding_model_revision=EMBEDDING_REVISION))
    assert result.status == "warn"


def test_unknown_cache_location_is_a_warning(monkeypatch) -> None:
    def no_hub() -> Path:
        raise ImportError("huggingface_hub")

    monkeypatch.setattr(health, "_hub_cache_dir", no_hub)
    result = check_model_cache(Settings(embedding_model_revision=EMBEDDING_REVISION))
    assert (result.status, result.detail) == ("warn", "Hugging Face cache location unknown")


# --- read-only by construction (PHASE_8_PLAN R2-10, §11.5) -------------------------------------


class _Result:
    def __init__(self, value: object) -> None:
        self._value = value

    def one(self) -> object:
        return self._value

    def scalar_one(self) -> object:
        return self._value

    def scalar_one_or_none(self) -> object:
        return self._value


class _RecordingConnection:
    """Answers the three probes' SELECTs and records every statement, commit and rollback."""

    def __init__(self, log: list[tuple[str, ...]], head: str) -> None:
        self._log = log
        self._head = head

    def __enter__(self) -> "_RecordingConnection":
        return self

    def __exit__(self, *args: object) -> None:
        self._log.append(("close",))

    def execute(self, statement: object) -> _Result:
        sql = " ".join(str(statement).split())
        self._log.append(("execute", sql))
        if "current_user" in sql:
            return _Result(("medimind_test", "medimind_test", "18.0 (fake)", 180000))
        if "to_regclass" in sql:
            return _Result(True)
        if "alembic_version" in sql:
            return _Result(self._head)
        if sql.upper().startswith("SELECT COUNT"):
            return _Result(0)
        return _Result(None)

    def commit(self) -> None:
        self._log.append(("commit",))

    def rollback(self) -> None:
        self._log.append(("rollback",))


@pytest.fixture
def recording_engines(monkeypatch: pytest.MonkeyPatch) -> dict[str, list]:
    """Replace every engine the database checks create with a recording fake (no connection)."""
    from app.records import db, migrations
    from app.records import health as records_health

    head = migrations.head_revision()
    record: dict[str, list] = {"engines": [], "log": []}

    class _Engine:
        def connect(self) -> _RecordingConnection:
            return _RecordingConnection(record["log"], head)

        def dispose(self) -> None:
            record["log"].append(("dispose",))

    def factory(settings: Settings, *, pooled: bool = True, read_only: bool = False) -> _Engine:
        record["engines"].append({"pooled": pooled, "read_only": read_only})
        return _Engine()

    for module in (db, migrations, records_health):
        monkeypatch.setattr(module, "create_db_engine", factory)
    return record


def test_every_database_check_uses_read_only_connections_and_only_selects(
    tcp_listener: int, recording_engines
) -> None:
    settings = Settings(db_port=tcp_listener, db_password=FAKE_PASSWORD)
    results = [
        check_database_connection(settings),
        check_database_schema(settings),
        check_stale_claims(settings),
    ]
    assert [r.status for r in results] == ["ok", "ok", "ok"], [r.detail for r in results]
    engines = recording_engines["engines"]
    assert len(engines) == 3
    assert all(e == {"pooled": False, "read_only": True} for e in engines)
    statements = [entry[1] for entry in recording_engines["log"] if entry[0] == "execute"]
    assert statements, "no statement was executed"
    for sql in statements:
        assert sql.upper().startswith("SELECT") or sql == "SET TRANSACTION READ ONLY", sql
    assert ("commit",) not in recording_engines["log"]


def test_the_stale_claim_probe_opens_read_only_and_rolls_back(
    tcp_listener: int, recording_engines
) -> None:
    from app.records.health import stale_parse_claim_count

    assert stale_parse_claim_count(Settings(db_port=tcp_listener, db_password=FAKE_PASSWORD)) == 0
    log = recording_engines["log"]
    executed = [entry[1] for entry in log if entry[0] == "execute"]
    assert executed[0] == "SET TRANSACTION READ ONLY"  # first statement of the transaction
    assert ("rollback",) in log and ("commit",) not in log
    assert log[-1] == ("dispose",)


class _Forbidden:
    """Stands in for a module or function health must never use; any use fails the test."""

    def __init__(self, name: str) -> None:
        self._name = name

    def __getattr__(self, attribute: str) -> object:
        if attribute.startswith("__"):  # interpreter probes (e.g. __spec__) are not a use
            raise AttributeError(attribute)
        raise AssertionError(f"health used {self._name}.{attribute}")

    def __call__(self, *args: object, **kwargs: object) -> object:
        raise AssertionError(f"health called {self._name}")


def test_health_never_migrates_recovers_or_loads_a_model(
    monkeypatch,
    data_dir: Path,
    env_file: Path,
    tcp_listener: int,
    recording_engines,
    model_cache,
) -> None:
    from alembic import command

    from app.records import migrations, repositories, workflows

    for name in ("upgrade", "downgrade", "stamp"):
        monkeypatch.setattr(command, name, _Forbidden(f"alembic.command.{name}"))
    monkeypatch.setattr(migrations, "run_upgrade", _Forbidden("run_upgrade"))
    monkeypatch.setattr(
        repositories, "claim_document_for_parsing", _Forbidden("claim_document_for_parsing")
    )
    monkeypatch.setattr(workflows, "fail_stale_running", _Forbidden("fail_stale_running"))
    model_cache(EMBEDDING_MODEL_ID, EMBEDDING_REVISION)
    model_cache(RERANKER_MODEL_ID, RERANKER_REVISION)

    with monkeypatch.context() as guard:  # undone right after the call
        for module in ("transformers", "torch"):
            guard.setitem(sys.modules, module, _Forbidden(module))
        results = run_health_checks(_complete_settings(tcp_listener))
    assert overall_status(results) == "ok", [(r.name, r.detail) for r in results]


_WRITE_MODES = ("w", "a", "x", "+")


def test_health_writes_no_file(
    monkeypatch,
    data_dir: Path,
    env_file: Path,
    tcp_listener: int,
    recording_engines,
    model_cache,
) -> None:
    model_cache(EMBEDDING_MODEL_ID, EMBEDDING_REVISION)
    model_cache(RERANKER_MODEL_ID, RERANKER_REVISION)
    settings = _complete_settings(tcp_listener)
    real_open = builtins.open

    def guarded_open(file, mode="r", *args, **kwargs):  # noqa: ANN001, ANN202
        if any(flag in mode for flag in _WRITE_MODES):
            raise AssertionError(f"health opened a file for writing (mode {mode!r})")
        return real_open(file, mode, *args, **kwargs)

    with monkeypatch.context() as guard:  # undone right after the call
        # Python's own bytecode cache is not health's doing; keep it out of the measurement.
        guard.setattr(sys, "dont_write_bytecode", True)
        guard.setattr(builtins, "open", guarded_open)
        for name in ("write_text", "write_bytes", "mkdir", "touch", "unlink", "rename", "replace"):
            guard.setattr(Path, name, _Forbidden(f"Path.{name}"))
        for name in ("makedirs", "mkdir", "remove", "unlink", "rename", "replace"):
            guard.setattr(os, name, _Forbidden(f"os.{name}"))
        results = run_health_checks(settings)
    assert overall_status(results) == "ok", [(r.name, r.detail) for r in results]


_FORBIDDEN_IN_HEALTH_SOURCE = frozenset(
    {
        "recover_stale",  # stale-claim recovery (keyword or name)
        "claim_document_for_parsing",
        "fail_stale_running",
        "run_upgrade",
        "upgrade",
        "downgrade",
        "stamp",
        "from_pretrained",
        "snapshot_download",
        "hf_hub_download",
        "commit",
        "begin",
        "session_scope",
        "open",
        "write_text",
        "write_bytes",
        "mkdir",
        "touch",
        "unlink",
        "sleep",  # no retry loops
    }
)


@pytest.mark.parametrize("path", ["app/core/health.py", "app/records/health.py"])
def test_health_source_never_names_a_writing_or_recovering_call(path: str) -> None:
    """Static half of R2-10: code (not docstrings) never names a forbidden call or keyword."""
    source = (Path(__file__).resolve().parents[1] / path).read_text(encoding="utf-8")
    found = set()
    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.Name) and node.id in _FORBIDDEN_IN_HEALTH_SOURCE:
            found.add(node.id)
        elif isinstance(node, ast.Attribute) and node.attr in _FORBIDDEN_IN_HEALTH_SOURCE:
            found.add(node.attr)
        elif isinstance(node, ast.keyword) and node.arg in _FORBIDDEN_IN_HEALTH_SOURCE:
            found.add(node.arg)
        elif isinstance(node, ast.alias) and node.name in _FORBIDDEN_IN_HEALTH_SOURCE:
            found.add(node.name)
    assert not found, f"{path} names {sorted(found)}"
