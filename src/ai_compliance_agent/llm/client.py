"""LLM port and its OpenAI-compatible adapter (Groq by default).

Design rules:
1. Agents depend on the `LLMClient` protocol, never on a vendor SDK.
2. The model must return JSON that validates against a Pydantic schema. One repair
   attempt is allowed, with the validation error fed back. After that the call fails.
3. No silent fallback. If model mode is configured and the call fails, the run fails
   loudly. A compliance report that quietly switched engines is worse than no report.
"""

from __future__ import annotations

import json
import time
from dataclasses import asdict, dataclass
from typing import Any, Protocol, TypeVar

from pydantic import BaseModel, ValidationError

from ai_compliance_agent.config import Settings, get_settings

T = TypeVar("T", bound=BaseModel)


class LLMError(RuntimeError):
    """The provider could not be reached or refused the request."""


class LLMOutputError(LLMError):
    """The model answered, but not with JSON that fits the schema, even after repair."""


@dataclass
class LLMUsage:
    agent: str
    model: str
    prompt_tokens: int = 0
    completion_tokens: int = 0
    latency_ms: int = 0
    attempts: int = 1

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


class LLMClient(Protocol):
    model_label: str

    def complete_structured(
        self, *, agent: str, system: str, user: str, schema: type[T]
    ) -> tuple[T, LLMUsage]: ...


def _strip_fences(raw: str) -> str:
    text = raw.strip()
    if text.startswith("```"):
        text = text.split("\n", 1)[1] if "\n" in text else ""
        text = text.rsplit("```", 1)[0]
    return text.strip()


def parse_structured(raw: str, schema: type[T]) -> T:
    """JSON text -> validated model. Raises ValueError with a message the model can act on."""

    try:
        data = json.loads(_strip_fences(raw))
    except json.JSONDecodeError as exc:
        raise ValueError(f"Reply was not valid JSON: {exc}") from exc
    try:
        return schema.model_validate(data)
    except ValidationError as exc:
        problems = "; ".join(
            f"{'.'.join(str(p) for p in err['loc'])}: {err['msg']}" for err in exc.errors()[:8]
        )
        raise ValueError(f"JSON did not match the schema: {problems}") from exc


class OpenAICompatibleClient:
    """Works with any OpenAI-style chat completions endpoint. Groq is the default."""

    def __init__(self, settings: Settings | None = None, http_client: Any | None = None) -> None:
        from openai import OpenAI

        self._settings = settings or get_settings()
        if not self._settings.llm_api_key:
            raise LLMError(
                "COMPLIANCE_ANALYZER=llm requires an API key. Set GROQ_API_KEY (or LLM_API_KEY)."
            )
        self._model = self._settings.resolved_model
        self.model_label = f"{self._settings.llm_provider}:{self._model}"
        self._client = OpenAI(
            api_key=self._settings.llm_api_key,
            base_url=self._settings.resolved_base_url,
            timeout=self._settings.llm_timeout_seconds,
            max_retries=self._settings.llm_max_retries,  # SDK backs off on 429 and 5xx
            http_client=http_client,
        )

    def _response_format(self, schema: type[BaseModel]) -> dict[str, Any]:
        if self._settings.llm_structured_mode == "json_schema":
            return {
                "type": "json_schema",
                "json_schema": {"name": schema.__name__, "schema": schema.model_json_schema()},
            }
        return {"type": "json_object"}

    def complete_structured(
        self, *, agent: str, system: str, user: str, schema: type[T]
    ) -> tuple[T, LLMUsage]:
        schema_text = json.dumps(schema.model_json_schema(), separators=(",", ":"))
        messages: list[dict[str, str]] = [
            {
                "role": "system",
                "content": (
                    f"{system}\n\nReturn only one JSON object. No prose, no markdown fences. "
                    f"It must validate against this JSON Schema:\n{schema_text}"
                ),
            },
            {"role": "user", "content": user},
        ]
        usage = LLMUsage(agent=agent, model=self.model_label, attempts=0)
        started = time.perf_counter()
        last_error = ""
        for attempt in (1, 2):  # the second pass is the single repair attempt
            usage.attempts = attempt
            try:
                response = self._client.chat.completions.create(
                    model=self._model,
                    messages=messages,  # type: ignore[arg-type]
                    temperature=self._settings.llm_temperature,
                    response_format=self._response_format(schema),  # type: ignore[arg-type]
                )
            except Exception as exc:
                raise LLMError(f"{self.model_label} call failed for {agent}: {exc}") from exc

            if response.usage:
                usage.prompt_tokens += response.usage.prompt_tokens or 0
                usage.completion_tokens += response.usage.completion_tokens or 0
            raw = response.choices[0].message.content or ""
            try:
                parsed = parse_structured(raw, schema)
                usage.latency_ms = int((time.perf_counter() - started) * 1000)
                return parsed, usage
            except ValueError as exc:
                last_error = str(exc)
                messages.append({"role": "assistant", "content": raw})
                messages.append(
                    {
                        "role": "user",
                        "content": (
                            f"That reply was rejected: {last_error} "
                            "Send the corrected JSON object only."
                        ),
                    }
                )
        raise LLMOutputError(
            f"{self.model_label} did not return schema-valid JSON for {agent} "
            f"after one repair attempt: {last_error}"
        )


_override: LLMClient | None = None
_cached: LLMClient | None = None


def set_llm_override(client: LLMClient | None) -> None:
    """Tests inject a fake client here. Passing None restores normal selection."""

    global _override, _cached
    _override = client
    _cached = None


def llm_enabled() -> bool:
    return _override is not None or get_settings().compliance_analyzer == "llm"


def get_llm() -> LLMClient:
    """Return the configured model client or raise. Never returns a stand-in."""

    global _cached
    if _override is not None:
        return _override
    if get_settings().compliance_analyzer != "llm":
        raise LLMError("Model client requested while COMPLIANCE_ANALYZER=deterministic.")
    if _cached is None:
        _cached = OpenAICompatibleClient()
    return _cached
