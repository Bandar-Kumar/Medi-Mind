"""WS3 S10b: runtime network behaviour on the exercised paths (PHASE_8_PLAN §9).

Uses ``block_network`` (``conftest.py``): any non-loopback connection attempt fails and is
recorded. Each test asserts both the outcome and that no attempt was made.

What this shows: on these paths, in this process, MediMind made no non-loopback connection.
What it does not show: OS-level isolation, native sockets outside Python, or child processes.
Complete network isolation is not claimed (docs/SECURITY.md, S10).
"""

import socket
import uuid

import pytest

from app.core.errors import RetrievalError
from app.llm.openai_compatible import OpenAICompatibleProvider, is_loopback_url
from app.llm.provider import LlmError
from app.services import document_pipeline as pipe
from tests.security.netguard import NetworkBlockedError
from tests.test_document_pipeline import Doc, world  # noqa: F401 (fixture)


def test_the_guard_blocks_non_loopback_and_records_the_attempt(block_network) -> None:
    with pytest.raises(NetworkBlockedError):
        socket.create_connection(("203.0.113.10", 443), timeout=0.1)  # TEST-NET-3: never routed
    with socket.socket() as sock, pytest.raises(NetworkBlockedError):
        sock.connect(("198.51.100.7", 80))  # TEST-NET-2
    assert block_network.attempts == [("non_loopback", 443), ("non_loopback", 80)]


def test_the_guard_lets_loopback_through(block_network) -> None:
    with socket.socket() as server:
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        port = server.getsockname()[1]
        with socket.create_connection(("127.0.0.1", port), timeout=1):
            pass
    assert block_network.attempts == []


@pytest.mark.parametrize(
    "url",
    [
        "https://api.example.com/v1",
        "http://203.0.113.5:8000/v1",
        "http://127.0.0.1.example.com/v1",  # a lookalike host name is not loopback
        "http://[::ffff:203.0.113.5]/v1",
    ],
)
def test_the_llm_adapter_refuses_external_endpoints_before_connecting(block_network, url) -> None:
    assert not is_loopback_url(url)
    with pytest.raises(LlmError) as caught:
        OpenAICompatibleProvider(base_url=url, model_name="local-model")
    assert caught.value.kind == "external_not_allowed"
    assert block_network.attempts == []


@pytest.mark.parametrize("url", ["http://localhost:11434/v1", "http://127.0.0.1:8080/v1"])
def test_loopback_llm_endpoints_are_accepted_without_connecting(block_network, url) -> None:
    OpenAICompatibleProvider(base_url=url, model_name="local-model")  # no call is made
    assert block_network.attempts == []


def test_the_document_pipeline_makes_no_network_attempt(block_network, world) -> None:  # noqa: F811
    doc = Doc()
    world(doc)
    pipe.run_document_pipeline(None, None, None, doc.patient_id, doc.id)  # type: ignore[arg-type]
    assert block_network.attempts == []


@pytest.mark.models
def test_an_uncached_model_fails_closed_without_any_network_attempt(
    block_network, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Opt-in (``-m models``): imports transformers. With ``local_files_only`` a model that is not
    in the cache must raise ``model_not_available`` and never try the Hugging Face Hub."""
    from app.retrieval import models

    monkeypatch.setenv("HF_HUB_OFFLINE", "1")
    model_id = f"medimind-test/not-cached-{uuid.uuid4().hex}"
    loaded = models._Loaded(model_id, "0" * 40, False, "embedding")
    with pytest.raises(RetrievalError) as caught:
        loaded.get()
    assert caught.value.kind == "model_not_available"
    assert block_network.attempts == []
