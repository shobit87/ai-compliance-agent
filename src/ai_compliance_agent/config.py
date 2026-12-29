"""Central configuration. Every switch is explicit; nothing falls back silently."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import AliasChoices, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

PROVIDER_DEFAULTS: dict[str, dict[str, str]] = {
    "groq": {
        "base_url": "https://api.groq.com/openai/v1",
        "model": "openai/gpt-oss-120b",
    },
    "openai": {
        "base_url": "https://api.openai.com/v1",
        "model": "gpt-4o-mini",
    },
}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", populate_by_name=True)

    app_env: str = "development"
    app_version: str = "2.0.0"
    log_level: str = "INFO"

    # deterministic = offline rules, repeatable. llm = model backed agents.
    compliance_analyzer: Literal["deterministic", "llm"] = "deterministic"

    llm_provider: Literal["groq", "openai"] = "groq"
    llm_api_key: str = Field(
        default="",
        validation_alias=AliasChoices("LLM_API_KEY", "GROQ_API_KEY", "OPENAI_API_KEY"),
    )
    llm_model: str = ""
    llm_base_url: str = ""
    # json_object works on every Groq model; json_schema only on models that support it.
    llm_structured_mode: Literal["json_object", "json_schema"] = "json_object"
    llm_timeout_seconds: float = 60.0
    llm_max_retries: int = 2
    llm_temperature: float = 0.0

    # minilm = all-MiniLM-L6-v2 through Chroma (downloads once). hashing = offline, deterministic.
    embedding_provider: Literal["minilm", "hashing"] = "hashing"

    # mcp = tools run in separate MCP server processes. inprocess = same functions, no subprocess.
    tool_transport: Literal["mcp", "inprocess"] = "mcp"
    tool_allowlist: str = (
        "search_controls,get_control,search_references,create_remediation_ticket,list_tickets"
    )

    ocr_enabled: bool = True
    ocr_lang: str = "eng"
    tesseract_cmd: str = ""

    rag_top_k_controls: int = 8
    rag_top_k_chunks: int = 3
    rag_agreement_rank: int = 8
    chunk_max_chars: int = 900
    chunk_overlap_chars: int = 150

    max_plan_retries: int = 2
    max_implementation_retries: int = 2
    max_verification_retries: int = 2

    max_upload_mb: int = 10
    data_dir: Path = Path("data")

    @property
    def resolved_base_url(self) -> str:
        return self.llm_base_url or PROVIDER_DEFAULTS[self.llm_provider]["base_url"]

    @property
    def resolved_model(self) -> str:
        return self.llm_model or PROVIDER_DEFAULTS[self.llm_provider]["model"]

    @property
    def allowed_tools(self) -> frozenset[str]:
        return frozenset(t.strip() for t in self.tool_allowlist.split(",") if t.strip())

    @property
    def analysis_mode_label(self) -> str:
        if self.compliance_analyzer == "deterministic":
            return "deterministic"
        return f"{self.llm_provider}:{self.resolved_model}"


@lru_cache
def get_settings() -> Settings:
    return Settings()


def reset_settings_cache() -> None:
    """Used by tests and by the CLI after it changes environment variables."""

    get_settings.cache_clear()
