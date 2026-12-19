"""Claude through the official Anthropic SDK, as one more provider a task can choose (LLM_TASK_<NAME>_PROVIDER=anthropic).

The rest of the code speaks the OpenAI chat shape (system/user/assistant/tool messages, OpenAI tool definitions and
tool calls). This adapter converts that shape in and out, so a task switches provider by configuration alone.

What differs from the OpenAI-compatible provider, and why:
- No `temperature`: current Claude models reject sampling parameters (SDK 2.x has no such argument). Depth is set
  with `output_config.effort` instead: `low` for short extraction calls, `medium` otherwise, or the task's
  LLM_TASK_<NAME>_REASONING_EFFORT.
- JSON outputs use `output_config.format`. Claude does not accept length and range constraints (maxLength, minimum,
  maxItems …); the SDK's transform moves them into descriptions and the caller's pydantic models still enforce them.
- Opus 5.5 / Sonnet 5.5 / Fable may decline a request (`stop_reason: refusal`); the server-side fallback beta reroutes
  such a request to another model inside the same call, so it is enabled for those models.
- Cost is computed from the published per-token prices below (the API reports tokens, not dollars).
- A multi-turn tool loop (agent mode's native decider) gets back only text and tool calls; Claude's thinking blocks are
  not carried between turns. The default JSON decider makes one call per step and is unaffected.
"""
import json
import logging
import time
from typing import AsyncGenerator

import anthropic

from app.services.inference.llm.errors import LLMGenerationIncomplete, LLMRequestError
from app.services.inference.llm.policy import EXTRACTION_PURPOSES, llm_purpose
from config import LLM_REMOTE_MAX_TOKENS

logger = logging.getLogger(__name__)

DEFAULT_MAX_TOKENS = 16000
# USD per million tokens: input, output, cache read (Anthropic list prices, 2026-11). Cache writes are 1.25x input.
PRICES = {
    "claude-fable-5-2": (8.0, 40.0, 0.20), "claude-opus-5-5": (4.0, 20.0, 0.20), "claude-opus-5": (5.0, 25.0, 0.50),
    "claude-sonnet-5-5": (2.0, 10.0, 0.10), "claude-sonnet-5": (2.0, 10.0, 0.20), "claude-haiku-5-5": (0.10, 0.50, 0.01),
}
HAIKU_LONG_PROMPT = (100_000, 0.50, 2.50)   # Haiku 5.5 above 100K prompt tokens
# Models that take output_config.effort; older ones reject it.
EFFORT_MODELS = ("claude-fable-", "claude-mythos-", "claude-opus-5", "claude-sonnet-5", "claude-haiku-5",
                 "claude-opus-4-6", "claude-opus-4-7", "claude-opus-4-8", "claude-sonnet-4-6")
FALLBACK_MODELS = ("claude-fable-5-2", "claude-fable-5-1", "claude-opus-5-5", "claude-opus-5", "claude-sonnet-5-5")
FALLBACK_BETA = "server-side-fallback-2026-07-01"
EFFORTS = {"none": "low", "minimal": "low", "low": "low", "medium": "medium", "high": "high", "xhigh": "xhigh", "max": "max"}


def claude_schema(schema: dict) -> dict:
    """The schema with the constraints Claude's structured outputs do not take moved into descriptions."""
    from anthropic.lib._parse._transform import transform_schema
    return transform_schema(schema)


def to_claude(messages: list[dict]) -> tuple[str, list[dict]]:
    """OpenAI-shaped messages -> (system text, Claude messages)."""
    system, out = [], []
    for message in messages:
        role, content = message.get("role"), message.get("content")
        if role == "system":
            if content:
                system.append(str(content))
        elif role == "tool":
            block = {"type": "tool_result", "tool_use_id": message.get("tool_call_id", ""), "content": str(content or "")}
            if out and out[-1]["role"] == "user" and isinstance(out[-1]["content"], list) \
                    and all(b.get("type") == "tool_result" for b in out[-1]["content"]):
                out[-1]["content"].append(block)   # all results of one turn go back in one user message
            else:
                out.append({"role": "user", "content": [block]})
        elif role == "assistant" and message.get("tool_calls"):
            blocks = [{"type": "text", "text": str(content)}] if content else []
            for call in message["tool_calls"]:
                function = call.get("function") or {}
                try:
                    arguments = json.loads(function.get("arguments") or "{}")
                except json.JSONDecodeError:
                    arguments = {}
                blocks.append({"type": "tool_use", "id": call.get("id", ""), "name": function.get("name", ""),
                               "input": arguments if isinstance(arguments, dict) else {}})
            out.append({"role": "assistant", "content": blocks})
        elif role in {"user", "assistant"}:
            out.append({"role": role, "content": str(content or "")})
    if out and out[0]["role"] != "user":
        out.insert(0, {"role": "user", "content": "(대화 시작)"})
    return "\n\n".join(system), out


def to_claude_tools(tools: list[dict]) -> list[dict]:
    converted = []
    for tool in tools:
        function = tool.get("function", tool)
        item = {"name": function["name"], "description": function.get("description", ""),
                "input_schema": claude_schema(function.get("parameters") or {"type": "object", "properties": {}})}
        if function.get("strict"):
            item["strict"] = True
        converted.append(item)
    return converted


def cost(model: str, usage) -> float | None:
    """USD from token counts at list prices; None for a model without a known price (a missing cost is not zero)."""
    price = PRICES.get(model)
    if price is None:
        return None
    inp = getattr(usage, "input_tokens", 0) or 0
    out = getattr(usage, "output_tokens", 0) or 0
    read = getattr(usage, "cache_read_input_tokens", 0) or 0
    write = getattr(usage, "cache_creation_input_tokens", 0) or 0
    unit_in, unit_out, unit_read = price
    if model == "claude-haiku-5-5" and inp + read + write > HAIKU_LONG_PROMPT[0]:
        unit_in, unit_out = HAIKU_LONG_PROMPT[1:]
    return (inp * unit_in + out * unit_out + read * unit_read + write * unit_in * 1.25) / 1_000_000


class AnthropicLLMProvider:
    name = "anthropic"

    def __init__(self, base_url: str, api_key: str, model: str, timeout: float, reasoning_effort: str | None = None):
        if not api_key:
            raise ValueError("ANTHROPIC_API_KEY is required when a task's provider is anthropic")
        self.model = model
        self.timeout = timeout
        self.reasoning_effort = reasoning_effort
        self._usage_totals: dict[str, float | int] = {}
        self._client = anthropic.AsyncAnthropic(api_key=api_key, base_url=base_url or None, timeout=timeout, max_retries=2)

    # ── request ──────────────────────────────────────────────────────────────
    def _effort(self) -> str | None:
        if not self.model.startswith(EFFORT_MODELS):
            return None
        if self.reasoning_effort:
            return EFFORTS.get(self.reasoning_effort, "medium")
        return "low" if llm_purpose.get() in EXTRACTION_PURPOSES else "medium"

    def _request(self, messages: list[dict], max_tokens: int, output_format: dict | None = None,
                 tools: list[dict] | None = None) -> dict:
        system, converted = to_claude(messages)
        cap = min(max_tokens, LLM_REMOTE_MAX_TOKENS) if max_tokens >= 0 else LLM_REMOTE_MAX_TOKENS
        request = {"model": self.model, "max_tokens": cap, "messages": converted}
        if system:
            request["system"] = system
        output_config = {}
        if (effort := self._effort()) is not None:
            output_config["effort"] = effort
        if output_format is not None:
            output_config["format"] = output_format
        if output_config:
            request["output_config"] = output_config
        if tools:
            request.update(tools=tools, tool_choice={"type": "auto"})
        if self.model.startswith(FALLBACK_MODELS):
            request.update(betas=[FALLBACK_BETA], fallbacks="default")
        return request

    def _messages(self):
        """The beta namespace carries the fallback parameter; both namespaces take the same request otherwise."""
        return self._client.beta.messages if self.model.startswith(FALLBACK_MODELS) else self._client.messages

    @staticmethod
    def _error(exc: Exception) -> LLMRequestError:
        if isinstance(exc, anthropic.RateLimitError):
            return LLMRequestError("llm_rate_limited", "AI 제공자의 요청 한도에 도달했습니다. 잠시 후 다시 시도해 주세요.", 429)
        if isinstance(exc, anthropic.PaymentRequiredError) or (
                isinstance(exc, anthropic.BadRequestError) and "credit" in str(getattr(exc, "message", "")).lower()):
            return LLMRequestError("llm_credit_required", "AI 제공자 잔액 또는 사용 한도를 확인해야 합니다. 관리자에게 문의해 주세요.", 503)
        if isinstance(exc, anthropic.APITimeoutError):
            return LLMRequestError("llm_timeout", "AI 응답 제한 시간이 초과되었습니다. 질문을 나누어 다시 시도해 주세요.", 504)
        if isinstance(exc, anthropic.APIConnectionError):
            return LLMRequestError("llm_connection_error", "AI 제공자와 연결이 끊겼습니다. 잠시 후 다시 시도해 주세요.")
        return LLMRequestError("llm_provider_error", "AI 제공자 요청에 실패했습니다. 잠시 후 다시 시도해 주세요.")

    async def _create(self, request: dict):
        started = time.monotonic()
        try:
            response = await self._messages().create(**request)
        except anthropic.APIError as exc:
            # Type and status only: no provider body, prompt or key.
            logger.warning("Anthropic request failed model=%s purpose=%s error=%s status=%s", self.model,
                           llm_purpose.get(), type(exc).__name__, getattr(exc, "status_code", None))
            raise self._error(exc) from exc
        self._record_usage(response, time.monotonic() - started)
        return response

    # ── bookkeeping ──────────────────────────────────────────────────────────
    def _record_usage(self, response, seconds: float | None = None) -> None:
        usage = getattr(response, "usage", None)
        if seconds is not None:
            logger.info("LLM call provider=anthropic model=%s purpose=%s seconds=%.1f paced=0.0",
                        getattr(response, "model", self.model), llm_purpose.get(), seconds)
        if usage is None:
            return
        prompt = (usage.input_tokens or 0) + (getattr(usage, "cache_read_input_tokens", 0) or 0) \
            + (getattr(usage, "cache_creation_input_tokens", 0) or 0)
        metrics = {"prompt_tokens": prompt, "completion_tokens": usage.output_tokens or 0,
                   "total_tokens": prompt + (usage.output_tokens or 0)}
        # Priced at the model that answered (a fallback answers at its own price).
        if (dollars := cost(getattr(response, "model", "") or self.model, usage)) is not None:
            metrics["cost"] = round(dollars, 8)
        for key, value in metrics.items():
            self._usage_totals[key] = self._usage_totals.get(key, 0) + value
        logger.info("LLM usage provider=anthropic model=%s purpose=%s metrics=%s", self.model, llm_purpose.get(), metrics)

    def usage_snapshot(self) -> dict[str, float | int]:
        return dict(self._usage_totals)

    @staticmethod
    def _text(response) -> str:
        return "".join(block.text for block in response.content if getattr(block, "type", "") == "text")

    @staticmethod
    def _check_stop(response) -> None:
        reason = getattr(response, "stop_reason", None)
        if reason == "refusal":
            raise LLMGenerationIncomplete("refusal")
        if reason == "max_tokens":
            raise LLMGenerationIncomplete("length", AnthropicLLMProvider._text(response))

    # ── LLMProvider ──────────────────────────────────────────────────────────
    async def complete(self, messages: list[dict], temperature: float, max_tokens: int) -> str:
        response = await self._create(self._request(messages, max_tokens))
        self._check_stop(response)
        text = self._text(response)
        if not text.strip():
            raise LLMGenerationIncomplete("empty_content")
        return text

    async def structured(self, messages: list[dict], schema: dict, temperature: float, max_tokens: int) -> dict:
        output_format = {"type": "json_schema", "schema": claude_schema(schema)}
        response = await self._create(self._request(messages, max_tokens, output_format=output_format))
        self._check_stop(response)
        try:
            result = json.loads(self._text(response))
        except json.JSONDecodeError as exc:
            raise LLMGenerationIncomplete("invalid_structured_output") from exc
        if not isinstance(result, dict):
            raise LLMGenerationIncomplete("invalid_structured_output")
        return result

    async def tool_step(self, messages: list[dict], tools: list[dict], temperature: float, max_tokens: int) -> dict:
        """One assistant turn with tool calls, returned in the OpenAI message shape the deciders read."""
        response = await self._create(self._request(messages, max_tokens, tools=to_claude_tools(tools)))
        if response.stop_reason == "refusal":
            raise LLMGenerationIncomplete("refusal")
        if response.stop_reason == "max_tokens":
            raise LLMGenerationIncomplete("length")
        calls = [{"id": block.id, "type": "function",
                  "function": {"name": block.name, "arguments": json.dumps(block.input, ensure_ascii=False)}}
                 for block in response.content if getattr(block, "type", "") == "tool_use"]
        return {"role": "assistant", "content": self._text(response) or None, **({"tool_calls": calls} if calls else {})}

    async def stream(self, messages: list[dict], temperature: float, max_tokens: int) -> AsyncGenerator[str, None]:
        request = self._request(messages, max_tokens)
        has_content = False
        try:
            async with self._messages().stream(**request) as stream:
                async for text in stream.text_stream:
                    if text:
                        has_content = True
                        yield text
                final = await stream.get_final_message()
        except anthropic.APIError as exc:
            raise self._error(exc) from exc
        self._record_usage(final)
        self._check_stop(final)
        if not has_content:
            raise LLMGenerationIncomplete("empty_content")

    async def close(self) -> None:
        await self._client.close()
