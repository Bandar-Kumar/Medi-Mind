"""Scope of ``evals.repro.code_digest`` (Phase 8 review item 3): what changes it and what does not.
Also the run metadata ``database_versions`` (with a fake connection; no database is used).

Builds a tiny fake repository in ``tmp_path``; never hashes the real tree or reads ``.env``.
"""

from contextlib import contextmanager
from pathlib import Path
from types import SimpleNamespace

import pytest

from evals import repro


def _settings(**overrides: object) -> SimpleNamespace:
    values: dict[str, object] = dict.fromkeys(repro.DIGEST_SETTINGS)
    values.update(max_pages=20, llm_provider="none")
    values.update(db_password="secret-a", llm_api_key="key-a", db_name="medimind_test")
    values.update(overrides)
    return SimpleNamespace(**values)


@pytest.fixture
def tree(tmp_path: Path) -> Path:
    files = {
        "app/core/config.py": "X = 1\n",
        "app/extraction/reference/analytes_v1.csv": "key,name\nhb,Haemoglobin\n",
        "evals/run_system.py": "Y = 2\n",
        "migrations/versions/0001_init.py": "Z = 3\n",
        "pyproject.toml": "[project]\n",
        "uv.lock": "lock\n",
        "alembic.ini": "[alembic]\n",
        ".python-version": "3.12\n",
        "docker-compose.yml": "services: {}\n",
    }
    for relative, text in files.items():
        path = tmp_path / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8")
    return tmp_path


def _digest(root: Path, **overrides: object) -> str:
    return repro.code_digest(root, settings=_settings(**overrides))


@pytest.mark.parametrize(
    "relative",
    [
        "app/core/config.py",
        "app/extraction/reference/analytes_v1.csv",
        "evals/run_system.py",
        "migrations/versions/0001_init.py",
        "pyproject.toml",
        "uv.lock",
        "alembic.ini",
        ".python-version",
        "docker-compose.yml",
    ],
)
def test_every_included_input_changes_the_digest(tree: Path, relative: str) -> None:
    before = _digest(tree)
    with (tree / relative).open("a", encoding="utf-8") as handle:
        handle.write("# changed\n")
    assert _digest(tree) != before


@pytest.mark.parametrize(
    "relative",
    [
        "evals/reports/system_v1/system_dev.json",
        "evals/work/system_v1/heldout.state.json",
        "app/core/__pycache__/config.cpython-312.pyc",
        "data/synthetic/system_v1/manifest.json",
        "tests/test_anything.py",
        "docs/EVALUATION_REPORT.md",
        ".env",
    ],
)
def test_excluded_paths_do_not_change_the_digest(tree: Path, relative: str) -> None:
    before = _digest(tree)
    path = tree / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("anything\n", encoding="utf-8")
    assert _digest(tree) == before


def test_a_missing_root_file_changes_the_digest(tree: Path) -> None:
    before = _digest(tree)
    (tree / "uv.lock").unlink()
    assert _digest(tree) != before


def test_a_result_affecting_setting_changes_the_digest(tree: Path) -> None:
    assert _digest(tree, max_pages=30) != _digest(tree)
    assert _digest(tree, copilot_retrieval_mode="hybrid") != _digest(tree)


def test_secrets_and_location_settings_are_not_part_of_the_digest(tree: Path) -> None:
    base = _digest(tree)
    assert _digest(tree, db_password="secret-b", llm_api_key="key-b") == base
    assert _digest(tree, db_name="other") == base


def test_the_fingerprint_holds_only_the_allowlisted_names() -> None:
    fingerprint = repro.settings_fingerprint(_settings()).decode()
    assert "secret-a" not in fingerprint and "key-a" not in fingerprint
    for name in repro.DIGEST_SETTINGS:
        assert f'"{name}"' in fingerprint


# --- run metadata: database versions (fakes only) --------------------------------------------


def _fake_connect(row: tuple[object, object]):
    @contextmanager
    def connect(settings: object):
        result = SimpleNamespace(one=lambda: row)
        yield SimpleNamespace(execute=lambda statement: result)

    return connect


def test_database_versions_reports_the_server_and_pgvector_versions() -> None:
    versions = repro.database_versions(object(), connect=_fake_connect(("18.1", "0.8.0")))
    assert versions == {"postgresql_server": "18.1", "pgvector": "0.8.0"}


def test_a_missing_pgvector_extension_is_recorded_as_unavailable() -> None:
    versions = repro.database_versions(object(), connect=_fake_connect(("18.1", None)))
    assert versions["pgvector"] == "unavailable: extension not installed"


def test_a_failed_read_is_recorded_as_unavailable_with_the_class_name_only() -> None:
    @contextmanager
    def failing(settings: object):
        raise ConnectionError("host=db password=secret-a")
        yield

    versions = repro.database_versions(object(), connect=failing)
    assert versions == {
        "postgresql_server": "unavailable: ConnectionError",
        "pgvector": "unavailable: ConnectionError",
    }
    assert "secret-a" not in str(versions)


def test_the_code_digest_never_reads_the_database_versions(
    tree: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def forbidden(*args: object, **kwargs: object) -> dict[str, str]:
        raise AssertionError("code_digest must not read run metadata")

    monkeypatch.setattr(repro, "database_versions", forbidden)
    assert len(_digest(tree)) == 64
