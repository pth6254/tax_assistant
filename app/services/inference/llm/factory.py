from config import REMOTE_LLM_PROVIDERS

from .base import LLMProvider
from .ollama import OllamaLLMProvider
from .openai_compatible import OpenAICompatibleLLMProvider


def create_llm_provider(
    provider: str,
    *,
    base_url: str,
    model: str,
    timeout: float,
    thinking: bool,
    api_key: str = "",
    num_ctx: int = 4096,
    keep_alive: int = -1,
    reasoning_effort: str | None = None,
) -> LLMProvider:
    if provider == "ollama":
        return OllamaLLMProvider(
            base_url=base_url, model=model, num_ctx=num_ctx,
            keep_alive=keep_alive, thinking=thinking, timeout=timeout,
        )
    if provider in REMOTE_LLM_PROVIDERS and not api_key:
        raise ValueError(f"{REMOTE_LLM_PROVIDERS[provider][1]} is required when provider={provider}")
    if provider in {"openai-compatible"} | (REMOTE_LLM_PROVIDERS.keys() - {"anthropic"}):
        return OpenAICompatibleLLMProvider(
            base_url=base_url, api_key=api_key, model=model,
            timeout=timeout, thinking=thinking, provider=provider,
            reasoning_effort=reasoning_effort,
        )
    if provider == "anthropic":
        from .anthropic_provider import AnthropicLLMProvider
        return AnthropicLLMProvider(base_url=base_url, api_key=api_key, model=model, timeout=timeout,
                                    reasoning_effort=reasoning_effort)
    raise ValueError(f"Unsupported LLM provider: {provider}")
