"""Phase 8 WS5 part 4: the aggregate-only ``stats`` boundary (PHASE_8_PLAN §11.4, R2-5; ADR-048).

No database: a recording fake session stands in for PostgreSQL, so these tests prove what the
function *asks for* (fixed aggregate statements in a read-only, rolled-back transaction) and what
it *returns* (counts and durations under allowlisted keys). The real queries run against
``medimind_test`` only in the verification pass.
"""

import ast
import inspect
import json
import typing
from pathlib import Path
from typing import Any

import pytest

from app import main as main_module
from app.main import EXIT_OK, main
from app.records import repositories
from app.records.repositories import STATS_OTHER, OpsAggregates, operational_aggregates
from app.services import ops_stats
from app.services.ops_stats import format_stats, read_stats

SENTINEL = "Zebulon-Quartz-7781"  # stands in for a name, a filename or free text


class _Result:
    def __init__(self, rows: list[tuple[Any, ...]]) -> None:
        self._rows = rows

    def all(self) -> list[tuple[Any, ...]]:
        return self._rows

    def scalar_one(self) -> Any:
        return self._rows[0][0]


class _Session:
    """Records every statement; answers each query in order from ``answers``."""

    def __init__(self, answers: list[list[tuple[Any, ...]]]) -> None:
        self.statements: list[str] = []
        self.answers = list(answers)
        self.rolled_back = False
        self.committed = False

    def execute(self, statement: Any) -> _Result:
        sql = str(statement)
        self.statements.append(sql)
        if sql.startswith("SET TRANSACTION"):
            return _Result([])
        return _Result(self.answers.pop(0))

    def rollback(self) -> None:
        self.rolled_back = True

    def commit(self) -> None:
        self.committed = True

    def close(self) -> None:
        pass


def _answers(**overrides: list[tuple[Any, ...]]) -> list[list[tuple[Any, ...]]]:
    """Answers in the function's query order."""
    default = {
        "runs": [("parse", "succeeded", 4), ("index", "failed", 1)],
        "failures": [("index", "model_not_available", 1)],
        "run_durations": [("parse", 1200.0, 3400.0)],
        "stale": [(2,)],
        "workflow": [("approved", 3), ("failed", 1)],
        "closed": [("db_error", 1)],
        "steps": [("gather", "succeeded", 4)],
        "step_durations": [("gather", 15.0, 40.0)],
    }
    default.update(overrides)
    return list(default.values())


def _run(answers: list[list[tuple[Any, ...]]]) -> tuple[OpsAggregates, _Session]:
    session = _Session(answers)
    result = operational_aggregates(factory=lambda: session)  # type: ignore[arg-type,return-value]
    return result, session


# --- the return type ------------------------------------------------------------------------------

ALLOWED_ANNOTATIONS = {
    "dict[str, StrictInt]",
    "dict[str, StrictFloat]",
    "StrictInt",
}


def test_the_result_model_holds_only_counts_and_durations() -> None:
    hints = typing.get_type_hints(OpsAggregates)
    source = ast.parse(inspect.getsource(OpsAggregates))
    annotations = {
        node.target.id: ast.unparse(node.annotation)
        for node in ast.walk(source)
        if isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name)
    }
    assert "model_config" not in annotations  # a plain assignment, never a data field
    assert set(annotations) == set(hints) == set(OpsAggregates.model_fields)
    assert set(annotations.values()) <= ALLOWED_ANNOTATIONS
    for name in annotations:
        for banned in ("id", "uuid", "name", "file", "text", "time", "date", "patient", "document"):
            assert banned not in name.split("_"), name


def test_the_result_model_is_frozen_and_rejects_extra_or_wrong_types() -> None:
    result, _ = _run(_answers())
    with pytest.raises(Exception):  # noqa: B017 - pydantic's frozen error type
        result.stale_parse_claims = 5  # type: ignore[misc]
    with pytest.raises(Exception):  # noqa: B017
        OpsAggregates(**result.model_dump(), patient_id="x")
    with pytest.raises(Exception):  # noqa: B017 - strict: a string is never a count
        OpsAggregates(**{**result.model_dump(), "stale_parse_claims": "2"})


# --- the statements -------------------------------------------------------------------------------


def test_the_transaction_is_read_only_first_and_rolled_back() -> None:
    _, session = _run(_answers())
    assert session.statements[0] == "SET TRANSACTION READ ONLY"
    assert session.rolled_back
    for sql in session.statements[1:]:
        assert sql.lstrip().upper().startswith("SELECT"), sql
        for verb in ("INSERT", "UPDATE", "DELETE", "ALTER", "CREATE", "DROP", "TRUNCATE"):
            assert verb not in sql.upper().split(), sql


def test_the_statements_never_select_or_group_by_identifying_columns() -> None:
    _, session = _run(_answers())
    assert len(session.statements) == 9  # the fixed set: SET + 8 aggregate queries
    for sql in session.statements[1:]:
        select_list = sql.upper().split("FROM")[0]
        for column in ("PATIENT_ID", ".ID,", "DOCUMENT_ID", "DISPLAY_NAME", "TEXT", "EXCERPT"):
            assert column not in select_list, sql
        if "GROUP BY" in sql.upper():
            grouped = sql.upper().split("GROUP BY")[1]
            for column in ("PATIENT_ID", "DOCUMENT_ID", "RUN_ID", "STARTED_AT", "CREATED_AT"):
                assert column not in grouped, sql


def test_the_function_takes_no_filter_argument() -> None:
    parameters = inspect.signature(operational_aggregates).parameters
    assert list(parameters) == ["factory"]
    assert parameters["factory"].kind is inspect.Parameter.KEYWORD_ONLY


# --- the keys -------------------------------------------------------------------------------------


def test_counts_are_keyed_by_stage_status_and_error_kind() -> None:
    result, _ = _run(_answers())
    assert result.pipeline_runs == {"parse.succeeded": 4, "index.failed": 1}
    assert result.pipeline_failures == {"index.model_not_available": 1}
    assert result.pipeline_duration_ms == {"parse.p50": 1200.0, "parse.p95": 3400.0}
    assert result.stale_parse_claims == 2
    assert result.workflow_runs == {"approved": 3, "failed": 1}
    assert result.workflow_closed == {"db_error": 1}
    assert result.workflow_steps == {"gather.succeeded": 4}
    assert result.workflow_step_duration_ms == {"gather.p50": 15.0, "gather.p95": 40.0}


@pytest.mark.parametrize(
    "hostile",
    [SENTINEL, "Index", "parse; DROP TABLE", "<script>", "a" * 41, "", None, 7],
)
def test_a_value_outside_the_allowlists_is_counted_as_other(hostile: object) -> None:
    result, _ = _run(
        _answers(
            runs=[(hostile, "succeeded", 1), ("parse", hostile, 2)],
            failures=[("parse", hostile, 3)],
            run_durations=[(hostile, 5.0, 9.0)],
            workflow=[(hostile, 4)],
            closed=[(hostile, 5)],
            steps=[(hostile, "succeeded", 6)],
            step_durations=[(hostile, 1.0, 2.0)],
        )
    )
    dumped = json.dumps(result.model_dump())
    assert SENTINEL not in dumped
    assert result.pipeline_runs == {f"{STATS_OTHER}.succeeded": 1, f"parse.{STATS_OTHER}": 2}
    assert result.pipeline_failures == {f"parse.{STATS_OTHER}": 3}
    assert result.pipeline_duration_ms == {}  # an unknown group's durations are dropped
    assert result.workflow_runs == {STATS_OTHER: 4}
    assert result.workflow_closed == {STATS_OTHER: 5}
    assert result.workflow_steps == {f"{STATS_OTHER}.succeeded": 6}
    assert result.workflow_step_duration_ms == {}


def test_groups_that_collapse_into_other_are_summed() -> None:
    result, _ = _run(_answers(workflow=[("x" * 50, 1), ("<b>", 2), ("approved", 3)]))
    assert result.workflow_runs == {STATS_OTHER: 3, "approved": 3}


def test_the_stage_allowlist_is_exactly_the_pipeline_stages() -> None:
    from app.services.document_pipeline import STAGES

    assert set(STAGES) == repositories.STATS_STAGES


# --- formatting and the command -------------------------------------------------------------------


def test_text_and_json_output_contain_only_the_aggregates() -> None:
    result, _ = _run(_answers())
    text = format_stats(result, "text")
    assert "parse.succeeded" in text and "aggregates only" in text
    assert "nothing was recovered" in text  # 2 stale claims: reported, not acted on
    assert json.loads(format_stats(result, "json")) == result.model_dump(mode="json")
    with pytest.raises(ValueError):
        format_stats(result, "csv")


def test_no_stale_claim_means_no_recovery_note() -> None:
    result, _ = _run(_answers(stale=[(0,)]))
    assert "nothing was recovered" not in format_stats(result)


def test_read_stats_uses_the_given_reader() -> None:
    result, _ = _run(_answers())
    assert read_stats(lambda: result) is result


def test_the_stats_command_prints_aggregates(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    result, _ = _run(_answers())
    monkeypatch.setattr(ops_stats, "read_stats", lambda: result)
    assert main(["stats", "--output", "json"]) == EXIT_OK
    assert json.loads(capsys.readouterr().out) == result.model_dump(mode="json")


def test_the_stats_command_sanitizes_a_database_error(
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    from sqlalchemy.exc import OperationalError

    def broken() -> OpsAggregates:
        raise OperationalError("SELECT 1", {"p": SENTINEL}, Exception(SENTINEL))

    monkeypatch.setattr(ops_stats, "read_stats", broken)
    assert main(["stats"]) != EXIT_OK
    captured = capsys.readouterr()
    assert SENTINEL not in captured.out + captured.err
    assert SENTINEL not in caplog.text


def test_the_stats_command_is_registered_and_read_only_by_source() -> None:
    assert "stats" in main_module.ARG_COMMANDS
    repo_root = Path(__file__).resolve().parents[1]  # tests/<file> -> repository root
    for path in (
        repo_root / "app" / "services" / "ops_stats.py",
        Path(inspect.getfile(main_module)),
    ):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        called = {
            node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
            for node in ast.walk(tree)
            if isinstance(node, ast.Call)
        }
        if path.name == "ops_stats.py":
            assert not called & {"write_text", "write_bytes", "open", "commit", "run_upgrade"}
