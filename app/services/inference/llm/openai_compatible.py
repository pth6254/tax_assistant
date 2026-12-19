import asyncio
import json
import logging
import math
import hashlib
import time
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
from typing import AsyncGenerator

import httpx

from app.services.inference.llm.errors import LLMGenerationIncomplete, LLMRequestError
from app.services.inference.llm.policy import EXTRACTION_PURPOSES, llm_purpose
from config import LLM_REMOTE_MAX_TOKENS, OPENROUTER_PAID_REQUESTS_PER_MINUTE, OPENROUTER_REQUESTS_PER_MINUTE
from app.services.inference.llm.pacing import wait_for_slot

logger = logging.getLogger(__name__)

# What each OpenAI-format provider accepts, from its own documentation (checked 2026-12-19).
# Gemini maps reasoning_effort to its thinking levels; DeepSeek, GLM and Qwen use their own thinking switches.
EFFORT_PROVIDERS = frozenset({"openrouter", "openai", "openai-compatible", "gemini"})
# DeepSeek and GLM document only {"type": "json_object"}: the schema goes into the prompt instead.
SCHEMA_PROVIDERS = frozenset({"openrouter", "openai", "openai-compatible", "gemini", "qwen"})
# Streams report token usage only when asked with stream_options.include_usage.
STREAM_USAGE_PROVIDERS = frozenset({"openrouter", "openai", "deepseek", "qwen"})
PARALLEL_TOOL_PROVIDERS = frozenset({"openrouter", "openai", "openai-compatible"})


def with_schema_prompt(messages: list[dict], schema: dict) -> list[dict]:
    """JSON-object mode only promises some JSON object; the schema is told to the model and checked by the caller."""
    note = ("Reply with only one JSON object (json), no other text, that conforms to this JSON Schema:\n"
            + json.dumps(schema, ensure_ascii=False))
    if messages and messages[0].get("role") == "system" and isinstance(messages[0].get("content"), str):
        return [{**messages[0], "content": messages[0]["content"] + "\n\n" + note}, *messages[1:]]
    return [{"role": "system", "content": note}, *messages]


class OpenAICompatibleLLMProvider:
    name = "openai-compatible"

    def __init__(self, base_url: str, api_key: str, model: str, timeout: float, thinking: bool,
                 provider: str = "openai-compatible", reasoning_effort: str | None = None):
        self.model = model
        self.thinking = thinking
        self.provider = provider
        self.reasoning_effort = reasoning_effort
        self.timeout = timeout
        self._pacing_key = (base_url.rstrip('/'), model, hashlib.sha256(api_key.encode()).hexdigest())
        self._usage_totals: dict[str, float | int] = {}
        self._client = httpx.AsyncClient(
            base_url=base_url.rstrip("/") + "/",
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=timeout,
        )

    def _payload(self, messages: list[dict], temperature: float, max_tokens: int) -> dict:
        payload = {
            "model": self.model,
            "messages": messages,
        }
        if self.reasoning_effort is not None and self.provider in EFFORT_PROVIDERS:
            payload["reasoning_effort"] = self.reasoning_effort
        elif self.provider == "openrouter" and self.model == "openai/gpt-6-luna":
            # Extraction and answer generation have different reasoning needs.
            payload["reasoning_effort"] = "none" if llm_purpose.get() in EXTRACTION_PURPOSES else "low"
        elif self.provider == "openrouter" and self.model == "openai/gpt-5-nano":
            # GPT-5 nano is a reasoning model; temperature is not supported.
            payload["reasoning_effort"] = "minimal"
        else:
            payload["temperature"] = temperature
        max_tokens = min(max_tokens, LLM_REMOTE_MAX_TOKENS) if max_tokens >= 0 else LLM_REMOTE_MAX_TOKENS
        # OpenAI's own API rejects max_tokens on its reasoning models.
        payload["max_completion_tokens" if self.provider == "openai" else "max_tokens"] = max_tokens
        return payload

    @staticmethod
    def _retry_delay(response: httpx.Response, attempt: int) -> float | None:
        value = response.headers.get("Retry-After")
        try:
            delay = float(value) if value is not None else float(2 ** attempt)
        except ValueError:
            try:
                delay = (parsedate_to_datetime(value) - datetime.now(timezone.utc)).total_seconds()
            except (ValueError, TypeError, OverflowError):
                return None
        # Do not retry earlier than the upstream's requested wait.
        return max(0.0, delay) if math.isfinite(delay) and delay <= 4 else None

    @staticmethod
    def _check_status(response: httpx.Response) -> None:
        if response.status_code == 429:
            raise LLMRequestError("llm_rate_limited", "AI 제공자의 요청 한도에 도달했습니다. 잠시 후 다시 시도해 주세요.", 429)
        if response.status_code == 402:
            raise LLMRequestError("llm_credit_required", "AI 제공자 잔액 또는 사용 한도를 확인해야 합니다. 관리자에게 문의해 주세요.", 503)
        if response.is_error:
            raise LLMRequestError("llm_provider_error", "AI 제공자 요청에 실패했습니다. 잠시 후 다시 시도해 주세요.")

    @asynccontextmanager
    async def _response(self, payload: dict, timing: dict | None = None):
        """Retry only rejected HTTP 429, never a started stream or timeout."""
        try:
            async with asyncio.timeout(self.timeout):
                for attempt in range(3):
                    if self.provider == 'openrouter':
                        started = time.monotonic()
                        await wait_for_slot(self._pacing_key, self.requests_per_minute)
                        if timing is not None:
                            timing['paced'] = timing.get('paced', 0.0) + time.monotonic() - started
                    async with self._client.stream("POST", "chat/completions", json=payload) as response:
                        delay = self._retry_delay(response, attempt) if response.status_code == 429 else None
                        if response.status_code != 429 or attempt == 2 or delay is None:
                            self._check_status(response)
                            yield response
                            return
                    logger.warning("LLM rate limit provider=%s retry=%d", self.provider, attempt + 1)
                    await asyncio.sleep(delay)
        except (httpx.TimeoutException, TimeoutError) as exc:
            raise LLMRequestError("llm_timeout", "AI 응답 제한 시간이 초과되었습니다. 질문을 나누어 다시 시도해 주세요.", 504) from exc
        except httpx.TransportError as exc:
            raise LLMRequestError("llm_connection_error", "AI 제공자와 연결이 끊겼습니다. 잠시 후 다시 시도해 주세요.") from exc

    def _record_usage(self, data: dict, seconds: float | None = None, paced: float = 0.0) -> None:
        usage = data.get("usage")
        if seconds is not None:
            # How long each step's model call took, and how much of it was local pacing.
            logger.info("LLM call provider=%s model=%s purpose=%s seconds=%.1f paced=%.1f",
                        self.provider, self.model, llm_purpose.get(), seconds, paced)
        if not isinstance(usage, dict):
            return
        # Numeric metadata only: no prompts, answers, API keys or provider bodies.
        safe = {k: v for k, v in usage.items()
                if k in {"prompt_tokens", "completion_tokens", "total_tokens", "cost"}
                and type(v) in {int, float}}
        for key, value in safe.items():
            self._usage_totals[key] = self._usage_totals.get(key, 0) + value
        logger.info("LLM usage provider=%s model=%s purpose=%s metrics=%s",
                    self.provider, self.model, llm_purpose.get(), safe)

    def usage_snapshot(self) -> dict[str, float | int]:
        """Provider-reported totals only; a missing cost is not zero cost."""
        return dict(self._usage_totals)

    @property
    def requests_per_minute(self) -> int:
        """Pacing applies to OpenRouter's free variants, which are capped; paid models are not."""
        return OPENROUTER_REQUESTS_PER_MINUTE if self.model.endswith(":free") else OPENROUTER_PAID_REQUESTS_PER_MINUTE

    async def _json_response(self, payload: dict) -> dict:
        started, timing = time.monotonic(), {}
        async with self._response(payload, timing) as response:
            await response.aread()
            data = response.json()
            self._record_usage(data, time.monotonic() - started, timing.get('paced', 0.0))
            return data

    @staticmethod
    def _choice(data: dict) -> dict:
        if "error" in data:
            raise RuntimeError("LLM provider returned an error")
        choice = data["choices"][0]
        reason = choice.get("finish_reason")
        if reason and reason != "stop":
            raise LLMGenerationIncomplete(reason)
        return choice

    async def complete(self, messages: list[dict], temperature: float, max_tokens: int) -> str:
        data = await self._json_response(self._payload(messages, temperature, max_tokens))
        if data.get("choices") and data["choices"][0].get("finish_reason") == "length":
            partial = data["choices"][0].get("message", {}).get("content")
            raise LLMGenerationIncomplete("length", partial if isinstance(partial, str) else "")
        content = self._choice(data)["message"].get("content")
        if not isinstance(content, str) or not content.strip():
            raise LLMGenerationIncomplete("empty_content")
        return content

    async def structured(self, messages: list[dict], schema: dict, temperature: float, max_tokens: int) -> dict:
        if self.provider in SCHEMA_PROVIDERS:
            payload = self._payload(messages, temperature, max_tokens)
            payload["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": "structured_response", "strict": True, "schema": schema},
            }
        else:
            payload = self._payload(with_schema_prompt(messages, schema), temperature, max_tokens)
            payload["response_format"] = {"type": "json_object"}
        if self.provider == "openrouter":
            payload["provider"] = {"require_parameters": True}
        attempts = 2 if self.provider == "openrouter" else 1
        for _ in range(attempts):
            data = await self._json_response(payload)
            content = self._choice(data)["message"].get("content")
            if not isinstance(content, str) or not content.strip():
                continue
            try:
                result = json.loads(content)
            except json.JSONDecodeError:
                continue
            if isinstance(result, dict):
                return result
        raise LLMGenerationIncomplete("invalid_structured_output")

    async def tool_step(self, messages: list[dict], tools: list[dict], temperature: float, max_tokens: int) -> dict:
        """One assistant turn with provider tool calls (agent mode's native decider): the message, unexecuted."""
        payload = self._payload(messages, temperature, max_tokens)
        payload.update(tools=tools, tool_choice="auto")
        if self.provider in PARALLEL_TOOL_PROVIDERS:
            payload["parallel_tool_calls"] = True
        if self.provider == "openrouter":
            payload["provider"] = {"require_parameters": True}
        data = await self._json_response(payload)
        if "error" in data or not data.get("choices"):
            raise RuntimeError("LLM provider returned an error")
        choice = data["choices"][0]
        if choice.get("finish_reason") not in (None, "stop", "tool_calls"):
            raise LLMGenerationIncomplete(choice.get("finish_reason"))
        return choice.get("message") or {}

    async def stream(self, messages: list[dict], temperature: float, max_tokens: int) -> AsyncGenerator[str, None]:
        payload = self._payload(messages, temperature, max_tokens)
        payload["stream"] = True
        if self.provider in STREAM_USAGE_PROVIDERS:
            payload["stream_options"] = {"include_usage": True}
        async with self._response(payload) as response:
            completed = False
            has_content = False
            async for line in response.aiter_lines():
                if not line.startswith("data: "):
                    continue
                data = line[6:]
                if data == "[DONE]":
                    completed = True
                    break
                event = json.loads(data)
                self._record_usage(event)
                if "error" in event:
                    raise RuntimeError("LLM provider returned a streaming error")
                if not event.get("choices"):
                    continue
                choice = event["choices"][0]
                content = choice["delta"].get("content")
                if content:
                    has_content = True
                    yield content
                # Preserve content in the final length event before resuming.
                self._choice(event)
            if not completed:
                raise RuntimeError("LLM stream ended before completion")
            if not has_content:
                raise LLMGenerationIncomplete("empty_content")

    async def close(self) -> None:
        await self._client.aclose()
