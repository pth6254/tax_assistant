"""The chat's default analysis answer: the question searched once, one conclusion-first answer, checks shown only."""
import hashlib
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest

from app.schemas.law import HybridSearchResult
from app.services import chat_service, direct_answer
from app.services.tools import planner

ARTICLE = "제89조(비과세 양도소득) ① 다음 각 호의 소득에 대해서는 양도소득에 대한 소득세를 과세하지 아니한다.\n1. 파산선고에 의한 처분으로 발생하는 소득"
QUESTION = "파산선고로 처분한 주택의 양도소득도 소득세가 과세되나요?"
ANSWER = "## 1. 💡 결론\n과세하지 않습니다. 소득세법 제89조는 파산선고에 의한 처분으로 발생하는 소득을 비과세로 정합니다."


def row(text=ARTICLE):
    return HybridSearchResult(content=f"제89조\n{text}", source="https://www.law.go.kr/", law_name="소득세법", category="법률",
                              source_type="law", similarity_score=0.8, priority=0, article_no="제89조",
                              origin_kind="official_law", source_id="17", effective_date="2026-01-01",
                              in_force_since="2022-01-01", content_hash=hashlib.sha256(text.encode()).hexdigest(),
                              original_text=text)


@pytest.fixture
def chat(monkeypatch):
    """The chat in its default mode with no tool chosen, a fake search and a fake writer."""
    monkeypatch.setattr(chat_service.config, "CHAT_ANSWER_MODE", "direct")
    monkeypatch.setattr(planner, "select_tool", AsyncMock(return_value=("none", {})))
    search = AsyncMock(return_value=[row()])
    monkeypatch.setattr(chat_service, "hybrid_search", search)
    prepare = AsyncMock(side_effect=AssertionError("the claim workflow is not used in direct mode"))
    monkeypatch.setattr(chat_service, "prepare_context", prepare)
    history = [{"role": "user", "content": "양도소득세가 궁금해"}, {"role": "assistant", "content": "무엇이 궁금하신가요?"}]
    monkeypatch.setattr(chat_service, "_fetch_history", AsyncMock(return_value=history))
    save = AsyncMock()
    monkeypatch.setattr(chat_service, "_save_history", save)
    prompts = []

    async def call_llm(messages, temperature=0.3, max_tokens=-1, *, purpose="answer"):
        prompts.append((messages, purpose, temperature))
        return written["text"]
    written = {"text": ANSWER}
    from app.services import llm_client
    monkeypatch.setattr(llm_client, "call_llm", call_llm)
    return {"search": search, "save": save, "prompts": prompts, "written": written}


async def test_an_analysis_question_gets_one_conclusion_first_answer_over_the_search(chat):
    answer, _ = await chat_service.process_chat(QUESTION, str(uuid4()), str(uuid4()))
    assert answer == ANSWER
    queries, law_filter = chat["search"].call_args.args
    assert queries == [QUESTION] and law_filter == "ALL" and chat["search"].call_args.kwargs["original_query"] == QUESTION
    (messages, purpose, temperature), = chat["prompts"]
    assert purpose == "answer" and temperature == 0.3
    assert messages[0]["content"] == direct_answer.PROMPT_FILE.read_text(encoding="utf-8") and "## 1. 💡 결론" in messages[0]["content"]
    assert [m["role"] for m in messages] == ["system", "user", "assistant", "user"]   # the recent conversation comes along
    assert messages[-1]["content"].startswith("[검색된 세무 법령 자료]\n[출처: https://www.law.go.kr/ | 소득세법 | 📌 법률]")
    assert ARTICLE in messages[-1]["content"] and messages[-1]["content"].endswith("[사용자 질문]\n" + QUESTION)
    report = chat["save"].call_args.kwargs["verification"]
    assert report["status"] == "limited" and report["answer_mode"] == "direct" and report["checks"]["citation"] == "checked"
    assert report["citations"][0]["law_name"] == "소득세법" and report["citations"][0]["text"] == f"제89조\n{ARTICLE}"
    assert report["unsupported"] == {"references_not_in_evidence": [], "figures_not_in_evidence": []}


async def test_what_the_search_did_not_hold_is_shown_and_nothing_is_withheld(chat):
    chat["written"]["text"] = ANSWER + " 「관세법」 제240조의2에 따라 세액은 1,000,000원 줄어듭니다."
    events = []
    stream = chat_service.stream_chat_response(QUESTION, str(uuid4()), str(uuid4()))
    async for event in stream:
        events.append(event)
    chunk = next(e for e in events if e["type"] == "chunk")
    report = next(e for e in events if e["type"] == "verification")["data"]
    assert chunk["text"] == chat["written"]["text"]   # shown as written
    assert report["checks"]["citation"] == "failed" and report["unsupported"]["figures_not_in_evidence"] == ["1,000,000원"]
    assert "제240조의2" in "".join(report["unsupported"]["references_not_in_evidence"])
    assert "검색 자료에 없는 수치: 1,000,000원" in report["note"] and "걸러내지 않았으므로" in report["note"]


async def test_calculators_lookups_and_the_verified_mode_keep_their_own_paths(chat, monkeypatch):
    from app.services.evidence import context_from_records
    # A tool's exact lookup is not rewritten by the model.
    lookup = planner.ToolRun("law_lookup", "ok", context_from_records([]))
    monkeypatch.setattr(chat_service, "run_tools_for_query", AsyncMock(return_value=lookup))
    await chat_service.process_chat("소득세법 제89조 원문 보여줘", str(uuid4()), str(uuid4()))
    assert chat["prompts"] == []
    # CHAT_ANSWER_MODE=verified sends analysis to the claim workflow again.
    monkeypatch.setattr(chat_service, "run_tools_for_query", AsyncMock(return_value=None))
    monkeypatch.setattr(chat_service.config, "CHAT_ANSWER_MODE", "verified")
    verified = context_from_records([])
    monkeypatch.setattr(chat_service, "prepare_context", AsyncMock(return_value=verified))
    monkeypatch.setattr(chat_service, "_answer_evidence_context", AsyncMock(return_value=("검증된 답변", {"status": "checked"})))
    answer, _ = await chat_service.process_chat(QUESTION, str(uuid4()), str(uuid4()))
    assert answer == "검증된 답변" and chat["prompts"] == []


async def test_a_failed_model_call_is_not_turned_into_an_answer(chat, monkeypatch):
    from app.services import llm_client

    async def broken(*args, **kwargs):
        raise RuntimeError("provider down")
    monkeypatch.setattr(llm_client, "call_llm", broken)
    with pytest.raises(RuntimeError):
        await chat_service.process_chat(QUESTION, str(uuid4()), str(uuid4()))
    chat["save"].assert_not_called()


def test_the_layout_and_an_empty_search():
    context = direct_answer.EvidenceContext("", ())
    assert direct_answer.format_context(()) == direct_answer.EMPTY
    assert direct_answer.messages("질문", context)[-1]["content"] == f"[검색된 세무 법령 자료]\n{direct_answer.EMPTY}\n\n[사용자 질문]\n질문"
