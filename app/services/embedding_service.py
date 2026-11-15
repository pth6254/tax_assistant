"""Embedding client facade: one provider from the EMBEDDING_* settings (local Ollama by default)."""
from app.services.inference.embedding import create_embedding_provider
from config import (
    EMBED_DIM,
    EMBEDDING_BASE_URL,
    EMBEDDING_MODEL,
    EMBEDDING_PROVIDER,
    EMBEDDING_TIMEOUT_SEC,
)

_providers = {}


def _provider(provider: str, base_url: str, model: str):
    key = (provider, base_url, model)
    if key not in _providers:
        _providers[key] = create_embedding_provider(
            provider, base_url, model, EMBEDDING_TIMEOUT_SEC
        )
    return _providers[key]


def get_embedding_provider():
    return _provider(EMBEDDING_PROVIDER, EMBEDDING_BASE_URL, EMBEDDING_MODEL)


def _validate(vectors: list[list[float]], expected_count: int) -> list[list[float]]:
    if len(vectors) != expected_count:
        raise ValueError(f"Embedding count mismatch: expected {expected_count}, got {len(vectors)}")
    for vector in vectors:
        if len(vector) != EMBED_DIM:
            raise ValueError(f"Embedding dimension mismatch: expected {EMBED_DIM}, got {len(vector)}")
    return vectors


async def embed_texts(texts: list[str]) -> list[list[float]]:
    if not texts:
        return []
    return _validate(await get_embedding_provider().embed(texts), len(texts))


async def close_http_client() -> None:
    providers = list(_providers.values())
    _providers.clear()
    for provider in providers:
        await provider.close()
