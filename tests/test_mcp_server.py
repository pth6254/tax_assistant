"""The MCP server through a real MCP client in memory: tool list, calls, errors and the HTTP token guard.

Services are faked as in the agent tool tests: no database, no model, no official API.
"""
import json
from unittest.mock import AsyncMock

import pytest
from mcp import Client

from app import mcp_server
from app.services.agent import tools
from app.services.law import api_service, live_interpretations
from tests.test_agent_tools import (OUTSIDE_LAW, REPLY_DETAIL, REPLY_HIT, detail, knows, official_replies, search_row,
                                    official_api)  # noqa: F401  (official_api is the autouse fixture of those tests)


@pytest.fixture(autouse=True)
def no_warm_up(monkeypatch):
    async def nothing():
        return None
    from app.services.search import bm25_search_service
    monkeypatch.setattr(bm25_search_service, "warm_bm25_index", nothing)
    monkeypatch.setattr(mcp_server, "_warming", None)


@pytest.fixture(autouse=True)
def stored_laws(official_api):
    return official_api


def payload(result):
    assert not result.is_error, result.content[0].text
    return result.structured_content if "status" in (result.structured_content or {}) else json.loads(result.content[0].text)


async def test_the_read_only_tools_are_listed_with_their_schema_and_hints():
    async with Client(mcp_server.server) as client:
        listed = {t.name: t for t in (await client.list_tools()).tools}
    assert set(listed) == {"search_law", "read_article", "read_addenda", "follow_references", "search_interpretations",
                           "read_interpretation"}
    assert all(t.annotations.read_only_hint for t in listed.values())
    assert listed["read_article"].annotations.open_world_hint and not listed["search_law"].annotations.open_world_hint
    schema = listed["read_article"].input_schema
    assert schema["required"] == ["law", "article"] and "as_of" in schema["properties"]
    assert "calculate" not in listed and "search_my_documents" not in listed   # need the user's own words or identity


async def test_reading_an_article_returns_the_official_text_with_its_dates(monkeypatch):
    monkeypatch.setattr(tools.lookup_service, "get_law_article", AsyncMock(return_value=detail()))
    async with Client(mcp_server.server) as client:
        result = payload(await client.call_tool("read_article", {"law": "소득세법", "article": "제89조"}))
    assert result["status"] == "ok" and result["official"] and result["law"] == "소득세법"
    assert result["effective_from"] == "2026-01-01" and "파산선고에 의한 처분" in result["text"]


async def test_a_call_the_client_must_fix_comes_back_as_a_tool_error(monkeypatch):
    monkeypatch.setattr(tools.lookup_service, "get_law_article", AsyncMock(return_value=detail()))
    async with Client(mcp_server.server) as client:
        bad = await client.call_tool("read_article", {"law": "소득세법", "article": "89"})
        future = await client.call_tool("read_article", {"law": "소득세법", "article": "제89조", "as_of": "2999-01-01"})
    assert bad.is_error and "[invalid_reference]" in bad.content[0].text and "제89조" in bad.content[0].text
    assert future.is_error and "[invalid_date]" in future.content[0].text


async def test_follow_references_works_without_a_ledger_between_calls(monkeypatch):
    monkeypatch.setattr(tools.lookup_service, "get_law_article", AsyncMock(return_value=detail()))
    monkeypatch.setattr(tools, "_delegated", AsyncMock(return_value=[{"law": "소득세법 시행령", "article": "제154조",
                                                                       "title": "1세대1주택의 범위", "relation": "위임"}]))
    from app.services.graph import store
    monkeypatch.setattr(store, "neighbors", AsyncMock(return_value=[]))
    async with Client(mcp_server.server) as client:
        result = payload(await client.call_tool("follow_references", {"law": "소득세법", "article": "제89조"}))
    assert result["references"][0]["article"] == "제154조"


async def test_an_interpretation_listed_in_one_call_is_read_in_another_by_its_id(monkeypatch):
    search, detail_call = official_replies(monkeypatch)
    async with Client(mcp_server.server) as client:
        found = payload(await client.call_tool("search_interpretations", {"query": "근로소득 가상수당"}))
        row = found["results"][0]
        assert (row["case_no"], row["id"], row["source"]) == ("19-0263", "327163", "법제처해석례")
        read = payload(await client.call_tool("read_interpretation", {"case_no": row["case_no"], "id": row["id"]}))
        missing = await client.call_tool("read_interpretation", {"case_no": "55-5555"})
    assert read["official"] and read["replied_on"] == "2019-09-06" and "근로소득에 해당합니다" in read["text"]
    assert detail_call.call_args.args == ("327163",)
    assert not missing.is_error and payload(missing)["error_code"] == "case_not_found"


async def test_the_http_transport_refuses_a_request_without_the_token():
    sent = []

    async def app(scope, receive, send):
        sent.append("reached")
    guarded = mcp_server._bearer_guard(app, "t" * 32)

    async def run(headers):
        replies = []

        async def send(message):
            replies.append(message)
        await guarded({"type": "http", "headers": headers}, None, send)
        return replies
    refused = await run([(b"authorization", b"Bearer wrong")])
    assert refused[0]["status"] == 401 and not sent
    await run([(b"authorization", b"Bearer " + b"t" * 32)])
    assert sent == ["reached"]
    with pytest.raises(SystemExit):
        mcp_server.main(["--http"])   # no MCP_TOKEN set


def test_no_log_line_carries_the_law_api_key(caplog):
    import logging

    from app.core.log_redaction import RedactSecrets, redact
    assert redact("GET https://www.law.go.kr/DRF/lawService.do?OC=secretkey123&target=law") == \
        "GET https://www.law.go.kr/DRF/lawService.do?OC=[REDACTED]&target=law"
    record = logging.LogRecord("httpx", logging.INFO, __file__, 1, 'HTTP Request: GET %s "%s"',
                               ("https://x/?serviceKey=abc&OC=def", "HTTP/1.1 200 OK"), None)
    assert RedactSecrets().filter(record) and record.getMessage() == 'HTTP Request: GET https://x/?serviceKey=[REDACTED]&OC=[REDACTED] "HTTP/1.1 200 OK"'
