"""External LLM providers are unavailable (Phase 9 C1; PHASE_9_PLAN §5.3). One group per layer,
each with a bypass attempt. Real loopback HTTP servers are used for the proxy and redirect cases;
``block_network`` fails the test on any non-loopback connection attempt.

Claim limit: these tests show that the application refused the non-local routes they exercise.
They are not proof of complete network isolation (SECURITY.md).
"""

import http.server
import importlib
import json
import threading
import urllib.request
from collections.abc import Iterator
from contextlib import contextmanager

import pytest
from pydantic import ValidationError

from app.answering.reword import RewordingGenerator
from app.core import config
from app.core.config import Settings
from app.core.errors import ConfigurationError
from app.llm import openai_compatible as oc
from app.llm.openai_compatible import OpenAICompatibleProvider, is_loopback_url
from app.llm.provider import LlmError, LlmRequest
from app.services import ui_runtime

REQUEST = LlmRequest(system="s", user="u", json_schema={})
REPLY = {"model": "local-model", "choices": [{"message": {"content": "{}"}}]}


@contextmanager
def server(status: int = 200, body: dict | None = None, location: str = "") -> Iterator[dict]:
    """A loopback HTTP server on an ephemeral port; ``state["hits"]`` counts its requests."""
    state = {"hits": 0}

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802 (http.server API)
            state["hits"] += 1
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            data = json.dumps(body if body is not None else REPLY).encode()
            self.send_response(status)
            if location:
                self.send_header("Location", location)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args: object) -> None:
            pass

    httpd = http.server.HTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    state["url"] = f"http://127.0.0.1:{httpd.server_address[1]}/v1"
    try:
        yield state
    finally:
        httpd.shutdown()
        httpd.server_close()


# --- settings ------------------------------------------------------------------------------------


def test_allow_external_true_is_a_configuration_error_naming_only_the_setting(monkeypatch):
    with pytest.raises(ValidationError):
        Settings(_env_file=None, llm_allow_external=True)
    monkeypatch.setenv("MEDIMIND_LLM_ALLOW_EXTERNAL", "true")
    config.get_settings.cache_clear()
    try:
        with pytest.raises(ConfigurationError) as caught:
            config.get_settings()
    finally:
        config.get_settings.cache_clear()
    assert "MEDIMIND_LLM_ALLOW_EXTERNAL" in str(caught.value)
    assert "true" not in str(caught.value).lower().split(":", 1)[0]


# --- provider and address ------------------------------------------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        "https://api.example.com/v1",
        "http://localhost:11434/v1",  # a name: a hosts-file entry can change it
        "http://127.0.0.1.example.com/v1",
        "http://user@127.0.0.1:11434/v1",
        "http://127.0.0.1@api.example.com/v1",
        "http://[::ffff:203.0.113.5]/v1",
        "http://0.0.0.0:11434/v1",
        "http://2130706433/v1",  # 127.0.0.1 as an integer: not a literal address
        "http://10.0.0.5:8080/v1",
    ],
)
def test_only_literal_loopback_addresses_are_accepted(block_network, url) -> None:
    assert not is_loopback_url(url)
    with pytest.raises(LlmError) as caught:
        OpenAICompatibleProvider(base_url=url, model_name="local-model")
    assert caught.value.kind == "external_not_allowed"
    assert block_network.attempts == []


@pytest.mark.parametrize(
    "url", ["http://127.0.0.1:11434/v1", "http://127.8.9.10/v1", "http://[::1]:1/v1"]
)
def test_literal_loopback_addresses_are_accepted(url) -> None:
    assert OpenAICompatibleProvider(base_url=url, model_name="local-model").is_local


def test_there_is_no_parameter_that_permits_an_external_endpoint() -> None:
    with pytest.raises(TypeError):
        OpenAICompatibleProvider(  # type: ignore[call-arg]
            base_url="https://api.example.com/v1", model_name="m", allow_external=True
        )


def test_the_address_is_checked_again_before_every_call(block_network) -> None:
    calls = []
    provider = OpenAICompatibleProvider(
        base_url="http://127.0.0.1:11434/v1",
        model_name="local-model",
        transport=lambda request, timeout: calls.append(request) or b"",
    )
    provider.base_url = "https://api.example.com/v1"  # changed after construction
    with pytest.raises(LlmError) as caught:
        provider.complete(REQUEST)
    assert caught.value.kind == "external_not_allowed"
    assert calls == [] and block_network.attempts == []


# --- proxies and redirects (real loopback servers) -----------------------------------------------


def test_environment_proxies_are_ignored(block_network, monkeypatch) -> None:
    for name in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "http_proxy", "https_proxy"):
        monkeypatch.setenv(name, "http://203.0.113.9:8080")
    monkeypatch.delenv("NO_PROXY", raising=False)
    monkeypatch.delenv("no_proxy", raising=False)
    # Python's default opener would now route every request through the proxy:
    assert urllib.request.getproxies().get("http") == "http://203.0.113.9:8080"
    module = importlib.reload(oc)  # rebuild the adapter's opener while the variables are set
    try:
        proxies = [h for h in module._OPENER.handlers if isinstance(h, urllib.request.ProxyHandler)]
        assert not any(h.proxies for h in proxies)  # no handler that reads proxies
        with server() as local:
            response = module.OpenAICompatibleProvider(
                base_url=local["url"], model_name="local-model"
            ).complete(REQUEST)
    finally:
        importlib.reload(oc)
    assert local["hits"] == 1 and response.text == "{}"
    assert block_network.attempts == []  # nothing tried to reach the proxy address


@pytest.mark.parametrize("status", [301, 302, 307, 308])
def test_redirects_are_never_followed(block_network, status) -> None:
    with server() as target:
        with server(status=status, location=target["url"] + "/chat/completions") as start:
            provider = OpenAICompatibleProvider(base_url=start["url"], model_name="local-model")
            with pytest.raises(LlmError) as caught:
                provider.complete(REQUEST)
        assert caught.value.kind == "redirect_refused"
        assert start["hits"] == 1 and target["hits"] == 0
    assert block_network.attempts == []


# --- model ---------------------------------------------------------------------------------------


def test_a_reply_from_a_different_model_is_refused(block_network) -> None:
    with server(body={**REPLY, "model": "cloud-model"}) as local:
        provider = OpenAICompatibleProvider(base_url=local["url"], model_name="local-model")
        with pytest.raises(LlmError) as caught:
            provider.complete(REQUEST)
    assert caught.value.kind == "model_mismatch"


# --- application wiring --------------------------------------------------------------------------


def _settings(**changes) -> Settings:
    return Settings(_env_file=None, llm_provider="openai_compatible", llm_model="m", **changes)


def test_the_application_builds_only_the_wording_generator_on_a_loopback_address() -> None:
    generator = ui_runtime.make_generator(_settings(llm_base_url="http://127.0.0.1:11434/v1"))
    assert isinstance(generator, RewordingGenerator) and generator.provider.is_local
    for url in ("https://api.example.com/v1", "http://localhost:11434/v1"):
        with pytest.raises(LlmError) as caught:
            ui_runtime.make_generator(_settings(llm_base_url=url))
        assert caught.value.kind == "external_not_allowed"
