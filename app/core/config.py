"""Application configuration loaded from environment variables and ``.env``.

Precedence (highest first): real environment variables, then ``.env``, then the defaults below.
Every variable uses the ``MEDIMIND_`` prefix, e.g. ``MEDIMIND_LOG_LEVEL=DEBUG``.

Security rule: secret settings (added in later phases, e.g. a database URL or an API key) must use
``pydantic.SecretStr`` and must never be added to ``SAFE_TO_DISPLAY``.
"""

from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

from pydantic import Field, SecretStr, ValidationError, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.core.errors import ConfigurationError

ENV_PREFIX = "MEDIMIND_"
ENV_FILE = Path(".env")

# Only these fields may ever be printed or logged. Secrets (db_password) are never added here.
SAFE_TO_DISPLAY: tuple[str, ...] = (
    "app_env",
    "log_level",
    "log_format",
    "data_dir",
    "db_host",
    "db_port",
    "db_name",
    "db_user",
    "max_upload_bytes",
    "max_pages",
    "parse_timeout_seconds",
    "embedding_model_revision",
    "reranker_model_revision",
    "retrieval_rrf_k",
    "retrieval_candidates",
    "retrieval_rerank_top",
    "retrieval_top_k",
    "retrieval_abstain_threshold",
    "demo_mode",
    "copilot_retrieval_mode",
    "llm_provider",
    "llm_base_url",
    "llm_model",
    "llm_allow_external",
    "llm_timeout_seconds",
)

# Ingestion limits (Phase 2). Starting values from the Task 2.1 Docling spike: about 10 s per page
# for native PDFs and 20 s per page for scanned PDFs on CPU, so 20 pages fit within 600 s.
DEFAULT_MAX_UPLOAD_BYTES = 20 * 1024 * 1024  # 20 MB (PROJECT_BRIEF)
DEFAULT_MAX_PAGES = 20
DEFAULT_PARSE_TIMEOUT_SECONDS = 600


class Settings(BaseSettings):
    """Typed, validated application settings."""

    model_config = SettingsConfigDict(
        env_prefix=ENV_PREFIX,
        env_file=ENV_FILE,
        env_file_encoding="utf-8",
        extra="ignore",  # ignore unrelated MEDIMIND_* or .env entries instead of failing
    )

    app_env: Literal["development", "test", "production"] = "development"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    log_format: Literal["text", "json"] = "text"
    # Required application data directory; data/synthetic inside it is optional demo data.
    data_dir: Path = Path("data")

    # PostgreSQL (Docker Compose, Task 1.5). docker-compose.yml reads the same MEDIMIND_DB_*
    # variables from .env. 127.0.0.1 rather than "localhost": the container port is bound to IPv4
    # loopback only, and "localhost" can resolve to IPv6 (::1) first on Windows.
    db_host: str = "127.0.0.1"
    db_port: int = Field(default=5432, ge=1, le=65535)
    db_name: str = "medimind"
    db_user: str = "medimind"
    # Secret: never displayed or logged. Optional here so the app still starts without it; the
    # health check warns, and Docker Compose refuses to start the database without it.
    db_password: SecretStr | None = None

    # Document ingestion (Phase 2). Checked before parsing; the timeout bounds one document.
    max_upload_bytes: int = Field(default=DEFAULT_MAX_UPLOAD_BYTES, ge=1, le=200 * 1024 * 1024)
    max_pages: int = Field(default=DEFAULT_MAX_PAGES, ge=1, le=500)
    parse_timeout_seconds: int = Field(default=DEFAULT_PARSE_TIMEOUT_SECONDS, ge=10, le=3600)

    # Evidence retrieval (Milestone R1, ADR-035). The model revisions have NO default: the owner
    # approves the exact pinned commit (40 hex characters; never a branch name such as "main")
    # before any model is downloaded. Without them, indexing and search refuse to run.
    embedding_model_revision: str | None = Field(default=None, pattern=r"^[0-9a-f]{40}$")
    reranker_model_revision: str | None = Field(default=None, pattern=r"^[0-9a-f]{40}$")
    retrieval_rrf_k: int = Field(default=60, ge=1, le=1000)
    retrieval_candidates: int = Field(default=50, ge=1, le=500)  # per retriever (dense, lexical)
    retrieval_rerank_top: int = Field(default=20, ge=1, le=200)
    retrieval_top_k: int = Field(default=5, ge=1, le=50)  # pages returned
    # Calibrated on the development split only (R1.8). None: not calibrated, never abstains on
    # score (the CLI says so).
    retrieval_abstain_threshold: float | None = None

    # Demo mode (ADR-014, added with the UI in Task 2.9b, ADR-036 D8): synthetic patients only,
    # new patients are created synthetic, and upload is disabled. Nothing is loaded or created
    # automatically, in either mode.
    demo_mode: bool = False

    # Copilot (Phase 5, ADR-040). The retrieval mode used for document passages. Default: the mode
    # frozen by the R1.8 evaluation (lexical; evals/reports/lab_v0/dev_selection.json). Empty = the
    # best mode whose models are configured.
    copilot_retrieval_mode: Literal["dense", "lexical", "hybrid", "hybrid_rerank"] | None = (
        "lexical"
    )
    # Answer generation. "none" (default): the deterministic extractive composer, no model.
    # "openai_compatible": a local OpenAI-compatible Chat Completions server (e.g. Ollama), used
    # only to reword the extractive answer (Phase 9 C1, PHASE_9_PLAN §5.4). External providers are
    # unavailable (§5.3): the base URL must be a literal loopback IP address, and
    # llm_allow_external=true is a configuration error. The field is kept so the error names it.
    llm_provider: Literal["none", "openai_compatible"] = "none"
    llm_base_url: str | None = None
    llm_model: str | None = None
    llm_api_key: SecretStr | None = None  # secret: never displayed or logged
    llm_allow_external: bool = False
    llm_timeout_seconds: int = Field(default=60, ge=1, le=600)

    @field_validator("llm_allow_external")
    @classmethod
    def _external_llm_unavailable(cls, value: bool) -> bool:
        if value:
            raise ValueError("external LLM providers are unavailable (PHASE_9_PLAN §5.3)")
        return value

    @field_validator(
        "embedding_model_revision",
        "reranker_model_revision",
        "retrieval_abstain_threshold",
        "copilot_retrieval_mode",
        "llm_base_url",
        "llm_model",
        "llm_api_key",
        mode="before",
    )
    @classmethod
    def _empty_means_unset(cls, value: object) -> object:
        """An empty value in .env (as in .env.example) means "not configured"."""
        return None if isinstance(value, str) and not value.strip() else value

    @property
    def uploads_dir(self) -> Path:
        """Read-only original files, stored by content hash: <data_dir>/uploads/<patient>/<sha>."""
        return self.data_dir / "uploads"

    @property
    def parsed_dir(self) -> Path:
        """Versioned parse outputs per document: IR JSON (with tables) and full Docling JSON."""
        return self.data_dir / "parsed"

    def safe_summary(self) -> dict[str, Any]:
        """Return only the allow-listed, non-secret settings, for display or logging."""
        return {name: getattr(self, name) for name in SAFE_TO_DISPLAY}


def _describe(exc: ValidationError) -> str:
    """Turn a pydantic error into one readable line per invalid environment variable."""
    lines = []
    for error in exc.errors():
        field = ".".join(str(part) for part in error["loc"])
        lines.append(f"  {ENV_PREFIX}{field.upper()}: {error['msg']}")
    return "Invalid configuration:\n" + "\n".join(lines)


@lru_cache
def get_settings() -> Settings:
    """Load settings once and return the same object on every later call.

    Raises:
        ConfigurationError: if any setting is invalid.
    """
    try:
        return Settings()
    except ValidationError as exc:
        # Pydantic's error includes the rejected input value, so we keep only a sanitized
        # message that names the setting, never its value.
        message = _describe(exc)
    # Raised outside the `except` block on purpose: the ConfigurationError then carries no
    # __cause__ or __context__, so no traceback can ever print the original pydantic error (and
    # the value inside it). `raise ... from None` would only hide that error, not remove it.
    raise ConfigurationError(message)
