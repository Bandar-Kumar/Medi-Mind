"""In-memory stand-ins for the Phase 7 records store and evidence gateway (unit tests only).

``FakeStore`` mirrors the semantics of ``app.records.workflows``: per-patient record versions,
compare-and-set status changes, one decision per round, version-locked prepare/approve/export that
refuse with ``version_changed`` when the version moved, and authorisation rows without content.
``World`` holds each patient's evidence; ``World.write`` changes it AND increments the version, as
the 0006 triggers do in one transaction. ``FakeGateway`` reads the world and can run a hook
between its queries (T30), and fails if it is ever called while the store holds a version lock
(T29/D24).
"""

import dataclasses
import datetime as dt
import uuid
from collections.abc import Callable
from typing import Any

from app.records.workflows import (
    OK,
    RUN_CHANGED,
    VERSION_CHANGED,
    AuthorizedExport,
    DraftRecord,
    ExportRecord,
    ReviewRecord,
    RunRecord,
    StepRecord,
    WorkflowRecordError,
)

FINAL = ("approved", "rejected", "failed", "cancelled", "stale")


class World:
    def __init__(self) -> None:
        self.snapshots: dict[uuid.UUID, Any] = {}
        self.versions: dict[uuid.UUID, int] = {}

    def write(self, patient_id: uuid.UUID, snapshot: Any) -> None:
        """An evidence-changing transaction: new evidence and exactly one increment."""
        self.snapshots[patient_id] = snapshot
        self.versions[patient_id] = self.versions.get(patient_id, 0) + 1


class FakeGateway:
    def __init__(self, world: World, store: "FakeStore") -> None:
        self.world, self.store = world, store
        self.calls = 0
        self.between_queries: Callable[[uuid.UUID], None] | None = None

    def snapshot(self, patient_id: uuid.UUID) -> Any:
        assert not self.store.locked, "evidence read while a version lock is held (D24)"
        self.calls += 1
        first = self.world.snapshots[patient_id]
        if self.between_queries is not None:
            self.between_queries(patient_id)  # a writer commits between two evidence queries
        second = self.world.snapshots[patient_id]
        # A snapshot read across a commit mixes both states: facts from before, the rest after.
        return dataclasses.replace(second, facts=first.facts) if first is not second else second


class FakeStore:
    def __init__(self, world: World) -> None:
        self.world = world
        self.runs: dict[uuid.UUID, dict[str, Any]] = {}
        self.drafts: dict[tuple[uuid.UUID, int], DraftRecord] = {}
        self.reviews: list[ReviewRecord] = []
        self.exports: list[ExportRecord] = []
        self.steps: list[tuple[uuid.UUID, StepRecord]] = []
        self.locked = False
        self.before_lock: Callable[[uuid.UUID], None] | None = None  # T30d / T1 hook

    # versions
    def ensure_record_version(self, patient_id: uuid.UUID) -> None:
        self.world.versions.setdefault(patient_id, 0)

    def read_record_version(self, patient_id: uuid.UUID) -> int:
        return self.world.versions[patient_id]

    def _lock(self, patient_id: uuid.UUID, expected: int) -> bool:
        if self.before_lock is not None:
            hook, self.before_lock = self.before_lock, None
            hook(patient_id)
        return self.world.versions[patient_id] == expected

    # runs
    def _record(self, row: dict[str, Any]) -> RunRecord:
        return RunRecord(**{k: row[k] for k in RunRecord.__dataclass_fields__})

    def create_run(self, patient_id, request, versions):  # noqa: ANN001, ANN201
        if any(
            r["patient_id"] == patient_id and r["status"] in ("running", "awaiting_review")
            for r in self.runs.values()
        ):
            raise WorkflowRecordError("active", kind="run_active")
        now = dt.datetime.now(dt.UTC)
        run_id = uuid.uuid4()
        self.runs[run_id] = {
            "id": run_id, "patient_id": patient_id, "status": "running", "closed_reason": None,
            "review_round": 0, "request": dict(request), "versions": dict(versions),
            "record_version": None, "evidence_fingerprint": None, "draft_hash": None,
            "section_hashes": None, "changed_sections": (), "created_at": now, "updated_at": now,
            "finished_at": None,
        }  # fmt: skip
        return self._record(self.runs[run_id])

    def _row(self, patient_id: uuid.UUID, run_id: uuid.UUID) -> dict[str, Any]:
        row = self.runs.get(run_id)
        if row is None or row["patient_id"] != patient_id:
            raise WorkflowRecordError("not found", kind="run_not_found")
        return row

    def get_run(self, patient_id, run_id):  # noqa: ANN001, ANN201
        return self._record(self._row(patient_id, run_id))

    def list_runs(self, patient_id):  # noqa: ANN001, ANN201
        rows = [r for r in self.runs.values() if r["patient_id"] == patient_id]
        return tuple(self._record(r) for r in sorted(rows, key=lambda r: r["created_at"]))

    def add_step(self, patient_id, run_id, **kw):  # noqa: ANN001, ANN201
        row = self._row(patient_id, run_id)
        if row["status"] != "running" or row["review_round"] != kw["review_round"]:
            return False
        key = (kw["review_round"], kw["seq"])
        assert key not in {(s.review_round, s.seq) for r, s in self.steps if r == run_id}
        self.steps.append(
            (
                run_id,
                StepRecord(
                    kw["review_round"],
                    kw["seq"],
                    kw["step"],
                    kw["attempt"],
                    kw["status"],
                    kw["duration_ms"],
                    dict(kw["counts"]),
                    tuple(kw.get("issue_codes", ())),
                ),
            )  # fmt: skip
        )
        return True

    def list_steps(self, patient_id, run_id):  # noqa: ANN001, ANN201
        self._row(patient_id, run_id)
        return tuple(s for r, s in self.steps if r == run_id)

    def _cas(self, patient_id, run_id, expected, review_round, values, draft_hash=None) -> bool:  # noqa: ANN001
        row = self._row(patient_id, run_id)
        if row["status"] != expected or (
            review_round is not None and row["review_round"] != review_round
        ):
            return False
        if draft_hash is not None and row["draft_hash"] != draft_hash:
            return False
        row.update(values)
        if values.get("status") in FINAL:
            row["finished_at"] = dt.datetime.now(dt.UTC)
        return True

    def fail_run(self, patient_id, run_id, *, reason, error_kind=None, error_class=None):  # noqa: ANN001, ANN201
        return self._cas(patient_id, run_id, "running", None,
                         {"status": "failed", "closed_reason": reason})  # fmt: skip

    def fail_stale_running(self, patient_id, *, older_than_seconds):  # noqa: ANN001, ANN201
        cutoff = dt.datetime.now(dt.UTC) - dt.timedelta(seconds=older_than_seconds)
        count = 0
        for row in self.runs.values():
            if (
                row["patient_id"] == patient_id
                and row["status"] == "running"
                and row["updated_at"] < cutoff
            ):
                row.update(status="failed", closed_reason="interrupted",
                           finished_at=dt.datetime.now(dt.UTC))  # fmt: skip
                count += 1
        return count

    def finalize_prepare(self, patient_id, run_id, **kw):  # noqa: ANN001, ANN201
        self.locked = True
        try:
            if not self._lock(patient_id, kw["expected_version"]):
                return VERSION_CHANGED
            if not self._cas(patient_id, run_id, "running", kw["review_round"], {
                "status": "awaiting_review", "record_version": kw["expected_version"],
                "evidence_fingerprint": kw["evidence_fingerprint"], "draft_hash": kw["draft_hash"],
                "section_hashes": dict(kw["section_hashes"]),
            }):  # fmt: skip
                return RUN_CHANGED
            self.drafts[(run_id, kw["review_round"])] = DraftRecord(
                run_id, kw["review_round"], dict(kw["manifest"]), kw["expected_version"],
                kw["draft_hash"], kw["evidence_fingerprint"],
            )  # fmt: skip
            return OK
        finally:
            self.locked = False

    def get_draft(self, patient_id, run_id, review_round):  # noqa: ANN001, ANN201
        self._row(patient_id, run_id)
        return self.drafts.get((run_id, review_round))

    def _add_review(self, patient_id, run_id, review_round, decision, **kw) -> None:  # noqa: ANN001
        assert not any(r.run_id == run_id and r.review_round == review_round for r in self.reviews)
        self.reviews.append(ReviewRecord(
            uuid.uuid4(), run_id, review_round, decision, kw.get("exclusion_revision"),
            kw.get("record_version"), kw.get("draft_hash"), kw.get("evidence_fingerprint"),
            dt.datetime.now(dt.UTC),
        ))  # fmt: skip

    def approve_run(self, patient_id, run_id, *, review_round, draft_hash, evidence_fingerprint,  # noqa: ANN001, ANN201
                    expected_version):  # fmt: skip
        self.locked = True
        try:
            if not self._lock(patient_id, expected_version):
                return VERSION_CHANGED
            row = self._row(patient_id, run_id)
            if row["evidence_fingerprint"] != evidence_fingerprint:
                return RUN_CHANGED
            if not self._cas(patient_id, run_id, "awaiting_review", review_round,
                             {"status": "approved"}, draft_hash):  # fmt: skip
                return RUN_CHANGED
            self._add_review(patient_id, run_id, review_round, "approve",
                             record_version=expected_version, draft_hash=draft_hash,
                             evidence_fingerprint=evidence_fingerprint)  # fmt: skip
            return OK
        finally:
            self.locked = False

    def decide_run(self, patient_id, run_id, *, decision, review_round, expected_status,  # noqa: ANN001, ANN201
                   draft_hash=None, exclusion_revision=None):  # fmt: skip
        values = {
            "reject": {"status": "rejected", "closed_reason": "rejected"},
            "cancel": {"status": "cancelled", "closed_reason": "cancelled"},
            "revise_exclusions": {"status": "running", "review_round": review_round + 1,
                                  "draft_hash": None, "evidence_fingerprint": None},
        }[decision]  # fmt: skip
        if not self._cas(patient_id, run_id, expected_status, review_round, values, draft_hash):
            return RUN_CHANGED
        self._add_review(patient_id, run_id, review_round, decision, draft_hash=draft_hash,
                         exclusion_revision=exclusion_revision)  # fmt: skip
        return OK

    def mark_stale(self, patient_id, run_id, *, review_round, reason, changed_sections=()):  # noqa: ANN001, ANN201
        return self._cas(patient_id, run_id, "awaiting_review", review_round,
                         {"status": "stale", "closed_reason": reason,
                          "changed_sections": tuple(changed_sections)})  # fmt: skip

    def list_reviews(self, patient_id, run_id):  # noqa: ANN001, ANN201
        self._row(patient_id, run_id)
        return tuple(r for r in self.reviews if r.run_id == run_id)

    def authorize_export(self, patient_id, run_id, *, export_id, expected_version,  # noqa: ANN001, ANN201
                         evidence_fingerprint, draft_hash, body_hash, format_version, render,
                         content_hash):  # fmt: skip
        self.locked = True
        try:
            if not self._lock(patient_id, expected_version):
                return VERSION_CHANGED
            approvals = [
                r for r in self.list_reviews(patient_id, run_id) if r.decision == "approve"
            ]
            if not approvals or approvals[-1].evidence_fingerprint != evidence_fingerprint \
                    or approvals[-1].draft_hash != draft_hash:  # fmt: skip
                return RUN_CHANGED
            assert export_id not in {e.id for e in self.exports}, "export id reused"
            at = dt.datetime.now(dt.UTC)
            data = render(export_id, at)
            record = ExportRecord(export_id, run_id, patient_id, approvals[-1].id,
                                  expected_version, evidence_fingerprint, draft_hash, body_hash,
                                  content_hash(data), format_version, at)  # fmt: skip
            self.exports.append(record)
            return AuthorizedExport(record, data)
        finally:
            self.locked = False

    def get_export(self, patient_id, export_id):  # noqa: ANN001, ANN201
        return next((e for e in self.exports if e.id == export_id and e.patient_id == patient_id),
                    None)  # fmt: skip

    def list_exports(self, patient_id, run_id):  # noqa: ANN001, ANN201
        return tuple(e for e in self.exports if e.patient_id == patient_id and e.run_id == run_id)

    def delete_workflow_history(self, patient_id):  # noqa: ANN001, ANN201
        if any(r["patient_id"] == patient_id and r["status"] in ("running", "awaiting_review")
               for r in self.runs.values()):  # fmt: skip
            raise WorkflowRecordError("active", kind="run_active")
        ids = [k for k, r in self.runs.items() if r["patient_id"] == patient_id]
        for k in ids:
            del self.runs[k]
        self.exports = [e for e in self.exports if e.run_id not in ids]
        self.reviews = [r for r in self.reviews if r.run_id not in ids]
        return len(ids)
