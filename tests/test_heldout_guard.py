"""The held-out guard (PHASE_8_PLAN §8.1 [R2-1], ADR-047). ``tmp_path`` only; no real dataset."""

import json
import threading
from pathlib import Path

import pytest

from evals.heldout_guard import (
    AUTHORIZATION_FILE,
    COMPLETED,
    FAILED,
    INTERRUPTED,
    RUNNING,
    STATE_FILE,
    GuardError,
    HeldoutGuard,
)

PRE = {"code_digest": "c" * 64, "dataset_sha256": "d" * 64, "review_sha256": "r" * 64}
SENTINEL = "Quixotic-Patient-Name-4471"


def _guard(tmp_path: Path) -> HeldoutGuard:
    return HeldoutGuard(tmp_path / "work", "test_v1")


def _authorize(guard: HeldoutGuard, attempt_id: str, **override: str) -> None:
    content = {"attempt_id": attempt_id, "reason": "power loss", "date": "2026-12-10",
               "owner": "owner"} | override  # fmt: skip
    guard.authorization_path.write_text(json.dumps(content), encoding="utf-8")


def test_two_concurrent_acquirers_exactly_one_wins(tmp_path: Path) -> None:
    guard = _guard(tmp_path)
    guard.work_dir.mkdir(parents=True)
    barrier = threading.Barrier(8)
    outcomes: list[str] = []

    def contend() -> None:
        barrier.wait()
        try:
            HeldoutGuard(guard.work_dir, "test_v1").acquire(preconditions=PRE)
            outcomes.append("won")
        except GuardError:
            outcomes.append("refused")

    threads = [threading.Thread(target=contend) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert outcomes.count("won") == 1
    assert outcomes.count("refused") == 7


def test_the_first_state_is_running_with_the_preconditions(tmp_path: Path) -> None:
    guard = _guard(tmp_path)
    attempt = guard.acquire(preconditions=PRE)
    state = guard.read_state()
    assert state is not None
    assert state["status"] == RUNNING and state["preconditions"] == PRE
    assert state["attempts"][0]["attempt_id"] == attempt.attempt_id
    assert not guard.dev_allowed()


def test_a_crash_mid_run_is_reported_and_never_relabelled_automatically(tmp_path: Path) -> None:
    guard = _guard(tmp_path)
    guard.acquire(preconditions=PRE)  # the process "dies" here: no fail(), no complete()
    later = HeldoutGuard(guard.work_dir, "test_v1")
    with pytest.raises(GuardError, match="running"):
        later.acquire(preconditions=PRE)
    assert "interrupted" in later.describe()
    assert later.read_state()["status"] == RUNNING  # unchanged: no automatic relabelling


def test_a_failure_records_type_and_code_but_never_the_message(tmp_path: Path) -> None:
    guard = _guard(tmp_path)
    attempt = guard.acquire(preconditions=PRE)
    with pytest.raises(RuntimeError):
        with guard.failing_on_error(attempt):
            raise RuntimeError(SENTINEL)
    raw = guard.state_path.read_text(encoding="utf-8")
    assert SENTINEL not in raw
    state = json.loads(raw)
    assert state["status"] == FAILED
    assert state["attempts"][0]["exc_type"] == "RuntimeError"


def test_partials_survive_a_crash(tmp_path: Path) -> None:
    guard = _guard(tmp_path)
    attempt = guard.acquire(preconditions=PRE)
    guard.record(attempt, {"id": "q1", "ok": True})
    guard.record(attempt, {"id": "q2", "ok": False})
    # crash: nothing else runs
    later = HeldoutGuard(guard.work_dir, "test_v1")
    assert later.partial_counts() == {attempt.attempt_id: 2}
    assert attempt.partial_path.is_file()


def test_recovery_without_authorization_is_refused(tmp_path: Path) -> None:
    guard = _guard(tmp_path)
    attempt = guard.acquire(preconditions=PRE)
    guard.fail(attempt, ValueError("x"))
    with pytest.raises(GuardError, match=AUTHORIZATION_FILE):
        guard.recover(attempt.attempt_id, preconditions=PRE)


def test_an_authorization_for_another_attempt_is_refused(tmp_path: Path) -> None:
    guard = _guard(tmp_path)
    attempt = guard.acquire(preconditions=PRE)
    guard.fail(attempt, ValueError("x"))
    _authorize(guard, "some-other-attempt")
    with pytest.raises(GuardError):
        guard.recover(attempt.attempt_id, preconditions=PRE)
    _authorize(guard, attempt.attempt_id)
    with pytest.raises(GuardError, match="latest attempt"):
        guard.recover("some-other-attempt", preconditions=PRE)


@pytest.mark.parametrize("missing", ["reason", "owner", "date"])
def test_an_incomplete_authorization_is_refused(tmp_path: Path, missing: str) -> None:
    guard = _guard(tmp_path)
    attempt = guard.acquire(preconditions=PRE)
    guard.fail(attempt, ValueError("x"))
    _authorize(guard, attempt.attempt_id, **{missing: " "})
    with pytest.raises(GuardError, match="filled in"):
        guard.recover(attempt.attempt_id, preconditions=PRE)


def test_an_authorized_recovery_starts_attempt_two_and_keeps_history(tmp_path: Path) -> None:
    guard = _guard(tmp_path)
    first = guard.acquire(preconditions=PRE)
    guard.record(first, {"id": "q1"})
    guard.fail(first, ValueError("x"))
    _authorize(guard, first.attempt_id)
    second = guard.recover(first.attempt_id, preconditions=PRE)
    assert second.attempt == 2
    history = guard.history()
    assert [h["status"] for h in history] == [FAILED, RUNNING]
    assert history[0]["partial_items"] == 1
    assert history[1]["authorization_sha256"] is not None
    assert guard.authorization_path.is_file()  # consumed by hash, never deleted


def test_an_authorized_recovery_relabels_a_running_attempt_as_interrupted(tmp_path: Path) -> None:
    guard = _guard(tmp_path)
    first = guard.acquire(preconditions=PRE)
    _authorize(guard, first.attempt_id)
    guard.recover(first.attempt_id, preconditions=PRE)
    assert guard.history()[0]["status"] == INTERRUPTED


def test_reusing_an_authorization_is_refused(tmp_path: Path) -> None:
    guard = _guard(tmp_path)
    first = guard.acquire(preconditions=PRE)
    guard.fail(first, ValueError("x"))
    _authorize(guard, first.attempt_id)
    second = guard.recover(first.attempt_id, preconditions=PRE)
    guard.fail(second, ValueError("y"))
    # the same bytes would name the wrong attempt; a byte-identical reuse is refused by hash
    state = guard.read_state()
    state["attempts"][-1]["attempt_id"] = first.attempt_id  # simulate an identical request
    guard.state_path.write_text(json.dumps(state), encoding="utf-8")
    with pytest.raises(GuardError, match="already used"):
        guard.recover(first.attempt_id, preconditions=PRE)


def test_recovery_from_completed_is_refused(tmp_path: Path) -> None:
    guard = _guard(tmp_path)
    attempt = guard.acquire(preconditions=PRE)
    guard.complete(attempt, {tmp_path / "reports" / "r.json": b"{}\n"})
    _authorize(guard, attempt.attempt_id)
    with pytest.raises(GuardError, match="completed"):
        guard.recover(attempt.attempt_id, preconditions=PRE)
    with pytest.raises(GuardError):
        guard.acquire(preconditions=PRE)


def test_an_existing_final_report_is_refused_and_state_stays_running(tmp_path: Path) -> None:
    guard = _guard(tmp_path)
    attempt = guard.acquire(preconditions=PRE)
    existing = tmp_path / "reports" / "r.json"
    existing.parent.mkdir(parents=True)
    existing.write_bytes(b"old\n")
    with pytest.raises(GuardError, match="already exists"):
        guard.complete(attempt, {existing: b"new\n"})
    assert existing.read_bytes() == b"old\n"
    assert guard.read_state()["status"] == RUNNING


def test_completed_is_written_only_after_the_reports_exist_with_matching_hashes(
    tmp_path: Path,
) -> None:
    guard = _guard(tmp_path)
    attempt = guard.acquire(preconditions=PRE)
    out = tmp_path / "reports"
    reports = {out / "r.json": b'{"a": 1}\n', out / "r.md": b"# r\n"}
    hashes = guard.complete(attempt, reports)
    state = guard.read_state()
    assert state["status"] == COMPLETED
    for path, data in reports.items():
        assert path.read_bytes() == data
        import hashlib

        assert state["reports"][path.name] == hashlib.sha256(data).hexdigest() == hashes[path.name]
    assert not list((tmp_path / "reports").glob(".*.tmp"))


def test_the_state_file_is_never_deleted_and_no_temp_file_is_left(tmp_path: Path) -> None:
    guard = _guard(tmp_path)
    attempt = guard.acquire(preconditions=PRE)
    guard.fail(attempt, ValueError("x"))
    assert (guard.work_dir / STATE_FILE).is_file()
    assert not list(guard.work_dir.glob(".*.tmp"))


def test_updates_from_a_stale_attempt_are_refused(tmp_path: Path) -> None:
    guard = _guard(tmp_path)
    first = guard.acquire(preconditions=PRE)
    guard.fail(first, ValueError("x"))
    _authorize(guard, first.attempt_id)
    guard.recover(first.attempt_id, preconditions=PRE)
    with pytest.raises(GuardError, match="current attempt"):
        guard.complete(first, {tmp_path / "x.json": b"{}"})
