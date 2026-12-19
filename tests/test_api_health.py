"""Health endpoint tests."""
from contextlib import asynccontextmanager
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import httpx
import pytest



def test_liveness_does_not_require_dependencies(client):
    response = client.get("/api/health/live")
    assert response.status_code == 200
    assert response.json() == {"status": "alive"}


def test_readiness_returns_database_and_revision(client, mock_pool):
    _, conn = mock_pool
    conn.fetchval.side_effect = ["PostgreSQL 17.0 on x86_64", "20260719_0001"]

    response = client.get("/api/health/ready")

    assert response.status_code == 200
    assert response.json()["status"] == "ready"
    assert response.json()["database"]["alembic_revision"] == "20260719_0001"
    conn.fetchval.side_effect = None


def test_readiness_returns_503_when_database_fails(client, mock_pool):
    _, conn = mock_pool
    conn.fetchval.side_effect = RuntimeError("database unavailable")

    response = client.get("/api/health/ready")

    assert response.status_code == 503
    assert response.json()["status"] == "not_ready"
    conn.fetchval.side_effect = None


def test_dependencies_reports_embedding_degradation_without_503(client, mock_pool):
    _, conn = mock_pool
    conn.fetchval.side_effect = ["PostgreSQL 17.0 on x86_64", "20260719_0001"]
    embedding = {
        "status": "unreachable",
        "provider": "openai-compatible",
        "connected": False,
        "model": "Qwen/Qwen3-Embedding-4B",
    }
    llm = {"status": "ok"}

    with (
        patch("app.routers.health._embedding_status", AsyncMock(return_value=embedding)),
        patch("app.routers.health._llm_status", AsyncMock(return_value=llm)),
        patch("app.routers.health._graph_status", AsyncMock(return_value={"status": "ok", "connected": True})),
    ):
        response = client.get("/api/health/dependencies")

    assert response.status_code == 200
    assert response.json()["status"] == "degraded"
    assert response.json()["embedding"]["connected"] is False
    conn.fetchval.side_effect = None


def test_dependencies_reports_routing_model_degradation(client, mock_pool, monkeypatch):
    from app.routers import health
    _, conn = mock_pool
    conn.fetchval.side_effect = ["PostgreSQL 17.0 on x86_64", "20260719_0001"]
    settings = health.LLM_TASK_SETTINGS.copy()
    settings["tool_selection"] = replace(settings["tool_selection"], model="openai/gpt-5-nano")
    monkeypatch.setattr(health, "LLM_TASK_SETTINGS", settings)
    with (
        patch("app.routers.health._embedding_status", AsyncMock(return_value={"status": "ok"})),
        patch("app.routers.health._llm_status", AsyncMock(side_effect=[
            {"status": "ok", "model": "openai/gpt-6-luna"},
            {"status": "model_missing", "model": "openai/gpt-5-nano"},
        ])),
        patch("app.routers.health._graph_status", AsyncMock(return_value={"status": "ok", "connected": True})),
    ):
        response = client.get("/api/health/dependencies")
    assert response.status_code == 200
    assert response.json()["status"] == "degraded"
    assert response.json()["routing_llm"]["status"] == "model_missing"
    conn.fetchval.side_effect = None


def test_dependencies_reports_graph_degradation_without_marking_core_unready(client, mock_pool):
    _, conn = mock_pool
    conn.fetchval.side_effect = ["PostgreSQL 17.0 on x86_64", "20260719_0001"]
    with (
        patch("app.routers.health._embedding_status", AsyncMock(return_value={"status": "ok"})),
        patch("app.routers.health._llm_status", AsyncMock(return_value={"status": "ok"})),
        patch("app.routers.health._graph_status", AsyncMock(return_value={"status": "unreachable", "connected": False})),
    ):
        response = client.get("/api/health/dependencies")
    assert response.status_code == 200
    assert response.json()["status"] == "degraded"
    assert response.json()["graph"] == {"status": "unreachable", "connected": False}
    conn.fetchval.side_effect = None


@pytest.mark.asyncio
async def test_graph_dependency_checks_neo4j_connectivity(monkeypatch):
    from app.routers import health

    monkeypatch.setattr(health.config, "GRAPH_RAG_ENABLED", True)
    verify = AsyncMock()

    @asynccontextmanager
    async def connected():
        yield SimpleNamespace(verify_connectivity=verify)

    monkeypatch.setattr(health, "graph_connect", connected)
    assert await health._graph_status() == {"status": "ok", "connected": True}
    verify.assert_awaited_once()

    @asynccontextmanager
    async def disconnected():
        raise ConnectionError("Neo4j unavailable")
        yield

    monkeypatch.setattr(health, "graph_connect", disconnected)
    assert await health._graph_status() == {"status": "unreachable", "connected": False}


@pytest.mark.asyncio
async def test_openrouter_without_key_reports_configuration_missing(monkeypatch):
    from app.routers import health
    monkeypatch.setattr(health, "LLM_PROVIDER", "openrouter")
    monkeypatch.setattr(health, "CHAT_MODEL", "openrouter/free")
    monkeypatch.setitem(health.PROVIDER_API_KEYS, "openrouter", "")
    result = await health._llm_status()
    assert result["status"] == "configuration_missing"
    assert result["connected"] is False
    assert result["device"] == "remote"


@pytest.mark.asyncio
@pytest.mark.parametrize('status,expected', [(200, 'ok'), (404, 'model_missing')])
async def test_openrouter_health_checks_one_model_without_downloading_catalog(monkeypatch, status, expected):
    from app.routers import health
    actual_client = httpx.AsyncClient
    def respond(request):
        assert request.url.path == '/api/v1/model/openai/gpt-6-luna'
        return httpx.Response(status, json={'data': {'id': 'openai/gpt-6-luna'}})
    monkeypatch.setattr(health.httpx, 'AsyncClient',
                        lambda **options: actual_client(transport=httpx.MockTransport(respond), **options))
    result = await health._llm_status('openrouter', 'openai/gpt-6-luna',
                                      'https://openrouter.ai/api/v1', 'test-key')
    assert result['status'] == expected
