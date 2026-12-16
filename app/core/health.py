"""Environment health checks: a quick answer to "is my setup broken?".

Each check is a plain function ``(Settings) -> CheckResult``. To add one, write the function and
append it to ``CHECKS``.

Read-only by construction (Phase 8 WS4, PHASE_8_PLAN R2-10). A health check:
- runs only ``SELECT`` queries, on read-only connections (``default_transaction_read_only=on``);
  the stale-claim probe also opens its transaction with ``SET TRANSACTION READ ONLY`` and rolls
  it back;
- never migrates (the schema check compares ``alembic_version`` with the head read from the
  migration files), never recovers a stale claim, never retries;
- never loads or downloads a model (the model check only looks for files in the local cache);
- never writes a file.
``tests/test_health.py`` enforces these rules.
"""

import socket
import sys
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from app.core.config import ENV_FILE, Settings
from app.core.errors import DatabaseError

Status = Literal["ok", "warn", "fail"]

SUPPORTED_PYTHON = (3, 12)  # keep in sync with requires-python in pyproject.toml (ADR-026)

DB_TCP_TIMEOUT_SECONDS = 1.0
TCP_ONLY_NOTE = "TCP reachability only; login is checked by database_connection"


@dataclass(frozen=True)
class CheckResult:
    name: str
    status: Status
    detail: str


def check_python_version(
    settings: Settings, version: tuple[int, ...] = tuple(sys.version_info)
) -> CheckResult:
    current = ".".join(str(part) for part in version[:3])
    if tuple(version[:2]) == SUPPORTED_PYTHON:
        return CheckResult("python_version", "ok", current)
    supported = ".".join(map(str, SUPPORTED_PYTHON))
    return CheckResult("python_version", "fail", f"{current} (supported: {supported}.x)")


def check_configuration(settings: Settings) -> CheckResult:
    # Only allow-listed, non-secret values are shown.
    detail = ", ".join(f"{key}={value}" for key, value in settings.safe_summary().items())
    return CheckResult("configuration", "ok", detail)


def check_env_file(settings: Settings) -> CheckResult:
    if ENV_FILE.is_file():
        return CheckResult("env_file", "ok", f"{ENV_FILE} found")
    return CheckResult("env_file", "warn", f"{ENV_FILE} not found; using defaults")


def check_data_dir(settings: Settings) -> CheckResult:
    if settings.data_dir.is_dir():
        return CheckResult("data_dir", "ok", str(settings.data_dir))
    return CheckResult("data_dir", "fail", f"{settings.data_dir} is missing or not a directory")


def check_synthetic_data(settings: Settings) -> CheckResult:
    synthetic = settings.data_dir / "synthetic"
    if synthetic.is_dir():
        return CheckResult("synthetic_data", "ok", str(synthetic))
    return CheckResult("synthetic_data", "warn", f"{synthetic} not found (optional demo data)")


def check_database_tcp(settings: Settings) -> CheckResult:
    """Is anything accepting TCP connections on the database port?

    This proves only that the port is open. It does not log in or run a query; that is
    ``database_connection``. A closed port is a warning, not a failure: a stopped container is the
    normal state on this laptop.
    """
    address = f"{settings.db_host}:{settings.db_port}"
    try:
        with socket.create_connection(
            (settings.db_host, settings.db_port), timeout=DB_TCP_TIMEOUT_SECONDS
        ):
            pass
    except OSError as exc:  # refused, timed out, or host not resolvable
        return CheckResult(
            "database_tcp",
            "warn",
            f"{address} not reachable ({type(exc).__name__}); start it with "
            f"`docker compose up -d`. {TCP_ONLY_NOTE}",
        )
    return CheckResult("database_tcp", "ok", f"{address} accepts connections. {TCP_ONLY_NOTE}")


def check_database_password(settings: Settings) -> CheckResult:
    """Warn if the database password is missing or empty. Never reveals the value."""
    password = settings.db_password
    if password is None or not password.get_secret_value():
        return CheckResult(
            "database_password",
            "warn",
            "MEDIMIND_DB_PASSWORD is not set in .env (Docker Compose will refuse to start the "
            "database)",
        )
    return CheckResult("database_password", "ok", "MEDIMIND_DB_PASSWORD is set (value hidden)")


def check_database_connection(settings: Settings) -> CheckResult:
    """Authenticated database health: log in and run one read-only query (Task 1.6).

    Unlike ``database_tcp`` (is the port open?), this proves the configured user can log in to the
    configured database. Severity (approved decision D2):
    - WARN: no password configured (skipped), or database unreachable/timed out (a stopped
      container is the normal state on this laptop);
    - FAIL: the server answered but rejected the login (``connection_rejected``: wrong
      password/user, missing database), an SQLSTATE-identified authentication or missing-database
      error, or any other unexpected database error.
    """
    password = settings.db_password
    if password is None or not password.get_secret_value():
        return CheckResult(
            "database_connection", "warn", "skipped: MEDIMIND_DB_PASSWORD is not set"
        )

    # Imported here so that app.core does not depend on app.records at import time.
    from app.records.db import DbErrorKind, probe_database

    try:
        probe = probe_database(settings)
    except DatabaseError as exc:  # already sanitized: category + class name + SQLSTATE
        if exc.kind == DbErrorKind.UNREACHABLE:
            return CheckResult(
                "database_connection", "warn", f"{exc}; start it with `docker compose up -d`"
            )
        return CheckResult("database_connection", "fail", str(exc))
    return CheckResult(
        "database_connection",
        "ok",
        f"authenticated as {probe.user} to {probe.database} "
        f"(PostgreSQL {probe.server_version}); read-only query succeeded",
    )


MIGRATE_HINT = "run `uv run python -m app migrate`"


def check_database_schema(settings: Settings) -> CheckResult:
    """Is the database schema at the code's latest migration? (Task 1.7, read-only.)

    - OK: at the latest revision;
    - WARN: no password (skipped), database unreachable (skipped), no migrations applied yet, or an
      older revision (run the migrate command);
    - FAIL: a revision this code does not know (the database is newer than the code), or a
      database error other than unreachable (sanitized message).
    """
    password = settings.db_password
    if password is None or not password.get_secret_value():
        return CheckResult("database_schema", "warn", "skipped: MEDIMIND_DB_PASSWORD is not set")

    # Imported here so that app.core does not depend on app.records at import time.
    from app.records.db import DbErrorKind
    from app.records.migrations import SchemaState, schema_status

    try:
        status = schema_status(settings)
    except DatabaseError as exc:  # already sanitized
        if exc.kind == DbErrorKind.UNREACHABLE:
            return CheckResult("database_schema", "warn", f"skipped: {exc}")
        return CheckResult("database_schema", "fail", str(exc))

    if status.state == SchemaState.AT_HEAD:
        return CheckResult("database_schema", "ok", f"at revision {status.head} (latest)")
    if status.state == SchemaState.NOT_MIGRATED:
        return CheckResult("database_schema", "warn", f"no migrations applied; {MIGRATE_HINT}")
    if status.state == SchemaState.BEHIND:
        return CheckResult(
            "database_schema",
            "warn",
            f"at revision {status.current}, latest is {status.head}; {MIGRATE_HINT}",
        )
    return CheckResult(
        "database_schema",
        "fail",
        f"revision {status.current} is not known to this code (latest is {status.head}); "
        "the database is newer than the code",
    )


RELIABILITY_HINT = "see docs/RELIABILITY.md"


def check_stale_claims(settings: Settings) -> CheckResult:
    """How many parse claims are stale (Phase 8 WS4). Counts only; NEVER recovers them.

    - OK: none;
    - WARN: some (recovery is an explicit owner action, ADR-032), no password or database
      unreachable (skipped), or the schema is not migrated (skipped);
    - FAIL: any other database error (sanitized message).
    """
    password = settings.db_password
    if password is None or not password.get_secret_value():
        return CheckResult("stale_claims", "warn", "skipped: MEDIMIND_DB_PASSWORD is not set")

    # Imported here so that app.core does not depend on app.records at import time.
    from app.records.db import DbErrorKind
    from app.records.health import STALE_CLAIM_SECONDS, stale_parse_claim_count

    try:
        count = stale_parse_claim_count(settings)
    except DatabaseError as exc:  # already sanitized
        if exc.kind == DbErrorKind.UNREACHABLE:
            return CheckResult("stale_claims", "warn", f"skipped: {exc}")
        return CheckResult("stale_claims", "fail", str(exc))

    if count is None:
        return CheckResult("stale_claims", "warn", "skipped: schema not migrated")
    if count == 0:
        return CheckResult(
            "stale_claims", "ok", f"no parse claim running longer than {STALE_CLAIM_SECONDS} s"
        )
    plural = "" if count == 1 else "s"
    return CheckResult(
        "stale_claims",
        "warn",
        f"{count} parse claim{plural} running longer than {STALE_CLAIM_SECONDS} s; nothing was "
        f"recovered (recovery is explicit, ADR-032; {RELIABILITY_HINT})",
    )


# Files that must be in a cached snapshot for ``from_pretrained(local_files_only=True)`` to work
# for these two models (both ship safetensors; pytorch_model.bin is the older weight format).
MODEL_REQUIRED_FILES = ("config.json", "tokenizer_config.json")
MODEL_WEIGHT_FILES = ("model.safetensors", "pytorch_model.bin")


def _hub_cache_dir() -> Path:
    """The Hugging Face hub cache that ``transformers`` reads (honours HF_HOME, HF_HUB_CACHE).

    Importing ``huggingface_hub.constants`` only resolves paths: it creates no directory, loads no
    model and makes no network call (verified offline, Phase 8 WS4).
    """
    from huggingface_hub import constants

    return Path(constants.HF_HUB_CACHE)


def _snapshot_state(cache: Path, model_id: str, revision: str) -> str:
    """``cached`` or ``missing`` for one model at one pinned revision. Stat calls only."""
    snapshot = cache / f"models--{model_id.replace('/', '--')}" / "snapshots" / revision
    if not snapshot.is_dir():
        return "missing"
    required = all((snapshot / name).is_file() for name in MODEL_REQUIRED_FILES)
    weights = any((snapshot / name).is_file() for name in MODEL_WEIGHT_FILES)
    return "cached" if required and weights else "missing"


def check_model_cache(settings: Settings) -> CheckResult:
    """Are the pinned retrieval models in the local cache? (Phase 8 WS4; files only.)

    Never loads, imports ``transformers`` or downloads anything. Severity:
    - OK: every configured model is cached (an unset reranker is optional);
    - WARN: no embedding revision (indexing and dense search refuse with
      ``revision_not_configured``), or a configured model is not cached (it would fail with
      ``model_not_available``; downloading is an owner step, ADR-035), or the cache cannot be
      located.
    """
    from app.retrieval.models import EMBEDDING_MODEL_ID, RERANKER_MODEL_ID

    models = (
        ("embedding", EMBEDDING_MODEL_ID, settings.embedding_model_revision, True),
        ("reranker", RERANKER_MODEL_ID, settings.reranker_model_revision, False),
    )
    try:
        cache = _hub_cache_dir()
    except ImportError:
        return CheckResult("model_cache", "warn", "Hugging Face cache location unknown")

    parts: list[str] = []
    status: Status = "ok"
    for label, model_id, revision, required in models:
        if revision is None:
            parts.append(f"{label}: not configured")
            if required:
                status = "warn"
            continue
        state = _snapshot_state(cache, model_id, revision)
        parts.append(f"{label}: {state} ({model_id}@{revision[:12]})")
        if state != "cached":
            status = "warn"
    note = "" if status == "ok" else f"; {RELIABILITY_HINT}"
    return CheckResult("model_cache", status, "; ".join(parts) + note)


CHECKS: list[Callable[[Settings], CheckResult]] = [
    check_python_version,
    check_configuration,
    check_env_file,
    check_data_dir,
    check_synthetic_data,
    check_database_tcp,
    check_database_password,
    check_database_connection,
    check_database_schema,
    check_stale_claims,
    check_model_cache,
]


def run_health_checks(settings: Settings) -> list[CheckResult]:
    return [check(settings) for check in CHECKS]


def overall_status(results: list[CheckResult]) -> Status:
    statuses = {result.status for result in results}
    if "fail" in statuses:
        return "fail"
    return "warn" if "warn" in statuses else "ok"


def format_report(results: list[CheckResult], settings: Settings) -> str:
    width = max(len(result.name) for result in results)
    lines = [f"MediMind health check (env={settings.app_env})"]
    lines += [f"  {r.status:<5} {r.name:<{width}}  {r.detail}" for r in results]
    warnings = sum(r.status == "warn" for r in results)
    failures = sum(r.status == "fail" for r in results)
    overall = "FAIL" if failures else "OK"
    plural = "" if warnings == 1 else "s"
    lines.append(f"Overall: {overall} ({failures} failed, {warnings} warning{plural})")
    return "\n".join(lines)
