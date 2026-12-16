"""WS3 S1: inventory of cross-patient test coverage for the records layer (PHASE_8_PLAN §9).

``tests/test_architecture.py`` proves every public records function takes ``patient_id`` first.
``tests/integration/test_isolation_integration.py`` proves the Phase 2 repository functions behave
as "not found" across patients. This test closes the gap between them: every public, patient-scoped
function in ``app/records/`` must be named in at least one integration test, or be listed in
``NOT_YET_IN_AN_INTEGRATION_TEST`` with the reason.

The list may only shrink: a new scoped function must come with an integration test, and an entry
that gains one must be removed (the test fails either way). Status 2026-12-09: the 12 entries
first listed here (SEC-F3) are now exercised across patients by
``tests/integration/test_isolation_sweep_integration.py`` (written, NOT run yet), so the list is
empty and must stay empty.

Reads source only (``ast``); no database.
"""

import ast
import re
from pathlib import Path

RECORDS_MODULES = ("repositories", "chunks", "facts", "clinical", "longitudinal", "workflows")
REPO_ROOT = Path(__file__).resolve().parents[2]  # tests/security/<file> -> repository root
INTEGRATION_DIR = REPO_ROOT / "tests" / "integration"

NOT_YET_IN_AN_INTEGRATION_TEST: set[tuple[str, str]] = set()


def _scoped_functions() -> set[tuple[str, str]]:
    found = set()
    for module in RECORDS_MODULES:
        tree = ast.parse(
            (REPO_ROOT / "app" / "records" / f"{module}.py").read_text(encoding="utf-8")
        )
        for node in tree.body:
            if isinstance(node, ast.FunctionDef) and not node.name.startswith("_"):
                parameters = [argument.arg for argument in node.args.args]
                if parameters and parameters[0] == "patient_id":
                    found.add((module, node.name))
    return found


def _integration_source() -> str:
    return "\n".join(p.read_text(encoding="utf-8") for p in sorted(INTEGRATION_DIR.glob("*.py")))


def test_every_scoped_records_function_is_in_an_integration_test_or_listed() -> None:
    source = _integration_source()
    uncovered = {
        (module, name)
        for module, name in _scoped_functions()
        if not re.search(rf"\b{re.escape(name)}\b", source)
    }
    new = uncovered - NOT_YET_IN_AN_INTEGRATION_TEST
    assert not new, f"scoped records functions without any integration test: {sorted(new)}"


def test_the_not_yet_covered_list_only_shrinks() -> None:
    source = _integration_source()
    scoped = _scoped_functions()
    stale = {entry for entry in NOT_YET_IN_AN_INTEGRATION_TEST if entry not in scoped}
    assert not stale, f"listed functions that no longer exist or are no longer scoped: {stale}"
    now_covered = {
        entry
        for entry in NOT_YET_IN_AN_INTEGRATION_TEST
        if re.search(rf"\b{re.escape(entry[1])}\b", source)
    }
    assert not now_covered, f"remove these from the list (now tested): {sorted(now_covered)}"
