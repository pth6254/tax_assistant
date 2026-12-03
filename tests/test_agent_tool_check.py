"""The PC check script for the agent tools runs its checks in order and summarises each result (tools faked)."""
import json

from app.services.agent import tools
from app.services.agent.tools import ToolResult
from evaluation import agent_tool_check as check


async def test_checks_run_in_order_and_chain_the_evidence_id(monkeypatch):
    seen = []

    async def run_tool(session, name, arguments):
        seen.append((name, arguments))
        if name == "read_article" and arguments["article"] == "제89조" and arguments["as_of"] is None:
            return ToolResult("ok", json.dumps({"evidence_id": "E1", "article": "제89조", "official": True,
                                                "text": "본문", "in_force_since": "2022-01-01"}), evidence_ids=["E1"])
        if name == "follow_references":
            return ToolResult("ok", json.dumps({"references": [{"law": "소득세법 시행령", "article": "제154조",
                                                                "relation": "위임"}]}))
        if name == "calculate":
            return ToolResult("needs_input", json.dumps({"missing": ["받는 사람 나이"], "accepted": {}, "rejected": []}))
        return ToolResult("not_found", "없음")
    monkeypatch.setattr(tools, "run_tool", run_tool)
    rows = await check.run_checks()
    assert [r["check"] for r in rows] == [c[0] for c in check.CHECKS]
    follow = next(r for r in rows if r["check"] == "follow_delegation")
    assert follow["arguments"] == {"evidence_id": "E1"} and "제154조" in follow["result"]["references"][0]
    assert next(r for r in rows if r["check"] == "calculate_gift")["result"]["missing"] == ["받는 사람 나이"]
    assert next(r for r in rows if r["check"] == "read_current")["result"]["official"] is True


async def test_a_missing_seed_skips_the_reference_check(monkeypatch):
    async def run_tool(session, name, arguments):
        return ToolResult("error", "실패", "tool_failed")
    monkeypatch.setattr(tools, "run_tool", run_tool)
    rows = await check.run_checks()
    assert next(r for r in rows if r["check"] == "follow_delegation")["status"] == "skipped"
