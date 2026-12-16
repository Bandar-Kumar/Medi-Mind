"""Operational statistics for ``python -m app stats`` (Phase 8 WS5 part 4; PHASE_8_PLAN §11.4).

Privacy boundary (ADR-048):
- the numbers come from one fixed, aggregate-only records function,
  ``operational_aggregates``: counts and duration percentiles grouped by stage, status, step,
  error kind and closed reason. It takes no filter and returns no row, identifier, name, file
  name, text or timestamp;
- this module only formats those numbers. It adds nothing from the database and never asks for
  a patient's or a document's data;
- the stats transaction is read-only and rolled back: nothing is recovered, retried or written.
  The stale-claim count is reported, never acted on (recovery stays explicit, ADR-032).
"""

import json
from collections.abc import Callable

from app.records.repositories import STALE_CLAIM_SECONDS, OpsAggregates, operational_aggregates

STATS_FORMATS = ("text", "json")


def read_stats(reader: Callable[[], OpsAggregates] = operational_aggregates) -> OpsAggregates:
    """The current aggregates (``reader`` is replaceable in tests)."""
    return reader()


def _section(title: str, values: dict[str, int] | dict[str, float], unit: str = "") -> list[str]:
    lines = [title]
    if not values:
        return [*lines, "  (none)"]
    width = max(len(key) for key in values)
    for key in sorted(values):
        value = values[key]
        shown = f"{value:.1f}" if isinstance(value, float) else str(value)
        lines.append(f"  {key:<{width}}  {shown}{unit}")
    return lines


def format_stats(stats: OpsAggregates, output: str = "text") -> str:
    """Text for people, or JSON (sorted keys) for scripts. Aggregates only."""
    if output not in STATS_FORMATS:
        raise ValueError("output must be 'text' or 'json'")
    if output == "json":
        return json.dumps(stats.model_dump(mode="json"), indent=2, sort_keys=True)
    lines = [
        "MediMind operational statistics (aggregates only; no patient or document data)",
        "",
        *_section("Pipeline runs (stage.status):", stats.pipeline_runs),
        "",
        *_section("Pipeline failures (stage.error_kind):", stats.pipeline_failures),
        "",
        *_section("Pipeline durations, succeeded runs:", stats.pipeline_duration_ms, " ms"),
        "",
        f"Stale parse claims (running > {STALE_CLAIM_SECONDS} s): {stats.stale_parse_claims}"
        + (
            " (nothing was recovered; recovery is explicit, see docs/RELIABILITY.md)"
            if stats.stale_parse_claims
            else ""
        ),
        "",
        *_section("Workflow runs (status):", stats.workflow_runs),
        "",
        *_section("Workflow runs closed (reason):", stats.workflow_closed),
        "",
        *_section("Workflow steps (step.status):", stats.workflow_steps),
        "",
        *_section("Workflow step durations (succeeded):", stats.workflow_step_duration_ms, " ms"),
    ]
    return "\n".join(lines)
