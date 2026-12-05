"""Run the agent-mode tools once against the real services (DB, BM25, embedding, Neo4j). No model call, free.

Unit tests replace the services with fakes. This checks what they cannot: the issue search, the current-article
lookup, the history archive for a date before the current wording, the delegated-article SQL and the graph
neighbours, the calculator with stored rates, the user-document search path, and the read of a named article of a
law the database does not hold (official law API at law.go.kr: free, needs LAW_API_KEY, one search and one text
fetch per law, only the law's name is sent), and the search and read of 법제처 interpretations through the same API
(the search keywords are sent). Each check records the tool's status, error code, time and what it returned; the
script exits 1 when a tool failed (error or timeout).

    python evaluation/agent_tool_check.py --output evaluation/runs/agent-tool-check/<name>

Start the services first (`ops/up.sh backend`; Neo4j when GRAPH_RAG_ENABLED). Reads only; writes nothing to the DB.
"""
import argparse
import asyncio
import json
import os
import sys
import time
from datetime import date
from pathlib import Path

os.environ.setdefault("LANGSMITH_TRACING", "false")
os.environ.setdefault("LANGCHAIN_TRACING_V2", "false")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

NO_USER = "00000000-0000-0000-0000-000000000000"   # a user with no documents: the search path runs, finds none

CHECKS = [
    # (name, tool, arguments, what a working tool shows)
    ("search_issue", "search_law", {"query": "1세대 1주택 양도소득세 비과세 요건", "law": "소득세법"},
     "ok, 공식 조문 1개 이상"),
    ("read_current", "read_article", {"law": "소득세법", "article": "제89조", "as_of": None}, "ok, official=true"),
    ("read_unit", "read_article", {"law": "소득세법", "article": "제89조 제1항 제3호", "as_of": None}, "ok, 그 호의 글"),
    ("read_covered_date", "read_article", {"law": "소득세법", "article": "제89조", "as_of": "2024-03-01"},
     "ok, 현행 문구가 그날도 적용"),
    ("read_archive_date", "read_article", {"law": "소득세법", "article": "제89조", "as_of": "2021-06-01"},
     "ok(versions, 보관소 문구) 또는 not_found/version_undetermined(확정 못 함)"),
    ("unknown_article", "read_article", {"law": "소득세법", "article": "제999조", "as_of": None},
     "not_found/article_not_found"),
    ("follow_delegation", "follow_references", {"evidence_id": "@read_current"},
     "ok, 시행령 위임 조문·그래프 이웃 후보"),
    ("calculate_gift", "calculate", {"tax": "gift", "facts": [
        {"field": "gift_amount", "value": "100000000", "quote": "1억원을 증여받았어"},
        {"field": "relation", "value": "직계존비속", "quote": "아버지에게"}]},
     "ok(세액) 또는 needs_input(빠진 사실 목록)"),
    # Laws the database does not hold, read from the official law API. They come before the document search:
    # once a user document has been searched, the session sends nothing outside.
    ("read_outside_law", "read_article", {"law": "질서위반행위규제법", "article": "제23조", "as_of": None},
     "ok, official=true, 국가법령정보에서 읽은 현행 문구"),
    ("read_outside_unit", "read_article", {"law": "근로기준법", "article": "제30조 제1항", "as_of": None}, "ok, 그 항의 글"),
    ("read_outside_before_all_versions", "read_article", {"law": "질서위반행위규제법", "article": "제23조", "as_of": "2001-01-01"},
     "not_found/version_undetermined(법 시행 전)"),
    ("read_unstored_tax_law", "read_article", {"law": "인지세법", "article": "제3조", "as_of": None},
     "ok(조문이 저장되지 않은 세법도 같은 길로 읽음)"),
    ("read_outside_unknown_law", "read_article", {"law": "가상행위규제법", "article": "제1조", "as_of": None},
     "not_found/outside_law_not_found"),
    ("read_outside_dated", "read_article", {"law": "질서위반행위규제법", "article": "제23조", "as_of": "2015-01-01"},
     "ok(versions), 그날 시행 중이던 시행본(국가법령정보 시행일 기준 조회)"),
    ("read_renumbered", "read_article", {"law": "국세기본법", "article": "제81조의10", "as_of": "2009-11-27"},
     "ok(versions), 그때는 비밀유지 조문이었고 지금은 다른 조문이라는 안내"),
    ("list_addenda", "read_addenda", {"law": "소득세법 시행령", "promulgation_no": None, "promulgated_on": None},
     "ok, 최근 부칙 목록(근거 아님)"),
    ("read_addendum", "read_addenda", {"law": "소득세법 시행령", "promulgation_no": "28293", "promulgated_on": None},
     "ok, official=true, 2017-09-19 부칙의 적용례"),
    ("search_tribunal", "search_interpretations", {"query": "부당해고 근로소득", "source": "조세심판원"}, "ok, 조세심판원 결정 후보"),
    ("read_tribunal", "read_interpretation", {"case_no": "@search_tribunal"}, "ok, 재결요지·주문·이유"),
    ("search_court", "search_interpretations", {"query": "소득세", "source": "판례"}, "ok, 본문이 제공되는 대법원 판례 후보"),
    ("read_court", "read_interpretation", {"case_no": "@search_court"}, "ok, 판시사항·판결요지"),
    # 법제처 interpretations through the official API: a search lists candidates, a read makes one evidence.
    ("search_interpretations", "search_interpretations", {"query": "1세대 1주택 비과세"}, "ok, 후보(사건번호·제목), 근거 아님"),
    ("read_listed_interpretation", "read_interpretation", {"case_no": "@search_interpretations"},
     "ok, 질의요지·회답·이유와 회신일 안내"),
    ("search_other_field", "search_interpretations", {"query": "건축협의 지방자치단체"}, "ok, 세법 밖 해석례 후보"),
    ("read_unstored_interpretation", "read_interpretation", {"case_no": "@search_other_field"},
     "ok, read_from=official_api(저장되지 않은 해석례)"),
    ("read_stored_interpretation", "read_interpretation", {"case_no": "10-0075"}, "ok, read_from=database"),
    ("read_unknown_interpretation", "read_interpretation", {"case_no": "99-9999"}, "not_found/case_not_found"),
    ("search_with_personal_data", "search_interpretations", {"query": "주민번호 9001011234567 근로소득"},
     "invalid_arguments/invalid_query(아무것도 보내지 않음)"),
    ("search_hidden_interpretation", "search_interpretations", {"query": "근로소득"},
     "ok, 평가가 숨긴 10-0075만 목록에서 빠짐(공식 검색에는 있음)"),
    ("read_hidden_interpretation", "read_interpretation", {"case_no": "10-0412"}, "not_found/case_not_found(평가가 숨김)"),
    ("documents_empty", "search_my_documents", {"query": "증여 계약서"}, "not_found"),
    ("search_interpretations_after_document", "search_interpretations", {"query": "근로소득 범위"},
     "not_found/outside_blocked"),
    ("read_outside_after_document", "read_article", {"law": "민법", "article": "제750조", "as_of": None},
     "not_found/outside_blocked(문서를 본 뒤에는 밖으로 나가지 않음)"),
]
QUESTION = "아버지에게 1억원을 증여받았어. 증여세 얼마야?"
# The limits on outside reads are per question. These checks start a group that stands for another question.
NEW_QUESTION = {"read_outside_dated", "list_addenda", "search_tribunal", "search_interpretations", "search_hidden_interpretation"}
# What an evaluation would hide while these checks run (hybrid_search_service.EXCLUDED_INTERPRETATIONS).
HIDDEN = {"search_hidden_interpretation": {"10-0075"}, "read_hidden_interpretation": {"10-0412"}}


def summary_of(result) -> dict:
    try:
        body = json.loads(result.content)
    except (json.JSONDecodeError, TypeError):
        return {"text": result.content[:300]}
    if "results" in body and body["results"] and "case_no" in body["results"][0]:
        return {"count": len(body["results"]), "cases": [f"{r['case_no']} {r.get('replied_on') or r.get('decided_on')} {r['title'][:50]}"
                                                         for r in body["results"]]}
    if "addenda" in body:
        return {"count": len(body["addenda"]), "addenda": [f"{a['promulgation_no']} {a['promulgated_on']}" for a in body["addenda"]][-6:]}
    if "results" in body:
        return {"count": len(body["results"]), "official": sum(r["official"] for r in body["results"]),
                "articles": [f"{r['law']} {r['article']}" for r in body["results"]]}
    if "versions" in body:
        return {"versions": [{"article": v["article"], "in_force_since": v["in_force_since"],
                              "in_force_until": v["in_force_until"], "official": v["official"]} for v in body["versions"]],
                "note": body.get("note"), "head": body["versions"][0]["text"][:120]}
    if "references" in body:
        return {"references": [f"{r['law']} {r['article']} ({r['relation'][:40]})" for r in body["references"]]}
    if "final_tax" in body:
        return {"final_tax": body["final_tax"], "as_of": body["as_of"], "cases": body.get("cases"),
                "rejected": body.get("rejected"), "open_facts": body.get("open_facts")}
    if "missing" in body:
        return {"missing": body["missing"], "accepted": body.get("accepted"), "rejected": body.get("rejected")}
    if "text" in body:
        return {"law": body.get("law") or body.get("applies"), "article": body.get("article") or body.get("case_no"),
                "replied_on": body.get("replied_on") or body.get("decided_on") or body.get("promulgated_on"),
                "official": body.get("official"), "chars": len(body["text"]),
                "in_force_since": body.get("in_force_since"), "note": body.get("note"), "head": body["text"][:120]}
    return {"keys": sorted(body)}


def listed_cases(result) -> list[str]:
    try:
        return [r["case_no"] for r in json.loads(result.content).get("results", []) if "case_no" in r]
    except (json.JSONDecodeError, TypeError, AttributeError):
        return []


async def hidden_exists(tool: str, arguments: dict, hidden: set) -> bool:
    from app.services.law import live_interpretations
    if tool == "search_interpretations":
        return bool({f.case_no for f in await live_interpretations.search(arguments["query"]) or []} & hidden)
    return await live_interpretations.stored(arguments["case_no"]) is not None


async def run_checks() -> list[dict]:
    from app.services.agent.session import AgentSession
    from app.services.agent.tools import run_tool
    from app.services.search.hybrid_search_service import EXCLUDED_INTERPRETATIONS
    session = AgentSession(user_id=NO_USER, query=QUESTION, today=date.today())
    ids, rows = {}, []
    for name, tool, arguments, expected in CHECKS:
        # "@check" takes the first evidence id, or the first listed case number, an earlier check returned.
        chained = next((key for key, value in arguments.items() if str(value).startswith("@")), None)
        if chained:
            source = ids.get(arguments[chained][1:])
            if not source:
                rows.append({"check": name, "tool": tool, "status": "skipped", "reason": "앞 단계가 근거를 주지 않음"})
                continue
            arguments = {chained: source[0]}
        if name in NEW_QUESTION:
            session.outside_laws.clear()
            session.interpretation_searches = session.interpretation_reads = 0
        started = time.monotonic()
        token = EXCLUDED_INTERPRETATIONS.set(frozenset(HIDDEN.get(name, ())))
        try:
            result = await run_tool(session, tool, arguments)
        finally:
            EXCLUDED_INTERPRETATIONS.reset(token)
        ids[name] = result.evidence_ids or listed_cases(result)
        rows.append({"check": name, "tool": tool, "arguments": arguments, "expected": expected,
                     "status": result.status, "error_code": result.error_code,
                     "seconds": round(time.monotonic() - started, 2), "result": summary_of(result)})
        if tool == "read_interpretation" and result.evidence_ids:
            source_id = session.records[result.evidence_ids[0]].source_id
            rows[-1]["result"]["read_from"] = "database" if source_id.isdigit() else "official_api"
        if name in HIDDEN:
            # The control: without the rule the case is there (in the official search, or in the database).
            rows[-1].update(hidden=sorted(HIDDEN[name]), hidden_exists=await hidden_exists(tool, arguments, HIDDEN[name]),
                            hidden_listed=bool(set(listed_cases(result)) & HIDDEN[name]))
        print(f"{name:20} {result.status:18} {result.error_code or '':24} {rows[-1]['seconds']}s", flush=True)
    return rows


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()

    async def go():
        import config
        from app.database import close_pool
        from app.services.embedding_service import close_http_client
        from app.services.graph.store import close_graph_reader
        from app.services.search.bm25_search_service import warm_bm25_index
        await warm_bm25_index()
        try:
            rows = await run_checks()
        finally:
            await close_http_client()
            await close_graph_reader()
            await close_pool()
        return {"generated_at": time.strftime("%Y-%m-%d %H:%M"), "graph_rag_enabled": config.GRAPH_RAG_ENABLED,
                "checks": rows}

    report = asyncio.run(go())
    args.output.mkdir(parents=True, exist_ok=True)
    (args.output / "report.json").write_text(json.dumps(report, ensure_ascii=False, indent=1), encoding="utf-8")
    failed = [r["check"] for r in report["checks"]
              if r["status"] in {"error", "timeout"} or r.get("hidden_listed") or r.get("hidden_exists") is False]
    print(json.dumps({"failed": failed, "report": str(args.output / "report.json")}, ensure_ascii=False))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
