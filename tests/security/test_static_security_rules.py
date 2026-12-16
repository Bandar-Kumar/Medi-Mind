"""WS3 static rules: S2 (SQL construction), S6 (HTML rendering), S8 (UI module state) and S10a
(network imports) — PHASE_8_PLAN §9.

These read the source with ``ast``; nothing is imported or executed. A rule that needs an exception
names it here, with the reason, so a new exception is a reviewed change to this file.

**Claim limit (S10a):** the network rule proves only that MediMind's own code has no other direct
network imports. It says nothing about third-party libraries; runtime behaviour is covered by
``test_network_runtime.py``, and complete network isolation is not claimed (docs/SECURITY.md).
"""

import ast
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]  # tests/security/<file> -> repository root
APP = REPO_ROOT / "app"
APP_FILES = sorted(p for p in APP.rglob("*.py") if "__pycache__" not in p.parts)


def _tree(path: Path) -> ast.Module:
    return ast.parse(path.read_text(encoding="utf-8"), filename=str(path))


def _rel(path: Path) -> str:
    """Repository-relative POSIX path, the form used by the allowlists and messages."""
    return path.relative_to(REPO_ROOT).as_posix()


# --- S2: SQL text is never built from runtime strings -------------------------------------------

# (file, a fragment of the f-string's source): each builds SQL from a module constant or an int().
DYNAMIC_SQL_ALLOWLIST = {
    ("app/records/workflows.py", "SET LOCAL lock_timeout"),  # LOCK_TIMEOUT: a module constant
    ("app/records/workflows.py", "interval '"),  # int(older_than_seconds): an integer only
    ("app/records/health.py", "SET_READ_ONLY"),  # a fixed literal constant (pinned below)
}


def _imports_sqlalchemy_text(tree: ast.Module) -> bool:
    return any(
        isinstance(node, ast.ImportFrom)
        and node.module == "sqlalchemy"
        and any(alias.name == "text" for alias in node.names)
        for node in ast.walk(tree)
    )


def test_sqlalchemy_text_is_only_called_with_literal_sql() -> None:
    violations = []
    for path in APP_FILES:
        tree = _tree(path)
        if not _imports_sqlalchemy_text(tree):
            continue
        source = path.read_text(encoding="utf-8")
        for node in ast.walk(tree):
            if not (isinstance(node, ast.Call) and getattr(node.func, "id", None) == "text"):
                continue
            argument = node.args[0] if node.args else None
            if isinstance(argument, ast.Constant) and isinstance(argument.value, str):
                continue
            fragment = ast.get_source_segment(source, argument) or ""
            if any(
                _rel(path) == file and marker in fragment for file, marker in DYNAMIC_SQL_ALLOWLIST
            ):
                continue
            violations.append(f"{_rel(path)}:{node.lineno}")
    assert not violations, f"text() with non-literal SQL: {violations}"


def test_the_allowlisted_dynamic_sql_still_uses_only_a_constant_or_an_int() -> None:
    source = (REPO_ROOT / "app" / "records" / "workflows.py").read_text(encoding="utf-8")
    assert "text(f\"SET LOCAL lock_timeout = '{LOCK_TIMEOUT}'\")" in source
    assert "text(f\"interval '{int(older_than_seconds)} seconds'\")" in source
    assert "\nLOCK_TIMEOUT" in source  # defined at module level


def test_the_allowlisted_read_only_statement_is_a_fixed_literal() -> None:
    source = (REPO_ROOT / "app" / "records" / "health.py").read_text(encoding="utf-8")
    assert '\nSET_READ_ONLY = "SET TRANSACTION READ ONLY"\n' in source
    assert source.count("SET_READ_ONLY") == 2  # the definition and the single text() call


def test_no_raw_driver_sql_or_string_formatted_queries() -> None:
    violations = []
    for path in APP_FILES:
        for node in ast.walk(_tree(path)):
            raw = ("exec_driver_sql", "executescript")
            if isinstance(node, ast.Attribute) and node.attr in raw:
                violations.append(f"{_rel(path)}:{node.lineno} {node.attr}")
    assert not violations


# --- S6: no raw HTML rendering in the UI ---------------------------------------------------------


def test_no_unsafe_html_rendering() -> None:
    violations = []
    for path in APP_FILES:
        for node in ast.walk(_tree(path)):
            if isinstance(node, ast.keyword) and node.arg == "unsafe_allow_html":
                violations.append(f"{_rel(path)}:{node.value.lineno} unsafe_allow_html")
            if isinstance(node, ast.Attribute) and node.attr == "html":
                base = getattr(node.value, "id", "") or getattr(node.value, "attr", "")
                if base in ("st", "components", "v1"):
                    violations.append(f"{_rel(path)}:{node.lineno} {base}.html")
            if isinstance(node, ast.ImportFrom | ast.Import):
                module = node.module if isinstance(node, ast.ImportFrom) else None
                names = [module or ""] + [a.name for a in node.names]
                if any(n.startswith("streamlit.components") for n in names):
                    violations.append(f"{_rel(path)}:{node.lineno} streamlit.components")
    assert not violations, violations


# --- S8: no shared mutable state at UI module level ---------------------------------------------

_MUTABLE_CALLS = {"dict", "list", "set", "defaultdict", "OrderedDict", "deque", "Counter"}


def test_ui_modules_hold_no_lowercase_module_level_mutable_state() -> None:
    """Streamlit imports UI modules once per process, so a module-level container would be shared
    by every session. ALL_CAPS names are read-only constants by convention and are allowed."""
    violations = []
    for path in sorted((APP / "ui").glob("*.py")):
        for node in _tree(path).body:
            targets = node.targets if isinstance(node, ast.Assign) else []
            if isinstance(node, ast.AnnAssign):
                targets = [node.target]
            value = getattr(node, "value", None)
            mutable = isinstance(value, ast.Dict | ast.List | ast.Set) or (
                isinstance(value, ast.Call) and getattr(value.func, "id", "") in _MUTABLE_CALLS
            )
            for target in targets:
                name = getattr(target, "id", "")
                if mutable and name and not name.isupper():
                    violations.append(f"{_rel(path)}:{node.lineno} {name}")
    assert not violations, violations


# --- S10a: network imports only where reviewed -------------------------------------------------

NETWORK_MODULES = (
    "socket", "urllib.request", "urllib.error", "http.client", "requests", "httpx", "aiohttp",
    "urllib3", "ftplib", "smtplib", "websocket", "websockets", "paramiko",
)  # fmt: skip
NETWORK_ALLOWLIST = {
    "app/llm/openai_compatible.py": "the optional LLM adapter; loopback-only unless allowed",
    "app/core/health.py": "TCP reachability probe of the configured database",
    "app/records/db.py": "TCP reachability probe of the configured database",
}


def test_network_modules_are_imported_only_by_reviewed_files() -> None:
    violations = []
    for path in APP_FILES:
        if _rel(path) in NETWORK_ALLOWLIST:
            continue
        for node in ast.walk(_tree(path)):
            names: list[str] = []
            if isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            elif isinstance(node, ast.ImportFrom) and node.module:
                names = [node.module]
            for name in names:
                if any(name == m or name.startswith(m + ".") for m in NETWORK_MODULES):
                    violations.append(f"{_rel(path)}:{node.lineno} {name}")
    assert not violations, violations


@pytest.mark.parametrize("path", sorted(NETWORK_ALLOWLIST))
def test_every_network_allowlist_entry_still_exists(path: str) -> None:
    assert (REPO_ROOT / path).is_file()


def test_model_loading_defaults_to_the_local_cache_only() -> None:
    """Every ``from_pretrained`` site passes ``local_files_only`` (S10b static half)."""
    for path in APP_FILES:
        source = path.read_text(encoding="utf-8")
        if "from_pretrained(" in source:
            assert "local_files_only" in source, _rel(path)
    models = (REPO_ROOT / "app" / "retrieval" / "models.py").read_text(encoding="utf-8")
    assert '"local_files_only": not self.allow_download' in models
    assert "allow_download: bool = False" in models
