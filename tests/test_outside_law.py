"""A named article of a law the database does not hold, read from the official law API (API and DB faked)."""
import hashlib
from unittest.mock import AsyncMock

import httpx
import pytest

from app.schemas.law import LawSummary
from app.services.agent import tools
from app.services.evidence import is_official
from app.services.law import api_service, lookup_service, outside_law

LAW = "가상행위규제법"
# Made-up text in the official XML's shape: 조문내용 holds the heading, 항 the paragraphs.
XML = """<법령><기본정보><법령명_한글>가상행위규제법</법령명_한글><법종구분>법률</법종구분>
<시행일자>20251002</시행일자><공포일자>20250401</공포일자></기본정보><조문>
<조문단위><조문번호>3</조문번호><조문여부>전문</조문여부><조문내용>제2장 자료의 요청</조문내용></조문단위>
<조문단위><조문번호>3</조문번호><조문여부>조문</조문여부><조문제목>자료 요청</조문제목>
<조문내용>제3조(자료 요청) 행정청은 필요한 자료를 요청할 수 있다.</조문내용></조문단위>
<조문단위><조문번호>4</조문번호><조문가지번호>2</조문가지번호><조문여부>조문</조문여부><조문제목>기한</조문제목>
<조문내용>제4조의2(기한)</조문내용>
<항><항번호>①</항번호><항내용>①요청을 받은 자는 30일 이내에 자료를 내야 한다.</항내용></항>
<항><항번호>②</항번호><항내용>②행정청은 기한을 한 차례 늦출 수 있다.</항내용></항></조문단위>
</조문></법령>"""


def summary(name, mst="290635", kind="법률"):
    return LawSummary(mst=mst, law_name=name, law_type=kind, promulgation_date="20250401", ministry="법무부")


@pytest.fixture(autouse=True)
def official_api(monkeypatch):
    """The law is not stored; the official search knows it and its decree."""
    outside_law._cache.clear()
    monkeypatch.setattr(lookup_service, "has_law", AsyncMock(return_value=False))
    search = AsyncMock(return_value=[summary(LAW + " 시행령", "290700", "대통령령"), summary(LAW)])
    detail = AsyncMock(return_value={"mst": "290635", "raw_xml": XML})
    monkeypatch.setattr(api_service, "search_law", search)
    monkeypatch.setattr(api_service, "get_law_detail", detail)
    return search, detail


async def test_the_article_comes_from_the_law_with_exactly_that_name(official_api):
    search, detail = official_api
    name = await outside_law.candidate(f"  {LAW} ")
    outcome = await outside_law.read_article(name, "제3조")
    article = outcome.article
    assert name == LAW and outcome.status == "found" and detail.call_args.args == ("290635",)
    assert article.article_text == "제3조(자료 요청) 행정청은 필요한 자료를 요청할 수 있다."   # not the chapter heading row
    assert (article.law_name, article.law_type, article.effective_date) == (LAW, "법률", "2025-10-02")
    assert article.source_url == "https://www.law.go.kr/lsInfoP.do?lsiSeq=290635" and article.source_id == "lawapi:290635:제3조"
    assert article.content_hash == hashlib.sha256(article.article_text.encode()).hexdigest()
    assert is_official(tools._article_record(article))
    assert search.call_args.args == (LAW,)   # only the law's name went out


async def test_a_paragraph_is_located_like_a_stored_article():
    whole = (await outside_law.read_article(LAW, "제4조의2")).article
    second = (await outside_law.read_article(LAW, "제4조의2 제2항")).article
    absent = (await outside_law.read_article(LAW, "제4조의2 제5항")).article
    assert "①요청을 받은 자는" in whole.article_text and "②행정청은" in whole.article_text
    assert second.target.exists and second.target.text.startswith("②행정청은") and "①" not in second.target.text
    assert second.reference.canonical.endswith("제4조의2 제2항") and not absent.target.exists


async def test_one_fetch_serves_several_articles_and_a_miss_is_remembered(official_api):
    search, detail = official_api
    first = await outside_law.read_article(LAW, "제3조")
    again = await outside_law.read_article("가상행위 규제법", "제4조의2")   # spacing does not make another law
    missing = await outside_law.read_article(LAW, "제99조")
    assert (first.status, again.status, missing.status) == ("found", "found", "article_not_found")
    assert search.await_count == detail.await_count == 1
    search.return_value = [summary("가상행위규제법 시행령")]
    unknown = [await outside_law.read_article("가상규제법", "제1조") for _ in range(2)]
    assert {o.status for o in unknown} == {"law_not_found"} and unknown[0].candidates == ("가상행위규제법 시행령",)
    assert search.await_count == 2 and detail.await_count == 1   # no text is fetched for a name that matched nothing


async def test_a_stored_law_or_anything_but_a_law_name_never_leaves_the_server(official_api, monkeypatch):
    search, detail = official_api
    not_names = ["내 사업자번호는 123-45-67890인데 민법", "민법 제750조", "tax law", "법", "가" * 70 + "법", ""]
    assert [await outside_law.candidate(n) for n in not_names] == [None] * len(not_names)
    assert lookup_service.has_law.await_count == 0   # the shape is checked before anything else
    assert (await outside_law.read_article("민법 제750조", "제1조")).status == "unavailable"
    lookup_service.has_law.return_value = True
    assert await outside_law.candidate("소득세법") is None
    lookup_service.has_law.return_value = False
    monkeypatch.setattr(outside_law.config, "AGENT_OUTSIDE_LAW", False)
    assert await outside_law.candidate(LAW) is None and (await outside_law.read_article(LAW, "제3조")).status == "unavailable"
    assert search.await_count == detail.await_count == 0


@pytest.mark.parametrize("failure", [ValueError("LAW_API_KEY가 설정되지 않았습니다"), httpx.ConnectTimeout("slow"),
                                     httpx.HTTPStatusError("503", request=None, response=None)])
async def test_a_failed_lookup_is_unavailable_and_is_tried_again_next_time(official_api, failure):
    search, detail = official_api
    search.side_effect = failure
    assert (await outside_law.read_article(LAW, "제3조")).status == "unavailable"
    search.side_effect = None
    detail.return_value = {"mst": "290635", "raw_xml": "<html>점검 중</html>"}
    assert (await outside_law.read_article(LAW, "제3조")).status == "unavailable"   # nothing parsed: not cached
    detail.return_value = {"mst": "290635", "raw_xml": XML}
    assert (await outside_law.read_article(LAW, "제3조")).status == "found"


async def test_a_slow_api_gives_up_inside_the_tool_time_limit(official_api, monkeypatch):
    import asyncio
    search, _ = official_api

    async def hang(*args, **kwargs):
        await asyncio.sleep(5)
    search.side_effect = hang
    monkeypatch.setattr(outside_law, "FETCH_TIMEOUT_SEC", 0.01)
    assert outside_law.FETCH_TIMEOUT_SEC < tools.TOOL_TIMEOUT_SEC
    assert (await outside_law.read_article(LAW, "제3조")).status == "unavailable"


async def test_the_cache_is_bounded_and_expires(official_api, monkeypatch):
    search, detail = official_api
    monkeypatch.setattr(outside_law, "CACHE_MAX_LAWS", 2)
    clock = [1000.0]
    monkeypatch.setattr(outside_law.time, "monotonic", lambda: clock[0])
    for name in ("가상일법", "가상이법", "가상삼법"):
        search.return_value = [summary(name)]
        await outside_law.read_article(name, "제3조")
    assert list(outside_law._cache) == ["가상이법", "가상삼법"] and detail.await_count == 3
    await outside_law.read_article("가상삼법", "제3조")
    assert detail.await_count == 3
    clock[0] += outside_law.CACHE_TTL_SEC + 1
    await outside_law.read_article("가상삼법", "제3조")
    assert detail.await_count == 4
