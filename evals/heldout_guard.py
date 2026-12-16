"""Atomic held-out guard with explicit states and owner-authorized recovery (ADR-047).

PHASE_8_PLAN §8.1 [R2-1]. Used by the NEW evaluation versions only (``system_v1``,
``agentic_workflows_v2``). The existing runners keep their marker files; they are documented, not
retrofitted (``evals/scorecard.py`` GUARD_INVENTORY).

Files, all under ``evals/work/<version>/`` (never deleted by code):
- ``heldout.state.json``: the lock AND the state. Created with ``O_CREAT | O_EXCL``, so of two
  processes that try at once exactly one wins; the other is refused and shown the state.
- ``heldout.<attempt_id>.partial.jsonl``: one JSON line per scored item, flushed and fsynced.
  Partials of earlier attempts are kept and never merged into a scored result.
- ``recovery.authorization.json``: written BY HAND by the owner to recover a failed or
  interrupted attempt. Its SHA-256 is recorded when used; a second use is refused.

States of an attempt: ``running`` -> ``completed`` | ``failed``; ``running`` -> ``interrupted``
only through an authorized recovery (the guard cannot tell a crashed process from a live one, so it
never relabels a running attempt by itself: a later invocation is refused and told why).
``completed`` is terminal: there is never a second held-out run, and dev runs are refused as soon
as the state file exists.

Completion only after persistence: each report is written to a temporary file, fsynced, then
hard-linked to its final name (``os.link`` fails if the name exists, so a report is never
overwritten), read back and hashed. Only then does the state become ``completed`` with the hashes.

State updates after the first write go to a temporary file and ``os.replace``. A failure records
the exception TYPE and MediMind error code only (never a message: safe logging, R2-4).

Nothing here retries, recovers or deletes on its own. Recovery is an explicit owner action.
"""

import datetime as dt
import hashlib
import json
import logging
import os
import uuid
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from app.core.events import EVAL_HELDOUT_STATE, log_event
from app.core.logging import error_code

logger = logging.getLogger(__name__)

RUNNING = "running"
FAILED = "failed"
INTERRUPTED = "interrupted"
COMPLETED = "completed"
RECOVERABLE = frozenset({FAILED, INTERRUPTED, RUNNING})  # RUNNING only via an authorization
STATE_FILE = "heldout.state.json"
AUTHORIZATION_FILE = "recovery.authorization.json"
AUTHORIZATION_KEYS = frozenset({"attempt_id", "reason", "date", "owner"})
SCHEMA = "medimind-heldout-guard-1"


class GuardError(Exception):
    """The guard refused: the message names states and ids only, never content."""


def _now() -> str:
    return dt.datetime.now(dt.UTC).isoformat(timespec="seconds")


def _dump(value: Any) -> bytes:
    return (json.dumps(value, indent=1, sort_keys=True) + "\n").encode("utf-8")


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _fsync_write(path: Path, data: bytes, *, exclusive: bool) -> None:
    flags = os.O_WRONLY | os.O_CREAT | (os.O_EXCL if exclusive else os.O_TRUNC)
    flags |= getattr(os, "O_BINARY", 0)
    fd = os.open(path, flags, 0o644)
    try:
        os.write(fd, data)
        os.fsync(fd)
    finally:
        os.close(fd)


@dataclass(frozen=True)
class Attempt:
    attempt_id: str
    attempt: int
    partial_path: Path


class HeldoutGuard:
    """One evaluation version's held-out lifecycle."""

    def __init__(self, work_dir: Path, version: str) -> None:
        self.work_dir = work_dir
        self.version = version
        self.state_path = work_dir / STATE_FILE
        self.authorization_path = work_dir / AUTHORIZATION_FILE

    # --- reading ---------------------------------------------------------------------------------

    def read_state(self) -> dict[str, Any] | None:
        if not self.state_path.is_file():
            return None
        return json.loads(self.state_path.read_text(encoding="utf-8"))

    def describe(self) -> str:
        state = self.read_state()
        if state is None:
            return f"{self.version}: held-out not started"
        last = state["attempts"][-1]
        note = ""
        if state["status"] == RUNNING:
            note = (
                " (or interrupted: the guard cannot detect a dead process; if no run is active, "
                "recovery needs the owner's recovery.authorization.json)"
            )
        return (
            f"{self.version}: held-out {state['status']}{note}; attempt {last['attempt']} "
            f"id {last['attempt_id']}"
        )

    def dev_allowed(self) -> bool:
        """Dev runs close as soon as a held-out attempt exists (any state)."""
        return not self.state_path.exists()

    def partial_counts(self) -> dict[str, int]:
        """Scored items persisted per attempt id (partials are never deleted)."""
        state = self.read_state() or {"attempts": []}
        counts = {}
        for attempt in state["attempts"]:
            path = self.work_dir / f"heldout.{attempt['attempt_id']}.partial.jsonl"
            counts[attempt["attempt_id"]] = (
                sum(1 for line in path.read_text(encoding="utf-8").splitlines() if line.strip())
                if path.is_file()
                else 0
            )
        return counts

    # --- the lock ---------------------------------------------------------------------------------

    def acquire(self, *, preconditions: Mapping[str, str]) -> Attempt:
        """Create the state file atomically (attempt 1) or refuse.

        ``preconditions``: the code digest, dataset and review hashes the runner verified; they
        are recorded so the report can show what the run was bound to.
        """
        self.work_dir.mkdir(parents=True, exist_ok=True)
        attempt = self._new_attempt(1)
        state = {
            "schema": SCHEMA,
            "version": self.version,
            "status": RUNNING,
            "preconditions": dict(preconditions),
            "attempts": [self._attempt_record(attempt)],
            "used_authorizations": [],
            "reports": {},
        }
        try:
            _fsync_write(self.state_path, _dump(state), exclusive=True)
        except FileExistsError:
            raise GuardError(f"refused: {self.describe()}") from None
        self._log(state, attempt)
        return attempt

    def recover(self, attempt_id: str, *, preconditions: Mapping[str, str]) -> Attempt:
        """Start attempt n+1 after a failed or interrupted one; needs the owner's authorization.

        Refused from ``completed``, for a different attempt, without the authorization file, with
        an authorization naming another attempt, or with an authorization already used.
        """
        state = self.read_state()
        if state is None:
            raise GuardError("refused: no held-out attempt to recover")
        if state["status"] == COMPLETED:
            raise GuardError("refused: the held-out run is completed; it is never run again")
        if state["status"] not in RECOVERABLE:
            raise GuardError(f"refused: state {state['status']} is not recoverable")
        last = state["attempts"][-1]
        if last["attempt_id"] != attempt_id:
            raise GuardError("refused: the attempt id is not the latest attempt")
        authorization = self._read_authorization(attempt_id)
        if authorization in state["used_authorizations"]:
            raise GuardError("refused: this recovery authorization was already used")
        if state["status"] == RUNNING:
            # Only here, with the owner's written authorization, is a running attempt relabelled.
            last["status"] = INTERRUPTED
            last["finished_at"] = _now()
        last["recovered_by_authorization"] = authorization
        attempt = self._new_attempt(last["attempt"] + 1)
        state["attempts"].append(self._attempt_record(attempt, authorization=authorization))
        state["used_authorizations"].append(authorization)
        state["status"] = RUNNING
        state["recovery_preconditions"] = dict(preconditions)
        self._replace_state(state)
        self._log(state, attempt)
        return attempt

    # --- during the run ---------------------------------------------------------------------------

    def record(self, attempt: Attempt, item: Mapping[str, Any]) -> None:
        """Append one scored item to the attempt's partial file (flush + fsync)."""
        line = json.dumps(item, sort_keys=True, ensure_ascii=False) + "\n"
        with attempt.partial_path.open("a", encoding="utf-8") as handle:
            handle.write(line)
            handle.flush()
            os.fsync(handle.fileno())

    def fail(self, attempt: Attempt, exc: BaseException) -> None:
        """Record ``failed`` with the exception type and error code only."""
        state = self._owned_state(attempt)
        last = state["attempts"][-1]
        last.update(
            status=FAILED,
            finished_at=_now(),
            exc_type=type(exc).__qualname__,
            error_code=error_code(exc),
        )
        state["status"] = FAILED
        self._replace_state(state)
        self._log(state, attempt)

    def complete(self, attempt: Attempt, reports: Mapping[Path, bytes]) -> dict[str, str]:
        """Persist every report (never overwriting), verify the hashes, THEN mark completed."""
        state = self._owned_state(attempt)
        for path in reports:
            if path.exists():
                raise GuardError(f"refused: report {path.name} already exists")
        hashes = {}
        for path, data in reports.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            temporary = path.with_name(f".{path.name}.{attempt.attempt_id}.tmp")
            _fsync_write(temporary, data, exclusive=True)
            try:
                os.link(temporary, path)  # atomic, and fails if the final name exists
            except FileExistsError:
                raise GuardError(f"refused: report {path.name} already exists") from None
            finally:
                temporary.unlink(missing_ok=True)
            written = _sha(path.read_bytes())
            if written != _sha(data):
                raise GuardError(f"report {path.name} does not match what was written")
            hashes[path.name] = written
        last = state["attempts"][-1]
        last.update(status=COMPLETED, finished_at=_now())
        state["status"] = COMPLETED
        state["reports"] = hashes
        self._replace_state(state)
        self._log(state, attempt)
        return hashes

    @contextmanager
    def failing_on_error(self, attempt: Attempt) -> Iterator[None]:
        """Record ``failed`` if the block raises; the exception still propagates."""
        try:
            yield
        except BaseException as exc:
            state = self.read_state()
            if state and state["status"] == RUNNING:
                self.fail(attempt, exc)
            raise

    def history(self) -> list[dict[str, Any]]:
        """Every attempt with its state, partial count and authorization (for the report header)."""
        state = self.read_state() or {"attempts": []}
        counts = self.partial_counts()
        return [
            {
                "attempt": a["attempt"],
                "attempt_id": a["attempt_id"],
                "status": a["status"],
                "started_at": a["started_at"],
                "finished_at": a.get("finished_at"),
                "exc_type": a.get("exc_type"),
                "error_code": a.get("error_code"),
                "partial_items": counts.get(a["attempt_id"], 0),
                "authorization_sha256": a.get("authorization_sha256"),
            }
            for a in state["attempts"]
        ]

    # --- internals --------------------------------------------------------------------------------

    def _new_attempt(self, number: int) -> Attempt:
        attempt_id = str(uuid.uuid4())
        return Attempt(attempt_id, number, self.work_dir / f"heldout.{attempt_id}.partial.jsonl")

    @staticmethod
    def _attempt_record(attempt: Attempt, authorization: str | None = None) -> dict[str, Any]:
        return {
            "attempt_id": attempt.attempt_id,
            "attempt": attempt.attempt,
            "status": RUNNING,
            "started_at": _now(),
            "authorization_sha256": authorization,
        }

    def _owned_state(self, attempt: Attempt) -> dict[str, Any]:
        state = self.read_state()
        if state is None or state["status"] != RUNNING:
            raise GuardError("refused: no running held-out attempt")
        if state["attempts"][-1]["attempt_id"] != attempt.attempt_id:
            raise GuardError("refused: the attempt is not the current attempt")
        return state

    def _read_authorization(self, attempt_id: str) -> str:
        if not self.authorization_path.is_file():
            raise GuardError(f"refused: recovery needs the owner's {AUTHORIZATION_FILE}")
        data = self.authorization_path.read_bytes()
        try:
            content = json.loads(data)
        except ValueError:
            raise GuardError("refused: the authorization is not valid JSON") from None
        if not isinstance(content, dict) or set(content) != AUTHORIZATION_KEYS:
            raise GuardError("refused: the authorization needs attempt_id, reason, date, owner")
        if not all(isinstance(v, str) and v.strip() for v in content.values()):
            raise GuardError("refused: every authorization field must be filled in")
        if content["attempt_id"] != attempt_id:
            raise GuardError("refused: the authorization names a different attempt")
        return _sha(data)

    def _replace_state(self, state: dict[str, Any]) -> None:
        temporary = self.state_path.with_name(f".{STATE_FILE}.{uuid.uuid4().hex}.tmp")
        _fsync_write(temporary, _dump(state), exclusive=True)
        os.replace(temporary, self.state_path)

    def _log(self, state: Mapping[str, Any], attempt: Attempt) -> None:
        log_event(
            logger,
            EVAL_HELDOUT_STATE,
            status=state["status"],
            attempt_id=attempt.attempt_id,
            attempt=attempt.attempt,
            version=self.version,
        )
