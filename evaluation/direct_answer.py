"""The single-prompt answer the chat gave until 2026-09-27, kept only to compare it with today's answers.

Until commit 7019d9f the chat searched once, put the results into one prompt that fixed the answer's form
("## 1. 💡 결론" first) and showed whatever the model wrote; nothing in the answer was checked. Since 65ef64b
(2026-09-28) an answer is a set of claims and only those that pass the code checks and the Judge are shown.
This module reproduces the old way on today's data so both can be scored on the same questions:

- the prompt is the old `_COMBINED_PROMPT`, word for word (datasets/single_answer_prompt_20260927.txt, written
  from `git show 7019d9f:app/services/chat_service.py`);
- the search results are laid out as the old `format_hybrid_context` did;
- one model call writes the answer (the service's `answer` task, temperature 0.3 as then).

What it does not reproduce: the old query-classification call (the question itself is the search query and the
law filter is ALL), the web search, and the old citation footer. The search is today's, so a difference in the
scores comes from how the answer is written and released, not from what was retrieved then.

Not used by the service. `gold_eval.py --mode direct` calls `observe`.
"""
import time
from pathlib import Path

PROMPT_FILE = Path(__file__).resolve().parent / "datasets" / "single_answer_prompt_20260927.txt"
NO_USER = "00000000-0000-0000-0000-000000000000"


def format_context(results) -> str:
    """The old chat's layout of search results (hybrid_search_service.format_hybrid_context at 7019d9f)."""
    if not results:
        return "관련 문서를 찾지 못했습니다."
    return "\n\n---\n\n".join(
        f"[출처: {r.source}{' | ' + r.document_location if r.document_location else ''} | {r.law_name} | "
        f"📌 {r.category} ({r.source_type})]\n"
        + (f"[관계 검색 보조 근거: {r.graph_evidence}; 질문의 법적 적용 여부는 별도 판단]\n" if r.graph_evidence else "")
        + f"{r.content}"
        for r in results)


def messages(question: str, context: str) -> list[dict]:
    return [{"role": "system", "content": PROMPT_FILE.read_text(encoding="utf-8")},
            {"role": "user", "content": f"[검색된 세무 법령 자료]\n{context}\n\n[사용자 질문]\n{question}"}]


async def observe(question: str, *, search=None, generate=None) -> dict:
    """One unchecked answer in the shape gold_eval.record reads. Never raises: a failure is an empty answer."""
    if search is None:
        from app.services.search.hybrid_search_service import hybrid_search as search
    if generate is None:
        from app.services.llm_client import call_llm

        async def generate(prompt):
            return await call_llm(prompt, temperature=0.3, purpose="answer")
    start = time.perf_counter()
    try:
        results = await search([question], "ALL", user_id=NO_USER, original_query=question)
        answer = await generate(messages(question, format_context(results)))
    except Exception as exc:
        return {"answer": "", "verification": {"status": "withheld"}, "error": type(exc).__name__, "direct": True,
                "contexts": [], "elapsed_seconds": time.perf_counter() - start}
    from app.services.evidence import record_from_result
    return {"answer": answer or "", "verification": {"status": "unchecked"}, "error": None, "direct": True,
            "contexts": [{"records": [{**record_from_result(r).model_dump(mode="json"), "law_name": r.law_name,
                                          "reference": r.article_no} for r in results]}],
            "elapsed_seconds": time.perf_counter() - start}
