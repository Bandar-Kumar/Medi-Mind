"""Reproducibility manifest (Phase 8 WS1; PHASE_8_PLAN §5 WS1, R2-7).

    uv run python -m evals.repro --out evals/reports/phase8/manifest.json

Records what a result depends on, so a reader can tell whether two runs are comparable:
- the git commit and whether the working tree had uncommitted changes (a count, no paths);
- a code digest (scope ``CODE_DIGEST_SCOPE``; see ``code_digest``): every file under ``app/``,
  ``evals/`` and ``migrations/`` (code and the reference CSVs), the root project and lock files, and
  a fingerprint of the result-affecting, non-secret settings. Dataset files are hashed separately;
  generated reports and mutable run state (``evals/reports``, ``evals/work``) are excluded;
- the ``uv.lock`` SHA-256 and the Python version;
- installed versions of the libraries that shape results (read from package metadata; nothing
  is imported, so no model or Docling pipeline is loaded);
- the configured model revisions (the two revision settings only; no other setting is read
  into the manifest, so no secret can reach it) and the model ids;
- every rule, extractor and workflow version constant (read from source with ``ast``);
- the reference-data version;
- the SHA-256 of every ``data/synthetic/*/manifest.json``;
- hardware: CPU name, logical processors, RAM, OS build (stdlib only; ``ctypes`` and ``winreg`` on
  Windows). A value that cannot be read is written as "not measured", never guessed;
- cost lines [R2-7]: external API and model-service spend $0.00 (no paid API exists in the code
  path); local compute "not monetized".

Read-only for the repository: it writes only the manifest file it is asked to write, and refuses to
overwrite one. ``git`` is run read-only (``rev-parse``, ``status --porcelain``). No network call.
"""

import argparse
import ast
import datetime as dt
import hashlib
import importlib.metadata
import json
import os
import platform
import subprocess
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
NOT_MEASURED = "not measured"
MANIFEST_SCHEMA = "medimind-repro-1"
EXTERNAL_SPEND_USD = "0.00"
LOCAL_COMPUTE = "not monetized"
CODE_DIGEST_SCOPE = "code-digest-2"
# Every file under these directories is hashed, whatever its extension (the reference CSVs under
# app/ change extraction results exactly as code does).
CODE_DIRS = ("app", "evals", "migrations")
# Root files that change what runs or how: dependency lock, project and tool configuration, the
# migration configuration, the pinned Python version and the database image definition. A listed
# file that is missing is hashed as missing, so its absence also changes the digest.
CODE_ROOT_FILES = (
    ".python-version",
    "alembic.ini",
    "docker-compose.yml",
    "pyproject.toml",
    "uv.lock",
)
# Generated reports and mutable run state (held-out state, partials, review locks): never hashed.
EXCLUDED_PREFIXES = ("evals/reports/", "evals/work/")
EXCLUDED_DIR_NAMES = frozenset({"__pycache__"})
EXCLUDED_SUFFIXES = (".pyc", ".pyo")
# Settings whose value can change an evaluation result. Their effective values (defaults or
# overrides from the environment and ``.env``) are hashed, never written out. Secrets
# (``db_password``, ``llm_api_key``) and location or logging settings are never read here.
DIGEST_SETTINGS = (
    "max_upload_bytes",
    "max_pages",
    "parse_timeout_seconds",
    "embedding_model_revision",
    "reranker_model_revision",
    "retrieval_rrf_k",
    "retrieval_candidates",
    "retrieval_rerank_top",
    "retrieval_top_k",
    "retrieval_abstain_threshold",
    "copilot_retrieval_mode",
    "llm_provider",
)

# Libraries whose versions can change a measured result.
PACKAGES = (
    "docling",
    "docling-core",
    "docling-parse",
    "pypdfium2",
    "rapidocr",
    "torch",
    "transformers",
    "sentence-transformers",
    "huggingface-hub",
    "sqlalchemy",
    "psycopg",
    "pydantic",
    "langgraph",
    "langchain-core",
    "streamlit",
    "reportlab",
    "pillow",
    "markdown-it-py",
)

# Version constants, read from source (no import). (relative file, constant name)
VERSION_CONSTANTS = (
    ("app/ingestion/classification.py", "CLASSIFIER_RULES_VERSION"),
    ("app/ingestion/identity.py", "IDENTITY_RULES_VERSION"),
    ("app/ingestion/ir.py", "IR_SCHEMA_VERSION"),
    ("app/retrieval/chunking.py", "CHUNKER_VERSION"),
    ("app/retrieval/models.py", "EMBEDDING_MODEL_ID"),
    ("app/retrieval/models.py", "RERANKER_MODEL_ID"),
    ("app/extraction/versions.py", "EXTRACTOR_VERSION"),
    ("app/extraction/versions.py", "NORMALIZER_VERSION"),
    ("app/extraction/versions.py", "DATE_POLICY_VERSION"),
    ("app/extraction/versions.py", "COMPARE_VERSION"),
    ("app/clinical/versions.py", "CLINICAL_CLASSIFIER_VERSION"),
    ("app/clinical/versions.py", "CLINICAL_EXTRACTOR_VERSION"),
    ("app/clinical/versions.py", "CLINICAL_NORMALIZER_VERSION"),
    ("app/clinical/versions.py", "CLINICAL_COMPARE_VERSION"),
    ("app/clinical/versions.py", "CLINICAL_QA_VERSION"),
    ("app/longitudinal/model.py", "LONGITUDINAL_VERSION"),
    ("app/answering/compose.py", "COMPOSER_VERSION"),
    ("app/answering/context.py", "PROMPT_VERSION"),
    ("app/answering/vocabulary.py", "VOCABULARY_VERSION"),
    ("app/workflows/versions.py", "WORKFLOW_VERSION"),
    ("app/workflows/versions.py", "SECTIONS_VERSION"),
    ("app/workflows/versions.py", "TEMPLATES_VERSION"),
    ("app/workflows/versions.py", "COMPOSE_VERSION"),
    ("app/workflows/versions.py", "FINGERPRINT_VERSION"),
    ("app/workflows/versions.py", "DRAFT_HASH_VERSION"),
    ("app/workflows/versions.py", "EXPORT_FORMAT_VERSION"),
)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path) -> str:
    return sha256_bytes(path.read_bytes())


def _excluded(relative: str) -> bool:
    parts = relative.split("/")
    return (
        relative.startswith(EXCLUDED_PREFIXES)
        or bool(EXCLUDED_DIR_NAMES & set(parts))
        or relative.endswith(EXCLUDED_SUFFIXES)
    )


def code_files(root: Path = ROOT) -> list[Path]:
    """Files under ``CODE_DIRS`` (any extension, exclusions applied), in sorted path order."""
    files = []
    for name in CODE_DIRS:
        for path in (root / name).rglob("*"):
            if path.is_file() and not _excluded(path.relative_to(root).as_posix()):
                files.append(path)
    return sorted(files, key=lambda p: p.relative_to(root).as_posix())


def settings_fingerprint(settings: Any | None = None) -> bytes:
    """Canonical JSON of the ``DIGEST_SETTINGS`` values; hashed into the digest, never written.

    ``settings`` defaults to the application settings; an invalid configuration raises, because a
    digest that silently ignored the configuration would let a changed run pass as comparable.
    """
    if settings is None:
        from app.core.config import get_settings

        settings = get_settings()
    values = {name: getattr(settings, name) for name in DIGEST_SETTINGS}
    return json.dumps(values, sort_keys=True, default=str).encode()


def code_digest(root: Path = ROOT, settings: Any | None = None) -> str:
    """SHA-256 over the code, configuration and settings inputs of a result.

    In order: the scope tag; (relative path, NUL, bytes) of every ``code_files`` file; then each
    ``CODE_ROOT_FILES`` file the same way (``<missing>`` when absent); then the settings
    fingerprint. Line endings are hashed as stored on disk, so a checkout with different
    line-ending settings gives a different digest; compare digests on one machine.
    """
    digest = hashlib.sha256(CODE_DIGEST_SCOPE.encode() + b"\0")
    for path in code_files(root):
        digest.update(path.relative_to(root).as_posix().encode() + b"\0" + path.read_bytes())
    for name in CODE_ROOT_FILES:
        path = root / name
        data = path.read_bytes() if path.is_file() else b"<missing>"
        digest.update(name.encode() + b"\0" + data)
    digest.update(b"settings\0" + settings_fingerprint(settings))
    return digest.hexdigest()


def _git(root: Path, *args: str) -> str | None:
    try:
        result = subprocess.run(  # read-only git queries; no network
            ["git", *args], cwd=root, capture_output=True, text=True, timeout=20, check=False
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return result.stdout if result.returncode == 0 else None


def git_state(root: Path = ROOT) -> dict[str, Any]:
    head = _git(root, "rev-parse", "HEAD")
    status = _git(root, "status", "--porcelain")
    if head is None or status is None:
        return {"commit": NOT_MEASURED, "dirty": NOT_MEASURED, "changed_paths": NOT_MEASURED}
    changed = [line for line in status.splitlines() if line.strip()]
    return {"commit": head.strip(), "dirty": bool(changed), "changed_paths": len(changed)}


def package_versions(names: tuple[str, ...] = PACKAGES) -> dict[str, str]:
    versions = {}
    for name in names:
        try:
            versions[name] = importlib.metadata.version(name)
        except importlib.metadata.PackageNotFoundError:
            versions[name] = "not installed"
    return versions


def constant_from_source(path: Path, name: str) -> Any:
    """The literal value assigned to ``name`` at module level, or "not found"."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    for node in tree.body:
        target = None
        if isinstance(node, ast.Assign) and len(node.targets) == 1:
            target, value = node.targets[0], node.value
        elif isinstance(node, ast.AnnAssign) and node.value is not None:
            target, value = node.target, node.value
        if isinstance(target, ast.Name) and target.id == name:
            try:
                return ast.literal_eval(value)
            except ValueError:
                return "not a literal"
    return "not found"


def version_constants(root: Path = ROOT) -> dict[str, Any]:
    return {
        f"{Path(rel).stem}.{name}": constant_from_source(root / rel, name)
        for rel, name in VERSION_CONSTANTS
    }


def reference_data_version() -> str:
    try:
        from app.extraction.reference import compute_version
    except ImportError:
        return NOT_MEASURED
    return compute_version()


def model_revisions() -> dict[str, str]:
    """Only the two revision settings are read into the manifest (never a secret)."""
    try:
        from app.core.config import get_settings

        settings = get_settings()
    except Exception:  # noqa: BLE001 - an unloadable configuration is recorded, not raised
        return {"embedding": NOT_MEASURED, "reranker": NOT_MEASURED}
    return {
        "embedding": settings.embedding_model_revision or "not configured",
        "reranker": settings.reranker_model_revision or "not configured",
    }


UNAVAILABLE = "unavailable"
# One read-only statement: the server's own version setting and the installed pgvector version
# from the catalog (NULL when the extension is not installed).
DB_VERSIONS_SQL = (
    "SELECT current_setting('server_version'), "
    "(SELECT extversion FROM pg_extension WHERE extname = 'vector')"
)


def database_versions(
    settings: Any | None = None, connect: Callable[[Any], Any] | None = None
) -> dict[str, str]:
    """The connected PostgreSQL server version and installed pgvector version (run metadata).

    Read with one query inside ``read_only_transaction`` (a read-only connection and transaction,
    always rolled back); nothing is installed, upgraded or configured. A value that cannot be read
    is recorded as ``unavailable: <reason>``, never omitted; the reason is an exception class name,
    never a driver message. These values are run metadata, not part of the code digest.
    ``connect`` is replaceable in tests.
    """
    try:
        from sqlalchemy import text

        if settings is None:
            from app.core.config import get_settings

            settings = get_settings()
        if connect is None:
            from app.records.health import read_only_transaction as connect
        with connect(settings) as connection:
            server, vector = connection.execute(text(DB_VERSIONS_SQL)).one()
    except Exception as exc:  # noqa: BLE001 - recorded as unavailable, never raised or omitted
        reason = f"{UNAVAILABLE}: {type(exc).__name__}"
        return {"postgresql_server": reason, "pgvector": reason}
    return {
        "postgresql_server": str(server) if server else f"{UNAVAILABLE}: not reported",
        "pgvector": str(vector) if vector else f"{UNAVAILABLE}: extension not installed",
    }


def database_not_connected() -> dict[str, str]:
    """For a runner that never connects to a database: recorded explicitly, not omitted."""
    reason = f"{UNAVAILABLE}: this runner does not connect to a database"
    return {"postgresql_server": reason, "pgvector": reason}


def _cpu_name() -> str:
    if sys.platform == "win32":
        try:
            import winreg

            key = winreg.OpenKey(  # read-only registry query
                winreg.HKEY_LOCAL_MACHINE, r"HARDWARE\DESCRIPTION\System\CentralProcessor\0"
            )
            with key:
                return str(winreg.QueryValueEx(key, "ProcessorNameString")[0]).strip()
        except OSError:
            pass
    cpuinfo = Path("/proc/cpuinfo")
    if cpuinfo.is_file():
        for line in cpuinfo.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.startswith("model name"):
                return line.split(":", 1)[1].strip()
    return platform.processor() or NOT_MEASURED


def _ram_bytes() -> int | str:
    if sys.platform == "win32":
        import ctypes

        class MemoryStatusEx(ctypes.Structure):
            _fields_ = [  # noqa: RUF012 - ctypes layout
                ("dwLength", ctypes.c_ulong),
                ("dwMemoryLoad", ctypes.c_ulong),
                ("ullTotalPhys", ctypes.c_ulonglong),
                ("ullAvailPhys", ctypes.c_ulonglong),
                ("ullTotalPageFile", ctypes.c_ulonglong),
                ("ullAvailPageFile", ctypes.c_ulonglong),
                ("ullTotalVirtual", ctypes.c_ulonglong),
                ("ullAvailVirtual", ctypes.c_ulonglong),
                ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
            ]

        status = MemoryStatusEx()
        status.dwLength = ctypes.sizeof(MemoryStatusEx)
        if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status)):  # type: ignore[attr-defined]
            return int(status.ullTotalPhys)
        return NOT_MEASURED
    try:
        return int(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES"))
    except (ValueError, OSError, AttributeError):
        return NOT_MEASURED


def hardware() -> dict[str, Any]:
    ram = _ram_bytes()
    return {
        "cpu": _cpu_name(),
        "machine": platform.machine() or NOT_MEASURED,
        "logical_processors": os.cpu_count() or NOT_MEASURED,
        "physical_cores": NOT_MEASURED,  # needs psutil or WMI; not a dependency
        "ram_gib": round(ram / 2**30, 1) if isinstance(ram, int) else ram,
        "os": platform.platform(),
        "python": platform.python_version(),
        "python_implementation": platform.python_implementation(),
    }


def dataset_manifests(root: Path = ROOT) -> dict[str, str]:
    return {
        path.parent.name: sha256_file(path)
        for path in sorted((root / "data" / "synthetic").glob("*/manifest.json"))
    }


def build_manifest(root: Path = ROOT) -> dict[str, Any]:
    lock = root / "uv.lock"
    return {
        "schema": MANIFEST_SCHEMA,
        "created_at": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
        "git": git_state(root),
        "code_digest": code_digest(root),
        "code_digest_scope": CODE_DIGEST_SCOPE,
        "code_files": len(code_files(root)),
        "code_root_files": list(CODE_ROOT_FILES),
        "digest_settings": list(DIGEST_SETTINGS),  # names only; values are never written
        "uv_lock_sha256": sha256_file(lock) if lock.is_file() else NOT_MEASURED,
        "python": platform.python_version(),
        "packages": package_versions(),
        "model_revisions": model_revisions(),
        "versions": version_constants(root),
        "reference_data_version": reference_data_version(),
        "datasets": dataset_manifests(root),
        "hardware": hardware(),
        "cost": {
            "external_api_and_model_service_usd": EXTERNAL_SPEND_USD,
            "local_compute": LOCAL_COMPUTE,
        },
    }


def write_json_new(path: Path, payload: dict[str, Any]) -> Path:
    """Write JSON to a new file; refuses to overwrite (exclusive create)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    data = (json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n").encode()
    with path.open("xb") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())
    return path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m evals.repro")
    parser.add_argument("--out", type=Path, required=True, help="new manifest path (never reused)")
    args = parser.parse_args(argv)
    try:
        path = write_json_new(args.out, build_manifest())
    except FileExistsError:
        message = f"refused: {args.out} already exists; a manifest is never overwritten"
        print(message, file=sys.stderr)
        return 2
    print(f"manifest: {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
