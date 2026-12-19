"""Claude as a per-task provider: message conversion, request shape, outputs, errors, cost and task settings.

The Anthropic SDK client is replaced by a fake: no network, no key.
"""
import json
from types import SimpleNamespace

import anthropic
import httpx2
import pytest

from app.services.inference.llm import anthropic_provider as ap
from app.services.inference.llm.errors import LLMGenerationIncomplete, LLMRequestError
from app.services.inference.llm.factory import create_llm_provider
from app.services.inference.llm.policy import llm_purpose


def usage(inp=1000, out=200, read=0, write=0):
    return SimpleNamespace(input_tokens=inp, output_tokens=out, cache_read_input_tokens=read, cache_creation_input_tokens=write)


def reply(text="답변", stop="end_turn", model="claude-sonnet-5-5", blocks=None):
    return SimpleNamespace(content=blocks or [SimpleNamespace(type="text", text=text)], stop_reason=stop, model=model,
                           usage=usage())


class FakeMessages:
    def __init__(self, replies):
        self.replies, self.requests = list(replies), []

    async def create(self, **request):
        self.requests.append(request)
        answer = self.replies.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer


def provider(monkeypatch, model="claude-sonnet-5-5", replies=(), effort=None):
    made = create_llm_provider("anthropic", base_url="https://api.anthropic.com", model=model, timeout=30,
                               thinking=False, api_key="test-key", reasoning_effort=effort)
    standard, beta = FakeMessages(replies), FakeMessages(replies)
    monkeypatch.setattr(made, "_client", SimpleNamespace(messages=standard, beta=SimpleNamespace(messages=beta),
                                                         close=lambda: None))
    return made, standard, beta


def test_openai_shaped_messages_become_claude_messages():
    system, messages = ap.to_claude([
        {"role": "system", "content": "규칙 A"}, {"role": "system", "content": "규칙 B"},
        {"role": "user", "content": "질문"},
        {"role": "assistant", "content": "찾아볼게요", "tool_calls": [
            {"id": "c1", "type": "function", "function": {"name": "read_article", "arguments": '{"law": "소득세법"}'}},
            {"id": "c2", "type": "function", "function": {"name": "search_law", "arguments": "{broken"}}]},
        {"role": "tool", "tool_call_id": "c1", "content": "원문"},
        {"role": "tool", "tool_call_id": "c2", "content": "결과"},
        {"role": "assistant", "content": "답"}])
    assert system == "규칙 A\n\n규칙 B"
    assert messages[1] == {"role": "assistant", "content": [
        {"type": "text", "text": "찾아볼게요"},
        {"type": "tool_use", "id": "c1", "name": "read_article", "input": {"law": "소득세법"}},
        {"type": "tool_use", "id": "c2", "name": "search_law", "input": {}}]}
    assert messages[2] == {"role": "user", "content": [   # one user turn carries both results
        {"type": "tool_result", "tool_use_id": "c1", "content": "원문"},
        {"type": "tool_result", "tool_use_id": "c2", "content": "결과"}]}
    assert ap.to_claude([{"role": "assistant", "content": "먼저"}])[1][0]["role"] == "user"


async def test_a_request_has_no_temperature_sets_effort_and_uses_the_fallback_beta(monkeypatch):
    made, standard, beta = provider(monkeypatch, replies=[reply("첫째"), reply("둘째")])
    assert await made.complete([{"role": "system", "content": "S"}, {"role": "user", "content": "Q"}], 0.3, -1) == "첫째"
    sent = beta.requests[0]
    assert "temperature" not in sent and sent["system"] == "S" and sent["max_tokens"] == ap.LLM_REMOTE_MAX_TOKENS
    assert sent["output_config"] == {"effort": "medium"} and sent["fallbacks"] == "default" and sent["betas"] == [ap.FALLBACK_BETA]
    token = llm_purpose.set("tool_selection")
    try:
        await made.complete([{"role": "user", "content": "Q"}], 0.0, 300)
    finally:
        llm_purpose.reset(token)
    assert beta.requests[1]["output_config"] == {"effort": "low"} and beta.requests[1]["max_tokens"] == 300
    haiku, standard, beta = provider(monkeypatch, model="claude-haiku-5-5", replies=[reply(model="claude-haiku-5-5")], effort="none")
    await haiku.complete([{"role": "user", "content": "Q"}], 0.3, -1)
    assert standard.requests[0]["output_config"] == {"effort": "low"} and "fallbacks" not in standard.requests[0] and not beta.requests
    old, standard, _ = provider(monkeypatch, model="claude-haiku-4-5", replies=[reply(model="claude-haiku-4-5")])
    await old.complete([{"role": "user", "content": "Q"}], 0.3, -1)
    assert "output_config" not in standard.requests[0]   # an older model rejects effort


async def test_structured_outputs_drop_the_constraints_claude_does_not_take(monkeypatch):
    made, _, beta = provider(monkeypatch, replies=[reply(json.dumps({"label": "양도소득세"}))])
    schema = {"type": "object", "additionalProperties": False, "required": ["label"],
              "properties": {"label": {"type": "string", "maxLength": 20}}}
    assert await made.structured([{"role": "user", "content": "Q"}], schema, 0, 500) == {"label": "양도소득세"}
    sent = beta.requests[0]["output_config"]["format"]
    assert sent["type"] == "json_schema" and "maxLength" not in sent["schema"]["properties"]["label"]   # kept as description text
    assert sent["schema"]["properties"]["label"]["type"] == "string" and schema["properties"]["label"]["maxLength"] == 20
    broken, _, _ = provider(monkeypatch, replies=[reply("not json")])
    with pytest.raises(LLMGenerationIncomplete, match="invalid_structured_output"):
        await broken.structured([{"role": "user", "content": "Q"}], schema, 0, 500)


async def test_refusal_truncation_and_empty_answers_are_incomplete(monkeypatch):
    made, _, _ = provider(monkeypatch, replies=[reply(stop="refusal"), reply("앞부분", stop="max_tokens"), reply("  ")])
    with pytest.raises(LLMGenerationIncomplete, match="refusal"):
        await made.complete([{"role": "user", "content": "Q"}], 0.3, -1)
    with pytest.raises(LLMGenerationIncomplete) as cut:
        await made.complete([{"role": "user", "content": "Q"}], 0.3, -1)
    assert cut.value.reason == "length" and cut.value.partial_content == "앞부분"
    with pytest.raises(LLMGenerationIncomplete, match="empty_content"):
        await made.complete([{"role": "user", "content": "Q"}], 0.3, -1)


async def test_a_tool_turn_comes_back_in_the_openai_shape(monkeypatch):
    blocks = [SimpleNamespace(type="thinking", thinking=""), SimpleNamespace(type="text", text="조문을 읽겠습니다"),
              SimpleNamespace(type="tool_use", id="toolu_1", name="read_article", input={"law": "소득세법", "article": "제89조"})]
    made, _, beta = provider(monkeypatch, replies=[reply(stop="tool_use", blocks=blocks)])
    tools = [{"type": "function", "function": {"name": "read_article", "description": "조문", "strict": True,
                                                "parameters": {"type": "object", "additionalProperties": False, "required": ["law"],
                                                               "properties": {"law": {"type": "string", "maxLength": 100}}}}}]
    message = await made.tool_step([{"role": "user", "content": "Q"}], tools, 0, -1)
    assert message == {"role": "assistant", "content": "조문을 읽겠습니다", "tool_calls": [
        {"id": "toolu_1", "type": "function", "function": {"name": "read_article", "arguments": '{"law": "소득세법", "article": "제89조"}'}}]}
    sent = beta.requests[0]
    assert sent["tool_choice"] == {"type": "auto"} and sent["tools"][0]["name"] == "read_article" and sent["tools"][0]["strict"]
    assert "maxLength" not in sent["tools"][0]["input_schema"]["properties"]["law"]


async def test_provider_errors_become_safe_public_errors(monkeypatch):
    request = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
    failures = [anthropic.RateLimitError("slow down", response=httpx2.Response(429, request=request), body=None),
                anthropic.BadRequestError("Your credit balance is too low", response=httpx2.Response(400, request=request), body=None),
                anthropic.APITimeoutError(request=request),
                anthropic.APIConnectionError(request=request),
                anthropic.AuthenticationError("bad key sk-ant-secret", response=httpx2.Response(401, request=request), body=None)]
    made, _, _ = provider(monkeypatch, replies=failures)
    codes = []
    for _ in failures:
        with pytest.raises(LLMRequestError) as error:
            await made.complete([{"role": "user", "content": "Q"}], 0.3, -1)
        codes.append(error.value.code)
        assert "sk-ant" not in error.value.message
    assert codes == ["llm_rate_limited", "llm_credit_required", "llm_timeout", "llm_connection_error", "llm_provider_error"]


async def test_usage_and_cost_are_recorded_at_list_prices(monkeypatch):
    made, _, _ = provider(monkeypatch, replies=[reply(), reply(model="claude-opus-4-8")])
    await made.complete([{"role": "user", "content": "Q"}], 0.3, -1)
    totals = made.usage_snapshot()
    assert totals["prompt_tokens"] == 1000 and totals["completion_tokens"] == 200
    assert totals["cost"] == pytest.approx((1000 * 2.0 + 200 * 10.0) / 1e6)   # Sonnet 5.5
    await made.complete([{"role": "user", "content": "Q"}], 0.3, -1)            # answered by a model without a listed price
    assert made.usage_snapshot()["cost"] == pytest.approx((1000 * 2.0 + 200 * 10.0) / 1e6)
    assert ap.cost("claude-haiku-5-5", usage(inp=150_000, out=1000)) == pytest.approx((150_000 * 0.5 + 1000 * 2.5) / 1e6)
    assert ap.cost("claude-opus-5-5", usage(inp=0, out=0, read=10_000, write=1000)) == pytest.approx((10_000 * 0.2 + 1000 * 4 * 1.25) / 1e6)


def test_every_task_can_choose_anthropic_and_the_evaluation_judge_is_a_task(monkeypatch):
    import config
    monkeypatch.setitem(config.PROVIDER_API_KEYS, "anthropic", "anthropic-key")
    monkeypatch.setenv("LLM_TASK_ANSWER_PROVIDER", "anthropic")
    monkeypatch.setenv("LLM_TASK_ANSWER_MODEL", "claude-sonnet-5-5")
    answer = config._task_settings("answer")
    assert (answer.provider, answer.model, answer.base_url, answer.api_key, answer.reasoning_effort) == (
        "anthropic", "claude-sonnet-5-5", "https://api.anthropic.com", "anthropic-key", None)
    assert "evaluation_judge" in config.LLM_TASK_NAMES
    monkeypatch.setenv("GOLD_JUDGE_MODEL", "google/gemini-4-hydrogen")
    legacy = config._task_settings("evaluation_judge")
    assert (legacy.provider, legacy.model) == ("openrouter", "google/gemini-4-hydrogen")
    monkeypatch.setenv("LLM_TASK_EVALUATION_JUDGE_PROVIDER", "anthropic")
    monkeypatch.setenv("LLM_TASK_EVALUATION_JUDGE_MODEL", "claude-haiku-5-5")
    judge = config._task_settings("evaluation_judge")
    assert (judge.provider, judge.model) == ("anthropic", "claude-haiku-5-5")
    with pytest.raises(ValueError, match="ANTHROPIC_API_KEY"):
        create_llm_provider("anthropic", base_url="https://api.anthropic.com", model="claude-sonnet-5-5", timeout=30,
                            thinking=False, api_key="")


async def test_the_shared_client_sends_a_task_to_claude_and_keeps_others_where_they_were(monkeypatch):
    import config
    from dataclasses import replace

    from app.services import llm_client
    settings = dict(config.LLM_TASK_SETTINGS)
    settings["answer"] = replace(settings["answer"], provider="anthropic", model="claude-sonnet-5-5",
                                 base_url="https://api.anthropic.com", api_key="k", reasoning_effort=None)
    monkeypatch.setattr(llm_client, "LLM_TASK_SETTINGS", settings)
    monkeypatch.setattr(llm_client, "_provider_instances", {})
    fake = FakeMessages([reply("클로드 답변")])

    def build(*args, **kwargs):
        made = create_llm_provider(*args, **kwargs)
        if isinstance(made, ap.AnthropicLLMProvider):
            made._client = SimpleNamespace(messages=fake, beta=SimpleNamespace(messages=fake))
        return made
    monkeypatch.setattr(llm_client, "create_llm_provider", build)
    assert await llm_client.call_llm([{"role": "user", "content": "Q"}], purpose="answer") == "클로드 답변"
    assert isinstance(llm_client._get_provider("answer"), ap.AnthropicLLMProvider)
    assert not isinstance(llm_client._get_provider("tool_selection"), ap.AnthropicLLMProvider)
    assert llm_client.usage_totals()["cost"] > 0
