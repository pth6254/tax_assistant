"""Read one named article of a law the database does not hold, live from the official 국가법령정보 API.

The database holds the tax laws the service answers about. A question can still turn on an article of
another law (민법, 근로기준법, 질서위반행위규제법 …). When the law's name and the article are given, this reads
the law's current official text: law search by exact name, the law's XML, then the parser the ingestion
uses. Nothing is stored; a fetched law stays in memory for a while, so several articles cost one fetch.

Boundaries:
- This is not a search. Only a law's name leaves the server, and only when it has the shape of a law's
  name, so no part of a question or a document is sent out.
- A law with stored articles is never read here (`candidate`). For it the stored current table and its
  history archive are the source, and an article missing there is missing.
- Only the current version is read. The effective date is the law version's, so an event before it stays
  undetermined for the caller (there is no archive for these laws).
"""
import asyncio
import hashlib
import logging
import re
import time
from dataclasses import dataclass
from typing import Literal

import config
from app.schemas.law import LawArticle, LawArticleDetail
from app.services.law import api_service, lookup_service
from app.services.law.parser_service import parse_articles

logger = logging.getLogger(__name__)

SOURCE_URL = "https://www.law.go.kr/lsInfoP.do?lsiSeq={mst}"
FETCH_TIMEOUT_SEC = 15
CACHE_TTL_SEC = 6 * 3600
CACHE_MAX_LAWS = 24
MAX_CANDIDATES = 5
# A law's name: Hangul words, digits and the middle dot, ending as laws do. Anything else is not sent out.
LAW_NAME = re.compile(r"[가-힣0-9ㆍ·\s]{1,58}(?:법|법률|령|규칙|규정)")


@dataclass(frozen=True)
class OutsideLaw:
    mst: str
    name: str
    articles: tuple[LawArticle, ...]


@dataclass(frozen=True)
class Outcome:
    status: Literal["found", "law_not_found", "article_not_found", "unavailable"]
    article: LawArticleDetail | None = None
    law_name: str = ""
    candidates: tuple[str, ...] = ()   # law names the official search offered instead


_cache: dict[str, tuple[float, OutsideLaw | tuple[str, ...]]] = {}


def _key(name: str) -> str:
    return re.sub(r"\s+", "", name)


def _iso(day: str) -> str:
    return f"{day[:4]}-{day[4:6]}-{day[6:]}" if re.fullmatch(r"\d{8}", day or "") else (day or "")


async def candidate(law_name: str) -> str | None:
    """The name to read outside, or None: switched off, not a law's name, or a law the database holds."""
    name = re.sub(r"\s+", " ", law_name or "").strip()
    if not config.AGENT_OUTSIDE_LAW or not LAW_NAME.fullmatch(name):
        return None
    return None if await lookup_service.has_law(name) else name


async def _fetch(name: str) -> OutsideLaw | tuple[str, ...]:
    """The current law with exactly this name, or the names the search offered when there is none."""
    summaries = await api_service.search_law(name, display=20)
    exact = sorted((s for s in summaries if _key(s.law_name) == _key(name)),
                   key=lambda s: s.promulgation_date, reverse=True)
    if not exact:
        return tuple(dict.fromkeys(s.law_name for s in summaries if s.law_name))[:MAX_CANDIDATES]
    detail = await api_service.get_law_detail(exact[0].mst)
    articles = parse_articles(detail["raw_xml"], law_name_hint=exact[0].law_name, law_type_hint=exact[0].law_type)
    if not articles:
        raise ValueError("the law's text could not be parsed")
    return OutsideLaw(exact[0].mst, exact[0].law_name, tuple(articles))


async def _law(name: str) -> OutsideLaw | tuple[str, ...]:
    key, now = _key(name), time.monotonic()
    cached = _cache.get(key)
    if cached and cached[0] > now:
        return cached[1]
    law = await _fetch(name)
    _cache.pop(key, None)
    while len(_cache) >= CACHE_MAX_LAWS:
        _cache.pop(next(iter(_cache)))
    _cache[key] = (now + CACHE_TTL_SEC, law)
    return law


async def read_article(name: str, article_no: str) -> Outcome:
    """One article of the law `candidate` returned. Never raises: a failed lookup is 'unavailable'."""
    if not config.AGENT_OUTSIDE_LAW or not LAW_NAME.fullmatch(name):
        return Outcome("unavailable")
    parsed, number = lookup_service.requested_unit(article_no)
    try:
        async with asyncio.timeout(FETCH_TIMEOUT_SEC):
            law = await _law(name)
    except Exception as exc:   # no API key, network, HTTP status, malformed XML, time limit
        logger.warning("outside law lookup unavailable (%s)", type(exc).__name__)
        return Outcome("unavailable")
    if not isinstance(law, OutsideLaw):
        return Outcome("law_not_found", candidates=law)
    matches = [a for a in law.articles if a.article_no == number]
    if not matches:
        return Outcome("article_not_found", law_name=law.name)
    article = max(matches, key=lambda a: (a.article_text.startswith(number), len(a.article_text)))
    logger.info("outside law read: %s %s (lsiSeq %s)", law.name, number, law.mst)
    return Outcome("found", law_name=law.name, article=lookup_service.article_detail(
        parsed, law_name=law.name, law_type=article.law_type, tax_type="", article_no=article.article_no,
        article_title=article.article_title, article_text=article.article_text,
        effective_date=_iso(article.effective_date), amendment_date=_iso(article.amendment_date),
        source_url=SOURCE_URL.format(mst=law.mst), source_id=f"lawapi:{law.mst}:{article.article_no}",
        content_hash=hashlib.sha256(article.article_text.encode("utf-8")).hexdigest(), in_force_since=""))
