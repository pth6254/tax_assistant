"""법제처 interpretations searched and read from the official law API (API and database faked)."""
import hashlib
from unittest.mock import AsyncMock

import pytest

from app.services.law import api_service, live_interpretations as live

TITLE = "민원인 - 가상수당이 근로소득에 해당하는지 여부(「소득세법」 제20조 등 관련)"


def hit(case_no="19-0263", case_id="327163", title=TITLE, day="2019.09.06"):
    return {"case_id": case_id, "title": title, "case_no": case_no, "request_agency": "민원인",
            "response_agency": "법제처", "decision_date": day}


DETAIL = {"case_id": "327163", "title": TITLE, "case_no": "19-0263", "decision_date": "20190906",
          "response_agency": "법제처", "request_agency": "민원인", "question": "가상수당이 근로소득에 해당하는지?",
          "answer": "이 사안의 가상수당은 근로소득에 해당합니다.", "reasoning": "근로의 대가로 받는 급여이기 때문입니다."}


@pytest.fixture(autouse=True)
def official_api(monkeypatch):
    live._cache.clear()
    search = AsyncMock(return_value=[hit()])
    detail = AsyncMock(return_value=dict(DETAIL))
    monkeypatch.setattr(api_service, "search_expc", search)
    monkeypatch.setattr(api_service, "get_expc_detail", detail)
    return search, detail


def test_only_short_legal_keywords_may_be_sent():
    assert all(live.sendable(q) for q in ["근로소득 부당해고 임금", "1세대 1주택 비과세", "「소득세법」 제20조 근로소득", "VAT 면세"])
    refused = ["", "가", "주민번호 900101 근로소득", "010-1234-5678", "hong@example.com 근로소득", "근로소득?", "가" * 61,
               "사업자번호 1234567890"]
    assert not any(live.sendable(q) for q in refused)


async def test_titles_are_searched_first_and_the_text_only_when_titles_give_few(official_api):
    search, _ = official_api
    search.side_effect = [[hit()], [hit(), hit("17-0598", "300001", "민원인 - 맞춤형복지비", "2018.02.21"),
                                    {"case_id": "", "case_no": "17-0001"}, hit("법제처-1", "9")]]
    found = await live.search("근로소득 수당")
    assert [(f.case_no, f.case_id, f.replied_on, f.agency) for f in found] == [
        ("19-0263", "327163", "2019-09-06", "법제처"), ("17-0598", "300001", "2018-02-21", "법제처")]
    assert [c.kwargs.get("body", False) for c in search.call_args_list] == [False, True]
    search.reset_mock(side_effect=True)
    search.return_value = [hit(f"20-{n:04d}", str(n)) for n in range(12)]
    assert len(await live.search("근로소득")) == live.MAX_RESULTS and search.await_count == 1   # titles were enough
    assert await live.search("주민번호 9001011234567") == [] and search.await_count == 1         # refused, nothing sent
    search.side_effect = RuntimeError("503")
    assert await live.search("근로소득") is None


async def test_a_reply_is_read_in_the_shape_the_ingestion_stores(official_api):
    _, detail = official_api
    listed = (await live.search("가상수당"))[0]
    reply = await live.read(listed)
    assert reply.text == ("[질의요지]\n가상수당이 근로소득에 해당하는지?\n\n[회답]\n이 사안의 가상수당은 근로소득에 해당합니다.\n\n"
                          "[이유]\n근로의 대가로 받는 급여이기 때문입니다.")
    assert (reply.case_no, reply.law_name, reply.replied_on) == ("19-0263", "소득세법", "20190906")
    assert reply.source_url == "https://www.law.go.kr/expcInfoP.do?expcSeq=327163" and reply.source_id == "expcapi:327163"
    assert reply.content_hash == hashlib.sha256(reply.text.encode()).hexdigest()
    assert await live.read(listed) is reply and detail.await_count == 1   # read once


async def test_a_reply_that_cannot_be_read_or_is_another_case_is_not_evidence(official_api):
    _, detail = official_api
    listed = (await live.search("가상수당"))[0]
    detail.return_value = {**DETAIL, "case_no": "19-9999"}
    assert await live.read(listed) is None
    detail.return_value = {**DETAIL, "question": "", "answer": "", "reasoning": ""}
    assert await live.read(listed) is None
    detail.side_effect = TimeoutError()
    assert await live.read(listed) is None
    detail.side_effect, detail.return_value = None, dict(DETAIL)
    assert (await live.read(listed)).case_no == "19-0263"   # a failure is not remembered


async def test_a_collected_reply_is_read_from_the_database(monkeypatch):
    row = {"id": 4321, "content_hash": "h", "law_name": "소득세법", "article_no": "10-0075", "article_title": "제목",
           "article_text": "[질의요지]\n질문\n\n[회답]\n답", "effective_date": "20100423", "source_url": "https://www.law.go.kr/x"}

    class Pool:
        def __init__(self, found):
            self.found, self.asked = found, []

        def acquire(self):
            return self

        async def __aenter__(self):
            return self

        async def __aexit__(self, *exc):
            return False

        async def fetchrow(self, sql, case_no):
            self.asked.append(("법령해석례" in sql, case_no))
            return self.found

    pool = Pool(row)
    monkeypatch.setattr(live, "get_pool", AsyncMock(return_value=pool))
    reply = await live.stored("10-0075")
    assert (reply.case_no, reply.source_id, reply.replied_on, reply.content_hash) == ("10-0075", "4321", "20100423", "h")
    assert pool.asked == [(True, "10-0075")]
    monkeypatch.setattr(live, "get_pool", AsyncMock(return_value=Pool(None)))
    assert await live.stored("99-0001") is None


async def test_a_query_that_finds_nothing_is_tried_again_with_fewer_words(official_api):
    search, _ = official_api
    assert live.narrowed("비사업용 토지 임야 보호구역 양도") == ["비사업용 토지 임야 보호구역 양도", "비사업용 토지 임야", "비사업용 토지"]
    assert live.narrowed("근로소득 부당해고") == ["근로소득 부당해고"] and live.narrowed("가 나 다") == ["가 나 다", "가 나"]
    asked = []

    async def answer(query, display=20, body=False):
        asked.append((query, body))
        return [hit()] if query == "근로소득 부당해고" and body else []
    search.side_effect = answer
    found = await live.search("근로소득 부당해고 임금 상당액 원직복직")
    assert [f.case_no for f in found] == ["19-0263"]
    assert asked == [("근로소득 부당해고 임금 상당액 원직복직", False), ("근로소득 부당해고 임금 상당액 원직복직", True),
                     ("근로소득 부당해고 임금", False), ("근로소득 부당해고 임금", True),
                     ("근로소득 부당해고", False), ("근로소득 부당해고", True)]
