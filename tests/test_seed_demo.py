"""Phase 9 Task B2: the demo seeder refuses every unsafe target and never duplicates (no DB)."""

import datetime as dt
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest

from evals import seed_demo
from evals.synthetic import demo

REVISION = "0" * 40


def _settings(**changes) -> SimpleNamespace:
    values = {
        "db_name": "medimind_demo",
        "db_host": "127.0.0.1",
        "demo_mode": True,
        "llm_provider": "none",
        "data_dir": Path("data/demo/app"),
        "embedding_model_revision": REVISION,
    }
    return SimpleNamespace(**(values | changes))


def _probe(direct: str = "medimind_demo", service: str = "medimind_demo"):
    calls: list[int] = []

    def probe(settings) -> tuple[str, str]:
        calls.append(1)
        return direct, service

    probe.calls = calls  # type: ignore[attr-defined]
    return probe


def test_accepts_the_demo_settings() -> None:
    assert seed_demo.settings_refusal(_settings(), for_seed=True) is None
    assert seed_demo.settings_refusal(_settings(db_host="::1")) is None
    seed_demo.guard(_settings(), _probe())


@pytest.mark.parametrize(
    ("change", "named"),
    [
        ({"db_name": "medimind"}, "protected"),
        ({"db_name": "medimind_test"}, "protected"),
        ({"db_name": "medimind_demo2"}, "MEDIMIND_DB_NAME"),
        ({"db_name": "MEDIMIND_DEMO"}, "MEDIMIND_DB_NAME"),
        ({"db_host": "192.168.1.20"}, "MEDIMIND_DB_HOST"),
        ({"db_host": "localhost"}, "MEDIMIND_DB_HOST"),
        ({"db_host": "db.example.com"}, "MEDIMIND_DB_HOST"),
        ({"demo_mode": False}, "MEDIMIND_DEMO_MODE"),
        ({"llm_provider": "openai_compatible"}, "MEDIMIND_LLM_PROVIDER"),
        ({"data_dir": Path("data")}, "MEDIMIND_DATA_DIR"),
        ({"data_dir": Path("data/demo/../uploads")}, "MEDIMIND_DATA_DIR"),
    ],
)
def test_refuses_unsafe_settings_before_connecting(change, named) -> None:
    probe = _probe()
    with pytest.raises(seed_demo.SeedError, match=named):
        seed_demo.guard(_settings(**change), probe)
    assert probe.calls == []  # never connected


def test_refusal_names_the_setting_never_its_value() -> None:
    with pytest.raises(seed_demo.SeedError) as info:
        seed_demo.guard(_settings(db_host="10.1.2.3"), _probe())
    assert "10.1.2.3" not in str(info.value)


def test_seed_needs_the_embedding_revision() -> None:
    settings = _settings(embedding_model_revision=None)
    assert seed_demo.settings_refusal(settings) is None
    assert "EMBEDDING" in seed_demo.settings_refusal(settings, for_seed=True)


@pytest.mark.parametrize(
    "probe", [_probe(direct="medimind"), _probe(service="medimind"), _probe("x", "x")]
)
def test_refuses_when_the_live_connection_is_another_database(probe) -> None:
    with pytest.raises(seed_demo.SeedError, match="live connection"):
        seed_demo.guard(_settings(), probe)


def test_migrate_writes_nothing_when_refused(monkeypatch) -> None:
    import app.records.migrations as migrations
    import app.services.reference_data as reference

    writes: list[str] = []
    monkeypatch.setattr(migrations, "run_upgrade", lambda s: writes.append("upgrade"))
    monkeypatch.setattr(reference, "seed_reference", lambda: writes.append("reference"))
    for probe in (_probe(direct="medimind"), _probe(service="medimind_test")):
        with pytest.raises(seed_demo.SeedError):
            seed_demo.migrate(_settings(), probe)
    with pytest.raises(seed_demo.SeedError):
        seed_demo.migrate(_settings(db_name="medimind"), _probe())
    assert writes == []


def test_migrate_upgrades_after_the_live_check(monkeypatch) -> None:
    import app.records.migrations as migrations
    import app.services.reference_data as reference

    probe = _probe()
    monkeypatch.setattr(migrations, "run_upgrade", lambda s: "0006")
    monkeypatch.setattr(reference, "seed_reference", lambda: ("seeded", "ref-1"))
    assert seed_demo.migrate(_settings(), probe)["revision"] == "0006"
    assert probe.calls == [1]


def test_seed_writes_nothing_when_refused(monkeypatch) -> None:
    import app.records.repositories as repositories

    created: list[str] = []
    monkeypatch.setattr(repositories, "create_patient", lambda *a, **k: created.append("p"))
    with pytest.raises(seed_demo.SeedError):
        seed_demo.seed(_settings(db_name="medimind_test"), _probe())
    with pytest.raises(seed_demo.SeedError):
        seed_demo.seed(_settings(), _probe(service="medimind"))
    assert created == []


# --- reruns never duplicate ---------------------------------------------------------------------


def _summary(patient: demo.PatientTruth, *, synthetic: bool = True) -> SimpleNamespace:
    return SimpleNamespace(
        id=uuid.uuid4(),
        display_name=patient.display_name,
        date_of_birth=dt.date.fromisoformat(patient.date_of_birth),
        is_synthetic=synthetic,
    )


def _repositories(monkeypatch, existing: list[SimpleNamespace]) -> list[str]:
    import app.records.repositories as repositories

    created: list[str] = []

    def create(name, *, is_synthetic, date_of_birth):
        assert is_synthetic is True
        created.append(name)
        return SimpleNamespace(id=uuid.uuid4())

    monkeypatch.setattr(repositories, "list_patients", lambda: tuple(existing))
    monkeypatch.setattr(repositories, "create_patient", create)
    return created


def test_patients_are_created_once_then_reused(monkeypatch) -> None:
    created = _repositories(monkeypatch, [])
    keys: list[str] = []
    assert set(seed_demo._patient_ids(keys)) == {"DA", "DB"}
    assert keys == ["DA", "DB"] and len(created) == 2

    a, b = _summary(demo.PATIENT_A), _summary(demo.PATIENT_B)
    created = _repositories(monkeypatch, [a, b])
    keys = []
    assert seed_demo._patient_ids(keys) == {"DA": a.id, "DB": b.id}
    assert keys == [] and created == []


def test_a_non_synthetic_namesake_is_never_reused(monkeypatch) -> None:
    real = _summary(demo.PATIENT_A, synthetic=False)
    created = _repositories(monkeypatch, [real])
    ids = seed_demo._patient_ids([])
    assert ids["DA"] != real.id and len(created) == 2


def test_a_duplicated_demo_patient_is_refused(monkeypatch) -> None:
    _repositories(monkeypatch, [_summary(demo.PATIENT_A), _summary(demo.PATIENT_A)])
    with pytest.raises(seed_demo.SeedError, match="more than once"):
        seed_demo._patient_ids([])


# --- command line -------------------------------------------------------------------------------


def test_main_refuses_the_application_database(monkeypatch, capsys) -> None:
    import app.core.config as config

    monkeypatch.setattr(config, "get_settings", lambda: _settings(db_name="medimind"))
    assert seed_demo.main(["setup"]) == 1
    captured = capsys.readouterr()
    assert "protected" in captured.err and captured.out == ""


def test_main_hides_driver_error_details(monkeypatch, capsys) -> None:
    import app.core.config as config

    def broken(settings):
        raise RuntimeError("connection to postgresql://user:secret@127.0.0.1 failed")

    monkeypatch.setattr(config, "get_settings", _settings)
    monkeypatch.setattr(seed_demo, "live_database", broken)
    assert seed_demo.main(["check"]) == 1
    err = capsys.readouterr().err
    assert "secret" not in err and "RuntimeError" in err
