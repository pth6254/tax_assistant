"""Choosing OpenAI, Gemini, DeepSeek, GLM or Qwen per task: addresses, keys and each provider's request shape.

No real provider is called: requests go to an httpx mock transport and are inspected.
"""
import json
from unittest.mock import AsyncMock

import httpx
import pytest

import config
from app.services.inference.llm import openai_compatible as adapter
from app.services.inference.llm.factory import create_llm_provider

NEW = {
    "openai": ("https://api.openai.com/v1", "OPENAI_API_KEY"),
    "gemini": ("https://generativelanguage.googleapis.com/v1beta/openai", "GEMINI_API_KEY"),
    "deepseek": ("https://api.deepseek.com", "DEEPSEEK_API_KEY"),
    "glm": ("https://api.z.ai/api/paas/v4", "GLM_API_KEY"),
    "qwen": ("https://dashscope-intl.aliyuncs.com/compatible-mode/v1", "QWEN_API_KEY"),
}
SCHEMA = {"type": "object", "properties": {"verdict": {"type": "string"}}, "required": ["verdict"],
          "additionalProperties": False}


@pytest.mark.parametrize("name", NEW)
def test_each_provider_has_its_address_and_own_key(monkeypatch, name):
    url, env = NEW[name]
    assert config.REMOTE_LLM_PROVIDERS[name] == (url, env)
    monkeypatch.setitem(config.PROVIDER_API_KEYS, name, f"{name}-key")
    monkeypatch.setenv("LLM_TASK_ANSWER_PROVIDER", name)
    monkeypatch.setenv("LLM_TASK_ANSWER_MODEL", "some-model")
    settings = config._task_settings("answer")
    assert (settings.provider, settings.base_url, settings.api_key) == (name, url, f"{name}-key")
    assert f"{name}-key" not in repr(settings)
    made = create_llm_provider(name, base_url=url, api_key="k", model="m", timeout=5, thinking=False)
    assert isinstance(made, adapter.OpenAICompatibleLLMProvider) and made.provider == name
    with pytest.raises(ValueError, match=env):
        create_llm_provider(name, base_url=url, api_key="", model="m", timeout=5, thinking=False)


def test_unknown_provider_is_rejected(monkeypatch):
    monkeypatch.setenv("LLM_TASK_ANSWER_PROVIDER", "mistral")
    with pytest.raises(ValueError, match="PROVIDER"):
        config._task_settings("answer")


def provider_for(monkeypatch, name, *, effort=None, reply=None):
    sent = []

    def handler(request):
        sent.append(json.loads(request.content))
        if sent[-1].get("stream"):
            body = ('data: {"choices":[{"delta":{"content":"ok"},"finish_reason":"stop"}]}\n\n'
                    'data: [DONE]\n\n')
            return httpx.Response(200, text=body)
        return httpx.Response(200, json=reply or {
            "choices": [{"message": {"content": '{"verdict": "agree"}'}, "finish_reason": "stop"}]})

    monkeypatch.setattr(adapter, "wait_for_slot", AsyncMock())
    client = httpx.AsyncClient(base_url="https://example.test/v1/", transport=httpx.MockTransport(handler))
    monkeypatch.setattr(adapter.httpx, "AsyncClient", lambda **kwargs: client)
    return adapter.OpenAICompatibleLLMProvider("https://example.test/v1", "secret", "m", 5, False, name,
                                               reasoning_effort=effort), sent


@pytest.mark.asyncio
@pytest.mark.parametrize("name", ["deepseek", "glm"])
async def test_json_object_providers_get_the_schema_in_the_prompt(monkeypatch, name):
    made, sent = provider_for(monkeypatch, name)
    result = await made.structured([{"role": "system", "content": "Judge."}, {"role": "user", "content": "Q"}],
                                   SCHEMA, 0.0, -1)
    assert result == {"verdict": "agree"}
    body = sent[0]
    assert body["response_format"] == {"type": "json_object"}
    assert body["messages"][0]["content"].startswith("Judge.") and '"verdict"' in body["messages"][0]["content"]
    assert "json" in body["messages"][0]["content"] and body["messages"][1] == {"role": "user", "content": "Q"}
    no_system = (await made.structured([{"role": "user", "content": "Q"}], SCHEMA, 0.0, -1), sent[1]["messages"])
    assert no_system[1][0]["role"] == "system" and no_system[1][1] == {"role": "user", "content": "Q"}


@pytest.mark.asyncio
@pytest.mark.parametrize("name", ["openai", "gemini", "qwen"])
async def test_schema_providers_get_strict_json_schema(monkeypatch, name):
    made, sent = provider_for(monkeypatch, name)
    await made.structured([{"role": "user", "content": "Q"}], SCHEMA, 0.0, -1)
    assert sent[0]["response_format"]["type"] == "json_schema"
    assert sent[0]["response_format"]["json_schema"]["schema"] == SCHEMA
    assert sent[0]["messages"] == [{"role": "user", "content": "Q"}]
    assert "provider" not in sent[0]      # OpenRouter-only routing field


@pytest.mark.asyncio
@pytest.mark.parametrize("name,effort_sent", [("openai", True), ("gemini", True), ("deepseek", False),
                                              ("glm", False), ("qwen", False)])
async def test_effort_goes_only_where_it_is_understood(monkeypatch, name, effort_sent):
    made, sent = provider_for(monkeypatch, name, effort="low")
    await made.complete([{"role": "user", "content": "Q"}], 0.2, 500)
    body = sent[0]
    assert ("reasoning_effort" in body) is effort_sent
    assert ("temperature" in body) is (not effort_sent)
    # OpenAI's own API takes max_completion_tokens; the others take max_tokens. Both keep the remote cap.
    assert body == {**body, ("max_completion_tokens" if name == "openai" else "max_tokens"): 500}
    assert ("max_tokens" in body) is (name != "openai")


@pytest.mark.asyncio
@pytest.mark.parametrize("name,usage", [("openai", True), ("deepseek", True), ("qwen", True),
                                        ("gemini", False), ("glm", False)])
async def test_stream_usage_is_requested_only_where_documented(monkeypatch, name, usage):
    made, sent = provider_for(monkeypatch, name)
    assert [part async for part in made.stream([{"role": "user", "content": "Q"}], 0.3, -1)] == ["ok"]
    assert ("stream_options" in sent[0]) is usage
    assert sent[0]["max_tokens" if name != "openai" else "max_completion_tokens"] == config.LLM_REMOTE_MAX_TOKENS


@pytest.mark.asyncio
@pytest.mark.parametrize("name,parallel", [("openai", True), ("gemini", False), ("deepseek", False),
                                           ("glm", False), ("qwen", False)])
async def test_tool_step_sends_parallel_flag_only_to_openai_style_apis(monkeypatch, name, parallel):
    call = {"id": "c1", "type": "function", "function": {"name": "search", "arguments": "{}"}}
    made, sent = provider_for(monkeypatch, name, reply={
        "choices": [{"message": {"role": "assistant", "tool_calls": [call]}, "finish_reason": "tool_calls"}]})
    message = await made.tool_step([{"role": "user", "content": "Q"}],
                                   [{"type": "function", "function": {"name": "search", "parameters": {}}}], 0.0, -1)
    assert message["tool_calls"] == [call]
    assert sent[0]["tool_choice"] == "auto" and ("parallel_tool_calls" in sent[0]) is parallel


@pytest.mark.asyncio
@pytest.mark.parametrize("name,listed,headers", [
    ("gemini", "models/gemini-x", ("authorization", "Bearer gk")),
    ("deepseek", "gemini-x", ("authorization", "Bearer gk")),
    ("anthropic", "gemini-x", ("x-api-key", "gk")),
])
async def test_health_check_reads_each_providers_model_list(monkeypatch, name, listed, headers):
    from app.routers import health
    real_client = httpx.AsyncClient
    seen = []

    def respond(request):
        seen.append(request)
        return httpx.Response(200, json={"data": [{"id": listed}]})

    monkeypatch.setattr(health.httpx, "AsyncClient",
                        lambda **kwargs: real_client(transport=httpx.MockTransport(respond), **kwargs))
    result = await health._llm_status(name, "gemini-x", config.REMOTE_LLM_PROVIDERS[name][0], "gk")
    assert result["status"] == "ok" and result["device"] == "remote"
    assert seen[0].headers[headers[0]] == headers[1]
    missing = await health._llm_status(name, "other", config.REMOTE_LLM_PROVIDERS[name][0], "")
    assert missing["status"] == "configuration_missing"
