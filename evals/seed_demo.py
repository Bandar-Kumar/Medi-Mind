"""Guarded setup of the demo database ``medimind_demo`` (Phase 9 Task B2; PHASE_9_PLAN §5.2).

    uv run --no-sync python -m evals.seed_demo check    # read-only: settings and live target
    uv run --no-sync python -m evals.seed_demo migrate  # schema to head + reference data
    uv run --no-sync python -m evals.seed_demo seed     # build data/demo/demo_v1, upload, process
    uv run --no-sync python -m evals.seed_demo setup    # check, migrate, seed in one command

The demo settings come from per-terminal environment variables (``.env`` is never edited); see
docs/DEMO.md. Every subcommand refuses unless ALL of these hold, and re-checks them against the
live connection before its first write:

- the configured database name is exactly ``medimind_demo`` (``medimind`` and ``medimind_test``
  are refused by name) and the live ``current_database()`` is ``medimind_demo``, on both the
  migration connection and the application's own engine;
- the host is a literal loopback IP address;
- ``MEDIMIND_DEMO_MODE`` is on and the LLM provider is ``none`` (no model server is needed);
- ``MEDIMIND_DATA_DIR`` is inside ``data/demo/`` (demo originals never mix with application data).

Data goes in only through the application's services: ``create_patient``, ``upload_document``
and ``run_document_pipeline`` (facts are never inserted by hand). Rerunning is safe and never
duplicates anything: an existing demo patient (same fictional name and date of birth) is reused,
the same PDF bytes return the existing document, and completed pipeline stages report
``already_done``. An interrupted seed is reported and resumed by the next run; nothing is ever
reset, deleted or cleaned up automatically. Output holds document keys, counts and states only.
"""

import argparse
import datetime as dt
import ipaddress
import json
import os
import sys
import uuid
from collections.abc import Callable
from typing import Any

from evals.run_system import terminal_ok, terminal_state
from evals.synthetic import demo

DEMO_DB = "medimind_demo"
PROTECTED_DBS = ("medimind", "medimind_test")
ROOT = demo.ROOT
DEMO_ROOT = ROOT / "data" / "demo"
DATASET_DIR = demo.DEFAULT_OUT


class SeedError(Exception):
    """A refusal or a failed step; the message names settings, never their values or data."""


# --- guards -------------------------------------------------------------------------------------


def _is_loopback_ip(host: str) -> bool:
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False  # names such as "localhost" are not accepted: they depend on resolution


def settings_refusal(settings: Any, *, for_seed: bool = False) -> str | None:
    """Why these settings must not be used for the demo (None = acceptable)."""
    if settings.db_name in PROTECTED_DBS:
        return f"refused: MEDIMIND_DB_NAME is a protected database; the demo uses {DEMO_DB}"
    if settings.db_name != DEMO_DB:
        return f"refused: MEDIMIND_DB_NAME must be exactly {DEMO_DB}"
    if not _is_loopback_ip(settings.db_host):
        return "refused: MEDIMIND_DB_HOST must be a loopback IP address such as 127.0.0.1"
    if not settings.demo_mode:
        return "refused: MEDIMIND_DEMO_MODE must be true"
    if settings.llm_provider != "none":
        return "refused: MEDIMIND_LLM_PROVIDER must be none"
    data_dir = (ROOT / settings.data_dir).resolve()
    if not data_dir.is_relative_to(DEMO_ROOT.resolve()):
        return "refused: MEDIMIND_DATA_DIR must be inside data/demo"
    if for_seed and settings.embedding_model_revision is None:
        return "refused: MEDIMIND_EMBEDDING_MODEL_REVISION is not set (indexing needs it)"
    return None


def live_database(settings: Any) -> tuple[str, str]:
    """``current_database()`` on a fresh read-only connection and on the application engine."""
    from sqlalchemy import text

    from app.records.db import create_db_engine, session_scope

    engine = create_db_engine(settings, pooled=False, read_only=True)
    try:
        with engine.connect() as connection:
            direct = connection.execute(text("SELECT current_database()")).scalar_one()
    finally:
        engine.dispose()
    with session_scope() as session:
        service = session.execute(text("SELECT current_database()")).scalar_one()
    return direct, service


LiveProbe = Callable[[Any], tuple[str, str]]


def guard(settings: Any, probe: LiveProbe | None = None, *, for_seed: bool = False) -> None:
    """Refuse unless the settings AND the live connections point at the demo database."""
    reason = settings_refusal(settings, for_seed=for_seed)
    if reason is not None:
        raise SeedError(reason)
    for name in (probe or live_database)(settings):
        if name != DEMO_DB:
            raise SeedError(f"refused: the live connection is not {DEMO_DB}")


# --- steps --------------------------------------------------------------------------------------


def check(settings: Any, probe: LiveProbe | None = None) -> dict[str, Any]:
    """Read-only: the guards, the schema revision and how much demo data exists."""
    from app.records.migrations import schema_status

    guard(settings, probe)
    status = schema_status(settings)
    result: dict[str, Any] = {
        "database": DEMO_DB,
        "schema": status.state.value,
        "revision": status.current,
        "head": status.head,
    }
    if status.state.value == "at_head":
        found = _existing_patients()
        result["demo_patients"] = sum(len(ids) for ids in found.values())
    return result


def migrate(settings: Any, probe: LiveProbe | None = None) -> dict[str, Any]:
    """Schema to head and the reference data (both idempotent). Never downgrades."""
    from app.records.migrations import run_upgrade
    from app.services.reference_data import seed_reference

    guard(settings, probe)  # re-checked immediately before the first write
    head = run_upgrade(settings)
    seeded, version = seed_reference()
    return {"revision": head, "reference_version": version, "reference": str(seeded)}


def _existing_patients() -> dict[str, list[uuid.UUID]]:
    from app.records.repositories import list_patients

    wanted = {
        (p.display_name, dt.date.fromisoformat(p.date_of_birth)): p.patient_key
        for p in (demo.PATIENT_A, demo.PATIENT_B)
    }
    found: dict[str, list[uuid.UUID]] = {key: [] for key in wanted.values()}
    for patient in list_patients():
        key = wanted.get((patient.display_name, patient.date_of_birth))
        if key is not None and patient.is_synthetic:
            found[key].append(patient.id)
    return found


def _patient_ids(created: list[str]) -> dict[str, uuid.UUID]:
    """The demo patients, reused if present; refuses if one exists more than once."""
    from app.records.repositories import create_patient

    found = _existing_patients()
    ids: dict[str, uuid.UUID] = {}
    for patient in (demo.PATIENT_A, demo.PATIENT_B):
        existing = found[patient.patient_key]
        if len(existing) > 1:
            raise SeedError(f"refused: demo patient {patient.patient_key} exists more than once")
        if existing:
            ids[patient.patient_key] = existing[0]
            continue
        birth = dt.date.fromisoformat(patient.date_of_birth)
        ref = create_patient(patient.display_name, is_synthetic=True, date_of_birth=birth)
        ids[patient.patient_key] = ref.id
        created.append(patient.patient_key)
    return ids


def seed(settings: Any, probe: LiveProbe | None = None,
         emit: Callable[[dict], None] = lambda row: None) -> dict[str, Any]:  # fmt: skip
    """Build (or verify) the demo PDFs, then upload and process each through the services."""
    from app.core.errors import DocumentValidationError
    from app.records.migrations import schema_status
    from app.services import ui_runtime
    from app.services.document_pipeline import run_document_pipeline
    from app.services.library import get_document
    from app.services.upload_document import upload_document

    guard(settings, probe, for_seed=True)
    if schema_status(settings).state.value != "at_head":
        raise SeedError("refused: the demo schema is not at head (run `migrate` first)")
    demo.build(DATASET_DIR)
    data = demo.load_manifest(DATASET_DIR)
    parser = ui_runtime.make_parser(settings)
    embedder = ui_runtime.make_embedder(settings)
    guard(settings, probe, for_seed=True)  # re-checked immediately before the first write
    created: list[str] = []
    ids = _patient_ids(created)
    rows: list[dict[str, Any]] = []
    current = None
    try:
        for doc in data["documents"]:
            current = doc["key"]
            patient_id = ids[doc["patient_key"]]
            pdf = (DATASET_DIR / doc["file"]).read_bytes()
            try:
                uploaded = upload_document(
                    settings, patient_id, pdf, original_filename=f"{doc['key']}.pdf"
                )
            except DocumentValidationError as exc:
                observed = terminal_state(exc.reason, None, [])
            else:
                document_id = uploaded.document.id
                result = run_document_pipeline(
                    settings, parser, embedder, patient_id, document_id
                )  # idempotent: completed stages report already_done
                stages = [{"stage": s.stage, "status": s.status, "reason": s.reason}
                          for s in result.stages]  # fmt: skip
                status = get_document(patient_id, document_id).processing_status
                observed = terminal_state(None, status, stages)
                observed["duplicate_upload"] = uploaded.duplicate
            row = {"key": doc["key"], "expected": doc["expected"]["state"],
                   "observed": observed["state"], "reason": observed.get("reason"),
                   "as_expected": terminal_ok(doc["expected"], observed),
                   "reused": observed.get("duplicate_upload", False)}  # fmt: skip
            rows.append(row)
            emit(row)
    except Exception as exc:
        raise SeedError(
            f"interrupted at {current} ({type(exc).__name__}); nothing was cleaned up. "
            "Rerun `seed`: finished documents are reused, the rest resume."
        ) from None
    return {
        "patients_created": created,
        "documents": len(rows),
        "as_expected": sum(r["as_expected"] for r in rows),
        "unexpected": [r["key"] for r in rows if not r["as_expected"]],
        "reused": sum(r["reused"] for r in rows),
    }


# --- command line -------------------------------------------------------------------------------


def _print(value: dict[str, Any]) -> None:
    print(json.dumps(value, sort_keys=True, default=str))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m evals.seed_demo")
    parser.add_argument("step", choices=("check", "migrate", "seed", "setup"))
    args = parser.parse_args(argv)
    os.environ["HF_HUB_OFFLINE"] = "1"  # never download a model
    os.environ["TRANSFORMERS_OFFLINE"] = "1"
    from app.core.config import get_settings
    from app.core.errors import MediMindError

    try:
        settings = get_settings()
        steps = ("check", "migrate", "seed") if args.step == "setup" else (args.step,)
        for step in steps:
            if step == "check":
                _print({"step": "check", **check(settings)})
            elif step == "migrate":
                _print({"step": "migrate", **migrate(settings)})
            else:
                outcome = seed(settings, emit=lambda row: _print({"document": row}))
                _print({"step": "seed", **outcome})
                if outcome["unexpected"]:
                    print("finding: some documents are not in their planned state",
                          file=sys.stderr)  # fmt: skip
                    return 2
    except (SeedError, demo.DemoBuildError, MediMindError) as exc:
        print(str(exc), file=sys.stderr)  # sanitized messages: settings named, never values
        return 1
    except Exception as exc:  # driver errors can carry connection details: class name only
        print(f"failed: {type(exc).__name__} (is the database running and created?)",
              file=sys.stderr)  # fmt: skip
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
