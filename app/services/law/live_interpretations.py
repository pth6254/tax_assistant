"""Search and read 법제처 legal interpretations from the official law API, for the agent mode.

The database holds the interpretations collected for the tax laws (law_type '법령해석례'). 법제처 has answered
many more questions, and a reply on the asked point is often the most direct official source. This searches
the replies' titles, then their text when titles give few, and reads one reply in full. Nothing is stored;
a reply that is stored is read from the database instead (`stored`).

Boundaries:
- The search words leave the server. They must be short legal keywords: a query that could carry personal
  data (a run of digits, an e-mail address, a long sentence) is refused before anything is sent (`sendable`).
- A reply interprets the law as it stood on its date. The caller must say so next to the text.
- This module does not know which replies an evaluation hides; the agent tool applies that rule
  (hybrid_search_service.EXCLUDED_INTERPRETATIONS) to every list and every read.
"""
import asyncio
import hashlib
import logging
import re
import time
from dataclasses import dataclass

from app.database import get_pool
from app.services.law import api_service
from app.services.law.interpretation_service import _SOURCE_URL_TEMPLATE, _build_article_text, _extract_law_name

logger = logging.getLogger(__name__)

FETCH_TIMEOUT_SEC = 12
MAX_RESULTS = 8
CACHE_TTL_SEC = 6 * 3600
CACHE_MAX_REPLIES = 64
CASE_NO = re.compile(r"\d{2}-\d{4}")
# Keywords only: Hangul, Latin letters, short numbers (제20조, 1세대 1주택) and the marks law names use.
QUERY = re.compile(r"[가-힣A-Za-z0-9ㆍ·「」()\s]{2,60}")
DIGIT_RUN = re.compile(r"\d{5,}")

_STORED_SQL = """
SELECT id, content_hash, law_name, article_no, article_title, article_text, effective_date, source_url
FROM law_articles
WHERE is_current = TRUE AND law_type = '법령해석례' AND article_no = $1
ORDER BY updated_at DESC LIMIT 1
"""


@dataclass(frozen=True)
class Listed:
    """One search hit: enough to choose a reply and to fetch it."""
    case_id: str
    case_no: str
    title: str
    replied_on: str
    agency: str


@dataclass(frozen=True)
class Reply:
    case_no: str
    title: str
    law_name: str        # the first law the title names, as the stored interpretations record it
    replied_on: str      # YYYYMMDD, or "" when the source gives none
    text: str            # [질의요지] / [회답] / [이유], the shape the ingestion stores
    source_url: str
    source_id: str
    content_hash: str


_cache: dict[str, tuple[float, Reply]] = {}


def iso(day: str) -> str:
    digits = re.sub(r"\D", "", day or "")
    return f"{digits[:4]}-{digits[4:6]}-{digits[6:]}" if len(digits) == 8 else ""


def sendable(query: str) -> bool:
    return bool(QUERY.fullmatch(query or "")) and not DIGIT_RUN.search(query)


async def search(query: str) -> list[Listed] | None:
    """Replies whose title matches, then whose text matches; None when the official search could not be reached."""
    if not sendable(query):
        return []
    try:
        async with asyncio.timeout(FETCH_TIMEOUT_SEC):
            rows = await api_service.search_expc(query, display=MAX_RESULTS)
            if len(rows) < MAX_RESULTS:
                rows = rows + await api_service.search_expc(query, display=MAX_RESULTS, body=True)
    except Exception as exc:   # no API key, network, HTTP status, malformed XML, time limit
        logger.warning("interpretation search unavailable (%s)", type(exc).__name__)
        return None
    found = {}
    for row in rows:
        if row.get("case_id") and CASE_NO.fullmatch(row.get("case_no") or ""):
            found.setdefault(row["case_no"], Listed(row["case_id"], row["case_no"], row.get("title", ""),
                                                    iso(row.get("decision_date", "")), row.get("response_agency", "")))
    return list(found.values())[:MAX_RESULTS]


async def stored(case_no: str) -> Reply | None:
    """The reply as the database holds it, when it was collected."""
    pool = await get_pool()
    async with pool.acquire() as conn:
        row = await conn.fetchrow(_STORED_SQL, case_no)
    if not row:
        return None
    return Reply(row["article_no"], row["article_title"] or "", row["law_name"] or "", row["effective_date"] or "",
                 row["article_text"], row["source_url"] or "", str(row["id"]), row["content_hash"] or "")


async def read(listed: Listed) -> Reply | None:
    """The full reply from the official API; None when it could not be read or has no text."""
    now = time.monotonic()
    cached = _cache.get(listed.case_id)
    if cached and cached[0] > now:
        return cached[1]
    try:
        async with asyncio.timeout(FETCH_TIMEOUT_SEC):
            detail = await api_service.get_expc_detail(listed.case_id)
    except Exception as exc:
        logger.warning("interpretation read unavailable (%s)", type(exc).__name__)
        return None
    text = _build_article_text(detail)
    if not text or (detail.get("case_no") or listed.case_no) != listed.case_no:
        return None
    title = detail.get("title") or listed.title
    reply = Reply(listed.case_no, title, _extract_law_name(title), re.sub(r"\D", "", detail.get("decision_date", "")),
                  text, _SOURCE_URL_TEMPLATE.format(case_id=listed.case_id), f"expcapi:{listed.case_id}",
                  hashlib.sha256(text.encode("utf-8")).hexdigest())
    while len(_cache) >= CACHE_MAX_REPLIES:
        _cache.pop(next(iter(_cache)))
    _cache[listed.case_id] = (now + CACHE_TTL_SEC, reply)
    logger.info("interpretation read: %s (expcSeq %s)", listed.case_no, listed.case_id)
    return reply
