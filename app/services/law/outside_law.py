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
- `read_article` reads the current version. For an event before it, `read_article_at` reads the versions the
  official API lists by effective date (target=eflaw); when they cannot be read the date stays undetermined.
- Addenda (부칙: commencement, application and transitional rules) are not stored for any law, so
  `read_addendum` reads them from the current law's text for stored laws as well.
"""
import asyncio
import hashlib
import logging
import re
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Literal

import config
from app.schemas.law import LawArticle, LawArticleDetail
from app.services.law import api_service, lookup_service
from app.services.law.parser_service import normalize_text, parse_articles

logger = logging.getLogger(__name__)

SOURCE_URL = "https://www.law.go.kr/lsInfoP.do?lsiSeq={mst}"
FETCH_TIMEOUT_SEC = 15
CACHE_TTL_SEC = 6 * 3600
CACHE_MAX_LAWS = 24
MAX_CANDIDATES = 5
MAX_VERSIONS = 3            # versions of one article read for one event interval
MAX_LISTED_ADDENDA = 20
# A law's name: Hangul words, digits and the middle dot, ending as laws do. Anything else is not sent out.
LAW_NAME = re.compile(r"[가-힣0-9ㆍ·\s]{1,58}(?:법|법률|령|규칙|규정)")


@dataclass(frozen=True)
class Addendum:
    number: str            # 공포번호
    promulgated_on: str    # YYYYMMDD
    text: str


@dataclass(frozen=True)
class OutsideLaw:
    mst: str
    name: str
    articles: tuple[LawArticle, ...]
    addenda: tuple[Addendum, ...] = ()
    law_type: str = ""


@dataclass(frozen=True)
class AddendumOutcome:
    status: Literal["found", "listed", "law_not_found", "not_found", "unavailable"]
    law: OutsideLaw | None = None
    addendum: Addendum | None = None
    listed: tuple[Addendum, ...] = ()
    candidates: tuple[str, ...] = ()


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
    return OutsideLaw(exact[0].mst, exact[0].law_name, tuple(articles), _addenda(detail["raw_xml"]), exact[0].law_type)


def _digits(value) -> str:
    return "".join(ch for ch in (value or "") if ch.isdigit())


def _addenda(raw_xml: str) -> tuple[Addendum, ...]:
    """Every addendum of the law, oldest first: the current law's text carries those of all its amendments."""
    try:
        root = ET.fromstring(raw_xml)
    except ET.ParseError:
        return ()
    found = []
    for unit in root.iter("부칙단위"):
        body = unit.find("부칙내용")
        text = normalize_text("\n".join(part.strip() for part in body.itertext() if part.strip())) if body is not None else ""
        if text:
            found.append(Addendum(_digits(unit.findtext("부칙공포번호")), _digits(unit.findtext("부칙공포일자")), text))
    return tuple(found)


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


async def read_addendum(law_name: str, number: str = "", promulgated_on: str = "") -> AddendumOutcome:
    """The addendum of one amendment (by promulgation number, or date), or the list of the law's latest addenda.

    Unlike `read_article` this also serves stored laws: no law's addenda are stored. Never raises.
    """
    name = re.sub(r"\s+", " ", law_name or "").strip()
    if not config.AGENT_OUTSIDE_LAW or not LAW_NAME.fullmatch(name):
        return AddendumOutcome("unavailable")
    try:
        async with asyncio.timeout(FETCH_TIMEOUT_SEC):
            law = await _law(name)
    except Exception as exc:
        logger.warning("addenda lookup unavailable (%s)", type(exc).__name__)
        return AddendumOutcome("unavailable")
    if not isinstance(law, OutsideLaw):
        return AddendumOutcome("law_not_found", candidates=law)
    number, day = _digits(number), _digits(promulgated_on)
    if not number and not day:
        return AddendumOutcome("listed", law, listed=law.addenda[-MAX_LISTED_ADDENDA:])
    matches = [a for a in law.addenda if (not number or a.number == number) and (not day or a.promulgated_on == day)]
    if len(matches) != 1:
        # None, or several amendments promulgated on one day: the caller chooses by number from these.
        near = matches or [a for a in law.addenda if day and a.promulgated_on[:4] == day[:4]]
        return AddendumOutcome("not_found", law, listed=tuple(near[-MAX_LISTED_ADDENDA:]))
    logger.info("addendum read: %s 제%s호 (lsiSeq %s)", law.name, matches[0].number, law.mst)
    return AddendumOutcome("found", law, matches[0])


async def _version_articles(name: str, mst: str, effective: str) -> tuple[LawArticle, ...]:
    key, now = f"{_key(name)}@{mst}@{effective}", time.monotonic()
    cached = _cache.get(key)
    if cached and cached[0] > now:
        return cached[1].articles
    detail = await api_service.get_law_version(mst, effective)
    articles = tuple(parse_articles(detail["raw_xml"], law_name_hint=name))
    if not articles:
        raise ValueError("the version's text could not be parsed")
    while len(_cache) >= CACHE_MAX_LAWS:
        _cache.pop(next(iter(_cache)))
    _cache[key] = (now + CACHE_TTL_SEC, OutsideLaw(mst, name, articles))
    return articles


async def read_article_at(name: str, article_no: str, start: date, end: date) -> list[tuple[LawArticleDetail, str]] | None:
    """The article in each version of the law in force during [start, end], with the day that version ended.

    [] when the official list does not cover the interval, too many versions fall in it, or a version lacks the
    article: the caller must then say the wording is undetermined. None when the lookup failed.
    """
    if not config.AGENT_OUTSIDE_LAW or not LAW_NAME.fullmatch(name):
        return None
    parsed, number = lookup_service.requested_unit(article_no)
    try:
        async with asyncio.timeout(FETCH_TIMEOUT_SEC):
            listed = [v for v in await api_service.search_law_versions(name)
                      if _key(v["law_name"]) == _key(name) and v["status"] != "시행예정" and len(v["effective_date"]) == 8]
            starts = sorted({v["effective_date"]: v for v in listed}.values(), key=lambda v: v["effective_date"])
            windows = []
            for index, version in enumerate(starts):
                begins = date.fromisoformat(_iso(version["effective_date"]))
                ends = (date.fromisoformat(_iso(starts[index + 1]["effective_date"])) - timedelta(days=1)
                        if index + 1 < len(starts) else None)
                if begins <= end and (ends is None or ends >= start):
                    windows.append((version, begins, ends))
            if not windows or windows[0][1] > start or len(windows) > MAX_VERSIONS:
                return []
            found = []
            for version, begins, ends in windows:
                articles = await _version_articles(name, version["mst"], version["effective_date"])
                matches = [a for a in articles if a.article_no == number]
                if not matches:
                    return []
                article = max(matches, key=lambda a: (a.article_text.startswith(number), len(a.article_text)))
                found.append((lookup_service.article_detail(
                    parsed, law_name=name, law_type=article.law_type or version["law_type"], tax_type="",
                    article_no=article.article_no, article_title=article.article_title, article_text=article.article_text,
                    effective_date=begins.isoformat(), amendment_date=_iso(version["promulgation_date"]),
                    source_url=SOURCE_URL.format(mst=version["mst"]), source_id=f"lawapi:{version['mst']}:{article.article_no}",
                    content_hash=hashlib.sha256(article.article_text.encode("utf-8")).hexdigest(), in_force_since=""),
                    ends.isoformat() if ends else ""))
    except Exception as exc:
        logger.warning("outside law versions unavailable (%s)", type(exc).__name__)
        return None
    logger.info("outside law versions read: %s %s x%d", name, number, len(found))
    return found

