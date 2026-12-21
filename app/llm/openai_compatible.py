"""OpenAI-compatible Chat Completions adapter, standard library only (ADR-024, ADR-040).

Works with a local server that implements ``POST <base_url>/chat/completions`` (for example
Ollama or llama.cpp). No SDK and no new dependency: ``urllib``.

Local only (Phase 9 C1, PHASE_9_PLAN §5.3). External providers are unavailable, and there is no
parameter that permits one:
- **Address:** only a literal loopback IP address (``127.0.0.0/8`` or ``::1``) is accepted.
  ``localhost`` is refused, because a hosts-file entry can change what it means. The check runs
  when the provider is created **and** before every call.
- **Proxies:** the default transport ignores system and environment proxy settings.
- **Redirects:** never followed; a redirect is an error (``redirect_refused``).
- **Model:** a reply that names a different model than the configured one is refused
  (``model_mismatch``). Whether the chosen server can route a local name to a cloud model is a
  C2 question and is **not** settled by this check.

The API key is a ``SecretStr`` and is only ever placed in the ``Authorization`` header.

**Status:** unit-tested against a fake transport and a loopback test server only. It has never
been exercised against a real model (no local model is installed; ADR-040, C3).
"""

import ipaddress
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from pydantic import SecretStr

from app.llm.provider import LlmError, LlmRequest, LlmResponse

Transport = Callable[[urllib.request.Request, float], bytes]


def is_loopback_url(base_url: str) -> bool:
    """True only for a URL whose host is a literal loopback IP address (no name, no userinfo)."""
    try:
        parts = urllib.parse.urlsplit(base_url)
        host = parts.hostname
    except ValueError:
        return False
    if not host or parts.username is not None or parts.password is not None:
        return False
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False  # a host name, including "localhost"


class _RefuseRedirects(urllib.request.HTTPRedirectHandler):
    """Returning None makes urllib raise ``HTTPError`` with the 3xx code instead of following."""

    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


# ProxyHandler({}) replaces the default handler that reads system and environment proxies.
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), _RefuseRedirects())


def _urlopen(request: urllib.request.Request, timeout: float) -> bytes:
    with _OPENER.open(request, timeout=timeout) as response:  # noqa: S310 (checked URL)
        return response.read()


def _require_local(base_url: str) -> None:
    if not is_loopback_url(base_url):
        raise LlmError(
            "External LLM endpoints are unavailable: the base URL must be a loopback IP address",
            kind="external_not_allowed",
        )


@dataclass
class OpenAICompatibleProvider:
    base_url: str
    model_name: str
    api_key: SecretStr | None = field(default=None, repr=False)
    timeout_seconds: float = 60.0
    transport: Transport = field(default=_urlopen, repr=False)

    def __post_init__(self) -> None:
        scheme = urllib.parse.urlsplit(self.base_url).scheme
        if scheme not in ("http", "https"):
            raise LlmError("The LLM base URL must use http or https", kind="not_configured")
        if not self.model_name.strip():
            raise LlmError("No LLM model is configured", kind="not_configured")
        _require_local(self.base_url)

    @property
    def name(self) -> str:
        return "openai_compatible"

    @property
    def model(self) -> str:
        return self.model_name

    @property
    def is_local(self) -> bool:
        return is_loopback_url(self.base_url)

    def _payload(self, request: LlmRequest) -> dict[str, Any]:
        return {
            "model": self.model_name,
            "messages": [
                {"role": "system", "content": request.system},
                {"role": "user", "content": request.user},
            ],
            "temperature": request.temperature,
            "max_tokens": request.max_output_tokens,
            "response_format": {"type": "json_object"},
        }

    def complete(self, request: LlmRequest) -> LlmResponse:
        _require_local(self.base_url)  # again before every call: the field is mutable
        headers = {"Content-Type": "application/json"}
        if self.api_key is not None:
            headers["Authorization"] = f"Bearer {self.api_key.get_secret_value()}"
        http_request = urllib.request.Request(
            self.base_url.rstrip("/") + "/chat/completions",
            data=json.dumps(self._payload(request)).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        started = time.perf_counter()
        error: LlmError | None = None
        body = b""
        try:
            body = self.transport(http_request, self.timeout_seconds)
        except urllib.error.HTTPError as exc:
            if 300 <= exc.code < 400:
                kind = "redirect_refused"
            else:
                kind = "rate_limited" if exc.code == 429 else "http_error"
            error = LlmError(f"The LLM endpoint returned HTTP {exc.code}", kind=kind)
        except TimeoutError:
            error = LlmError("The LLM call timed out", kind="timeout")
        except (urllib.error.URLError, OSError) as exc:
            error = LlmError(
                f"The LLM endpoint is unreachable ({type(exc).__name__})", kind="unreachable"
            )
        if error is not None:
            raise error  # outside ``except``: no chained provider message (it may echo the prompt)
        latency = round((time.perf_counter() - started) * 1000)
        try:
            data = json.loads(body)
            text = data["choices"][0]["message"]["content"]
            usage = data.get("usage") or {}
        except (ValueError, KeyError, IndexError, TypeError, AttributeError):
            text = None
        if not isinstance(text, str):
            raise LlmError("The LLM response has no message content", kind="bad_response")
        reported = data.get("model")
        if reported is not None and reported != self.model_name:
            raise LlmError("The LLM response came from a different model", kind="model_mismatch")
        return LlmResponse(
            text=text,
            model=self.model_name,
            input_tokens=usage.get("prompt_tokens"),
            output_tokens=usage.get("completion_tokens"),
            latency_ms=latency,
        )
