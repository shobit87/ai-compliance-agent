import json

import httpx
import pytest
from pydantic import BaseModel

from ai_compliance_agent.config import Settings
from ai_compliance_agent.llm.client import (
    LLMError,
    LLMOutputError,
    OpenAICompatibleClient,
    get_llm,
    parse_structured,
)


class Answer(BaseModel):
    verdict: str
    score: int


def _client(replies: list[str], seen: list[dict], **overrides) -> OpenAICompatibleClient:
    queue = list(replies)

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append({"url": str(request.url), "body": json.loads(request.content)})
        content = queue.pop(0)
        return httpx.Response(
            200,
            json={
                "id": "x", "object": "chat.completion", "created": 0, "model": "m",
                "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": content}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
            },
        )

    settings = Settings(compliance_analyzer="llm", llm_provider="groq", llm_api_key="test-key", **overrides)
    return OpenAICompatibleClient(settings, http_client=httpx.Client(transport=httpx.MockTransport(handler)))


def test_parse_structured_accepts_fenced_json_and_explains_failures():
    assert parse_structured('```json\n{"verdict": "ok", "score": 1}\n```', Answer).score == 1
    with pytest.raises(ValueError, match="not valid JSON"):
        parse_structured("sure, here you go", Answer)
    with pytest.raises(ValueError, match="score"):
        parse_structured('{"verdict": "ok"}', Answer)


def test_groq_request_shape_and_usage():
    seen: list[dict] = []
    client = _client(['{"verdict": "ok", "score": 3}'], seen)
    answer, usage = client.complete_structured(agent="T", system="sys", user="usr", schema=Answer)
    assert answer.score == 3 and usage.attempts == 1 and usage.prompt_tokens == 10
    assert seen[0]["url"] == "https://api.groq.com/openai/v1/chat/completions"
    assert seen[0]["body"]["response_format"] == {"type": "json_object"}
    assert seen[0]["body"]["temperature"] == 0.0
    assert "JSON Schema" in seen[0]["body"]["messages"][0]["content"]
    assert client.model_label.startswith("groq:")


def test_json_schema_mode_sends_the_schema():
    seen: list[dict] = []
    client = _client(['{"verdict": "ok", "score": 3}'], seen, llm_structured_mode="json_schema")
    client.complete_structured(agent="T", system="s", user="u", schema=Answer)
    assert seen[0]["body"]["response_format"]["type"] == "json_schema"
    assert seen[0]["body"]["response_format"]["json_schema"]["name"] == "Answer"


def test_one_repair_attempt_feeds_the_error_back():
    seen: list[dict] = []
    client = _client(['{"verdict": "ok"}', '{"verdict": "ok", "score": 9}'], seen)
    answer, usage = client.complete_structured(agent="T", system="s", user="u", schema=Answer)
    assert answer.score == 9 and usage.attempts == 2 and usage.prompt_tokens == 20
    assert "rejected" in seen[1]["body"]["messages"][-1]["content"]


def test_invalid_output_after_repair_raises_instead_of_falling_back():
    client = _client(["nope", "still nope"], [])
    with pytest.raises(LLMOutputError):
        client.complete_structured(agent="T", system="s", user="u", schema=Answer)


def test_model_mode_without_key_fails_loudly(monkeypatch):
    from ai_compliance_agent.config import reset_settings_cache

    monkeypatch.setenv("COMPLIANCE_ANALYZER", "llm")
    reset_settings_cache()
    with pytest.raises(LLMError, match="API key"):
        get_llm()
