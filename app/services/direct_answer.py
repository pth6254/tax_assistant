"""The chat's analysis answer written the way it was until 2026-09-27: one prompt, conclusion first.

Measured on the same 19 official-reply questions (CURRENT_STATUS, 2026-12-05) this agreed with the official
reply most often among the ways tried (5 of 19, 1 contrary), cost about a tenth of the claim workflow and took
about 8 seconds, while the claim workflow released no conclusion on the 5 questions it was measured on.

- search: the question itself over the official articles and the user's documents (hybrid_search, law filter ALL);
- answer: the 2026-09-27 prompt word for word (single_answer_prompt.txt) with the recent conversation;
- check: the articles and figures the answer names are compared with what was searched and reported in the
  verification panel. Nothing is withheld: an unsupported article or figure is shown as such, not removed.

Calculator, law-text and document lookups and the archive route keep their own paths (chat_service). The claim
workflow stays selectable with CHAT_ANSWER_MODE=verified.
"""
import logging
from pathlib import Path
from types import SimpleNamespace

from config import MEMORY_TURNS
from app.services.evidence import EvidenceContext, is_official, record_from_result

logger = logging.getLogger(__name__)

PROMPT_FILE = Path(__file__).resolve().parent / "single_answer_prompt.txt"
EMPTY = "관련 문서를 찾지 못했습니다."


def format_context(records) -> str:
    """The 2026-09-27 layout of search results, from evidence records."""
    if not records:
        return EMPTY
    return "\n\n---\n\n".join(
        f"[출처: {r.source}{' | ' + r.location if r.location else ''} | {r.law_name} | 📌 {r.category or r.origin}]\n"
        + (f"[관계 검색 보조 근거: {r.graph_evidence}; 질문의 법적 적용 여부는 별도 판단]\n" if r.graph_evidence else "")
        + r.text
        for r in records)


async def search_context(query: str, user_id: str, search) -> EvidenceContext:
    """The question searched once, as the 2026-09-27 chat did after its classification step."""
    results = await search([query], "ALL", user_id=user_id, original_query=query)
    records = [record_from_result(r) for r in results]
    return EvidenceContext(format_context(records), records)


def messages(query: str, context: EvidenceContext, history=()) -> list[dict]:
    turns = [{"role": m["role"], "content": str(m.get("content", ""))}
             for m in list(history)[-MEMORY_TURNS * 2:] if m.get("role") in {"user", "assistant"}]
    return [{"role": "system", "content": PROMPT_FILE.read_text(encoding="utf-8")}, *turns,
            {"role": "user", "content": f"[검색된 세무 법령 자료]\n{format_context(context.records)}\n\n[사용자 질문]\n{query}"}]


def check(answer: str, context: EvidenceContext, query: str) -> dict:
    """Which named articles and figures the searched texts do not contain. Reported, never enforced."""
    from app.services.claim_checks import unmatched_references
    from app.services.legal_figures import unsupported_figures
    official = [r for r in context.records if is_official(r)]
    references = unmatched_references(SimpleNamespace(text=answer), SimpleNamespace(records=official), query)
    figures = unsupported_figures(answer, "\n".join(r.text for r in context.records), query)
    return {"references_not_in_evidence": list(dict.fromkeys(references)), "figures_not_in_evidence": figures}


def verification(found: dict, context: EvidenceContext) -> dict:
    """The panel's report: what was searched, and what the answer names that the search did not hold."""
    problems = []
    if found["references_not_in_evidence"]:
        problems.append("검색 자료에 없는 조문 언급: " + ", ".join(found["references_not_in_evidence"][:6]))
    if found["figures_not_in_evidence"]:
        problems.append("검색 자료에 없는 수치: " + ", ".join(found["figures_not_in_evidence"][:6]))
    note = ("검색된 자료를 바탕으로 모델이 작성한 답변입니다. 답변 내용을 단계별로 검증해 걸러내지 않았으므로, "
            "아래 원문과 적용 시점을 확인해 주세요." + (" " + " / ".join(problems) if problems else ""))
    return {"schema_version": "2.0", "status": "limited",
            "checks": {"citation": "failed" if found["references_not_in_evidence"] else "checked",
                       "calculation": "not_applicable", "legal_application": "not_assessed"},
            "citations": [dict(evidence_id=r.id, law_name=r.law_name, reference=r.reference, label=r.category or r.origin,
                               origin=r.origin, version_id=r.version_id, effective_from=r.effective_from,
                               in_force_since=r.in_force_since, content_hash=r.content_hash, text=r.text,
                               source=r.source, location=r.location) for r in context.records],
            "answer_mode": "direct", "unsupported": found, "note": note}


async def answer(query: str, context: EvidenceContext, history=(), *, write=None) -> tuple[str, dict]:
    """One answer over the context, and its report. A failed model call raises, like the claim workflow's."""
    if write is None:
        from app.services.llm_client import call_llm

        async def write(prompt):
            return await call_llm(prompt, temperature=0.3, purpose="answer")
    text = (await write(messages(query, context, history)) or "").strip()
    found = check(text, context, query)
    logger.info("[DIRECT] records=%d chars=%d unsupported_refs=%d unsupported_figures=%d", len(context.records), len(text),
                len(found["references_not_in_evidence"]), len(found["figures_not_in_evidence"]))
    return text, verification(found, context)
