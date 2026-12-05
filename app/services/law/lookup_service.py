"""API와 검색·도구가 공유하는 법령 원문 조회."""
from app.database import get_pool
from app.schemas.law import LawArticleDetail, LawReferenceTarget, ParsedLawReference
from app.services.law.reference_parser import InvalidLawReference, LawReference, normalize_article_no, parse_law_reference
from app.services.law.structure_parser import resolve_reference_target
from app.services.law.source_recovery import recover_article

# ── 조문 원문 조회 ───────────────────────────────────────────────

_ARTICLE_LOOKUP_SQL = """
SELECT id, content_hash, law_name, law_type, tax_type, article_no, article_title, article_text,
       effective_date, amendment_date, source_url, in_force_since
FROM law_articles
WHERE is_current = TRUE
  AND regexp_replace(law_name, '\\s+', '', 'g') = regexp_replace($1, '\\s+', '', 'g')
  AND article_no = $2
-- 국가법령정보 API는 절/관 구조 표제(예: "제4절 세액의 계산")를 다음 조문과
-- 같은 조문번호를 가진 별도 행으로 내려주는 경우가 있어(파서 한계),
-- 실제 조문 본문("제55조(세율)..."로 시작)을 우선 채택한다.
ORDER BY (article_text LIKE $2 || '%') DESC, length(article_text) DESC, updated_at DESC
LIMIT 1
"""

# 해석례는 law_name에 "적용한 법령"을 담아 같은 표에 있으므로, 법령이 저장돼 있는지는 조문 행으로만 판단한다.
_LAW_STORED_SQL = """
SELECT 1 FROM law_articles
WHERE is_current = TRUE AND law_type <> '법령해석례'
  AND regexp_replace(law_name, '\\s+', '', 'g') = regexp_replace($1, '\\s+', '', 'g')
LIMIT 1
"""


_SAME_TITLE_SQL = """
SELECT DISTINCT article_no FROM law_articles
WHERE is_current = TRUE AND law_type <> '법령해석례'
  AND regexp_replace(law_name, '\\s+', '', 'g') = regexp_replace($1, '\\s+', '', 'g')
  AND regexp_replace(article_title, '\\s+', '', 'g') = regexp_replace($2, '\\s+', '', 'g')
LIMIT 2
"""


async def article_with_title(law_name: str, title: str) -> str | None:
    """현행 법령에서 이 제목을 가진 조문 번호. 없거나 둘 이상이면 None(조문 번호가 바뀐 규정을 찾는 데 쓴다)."""
    if not (title or "").strip():
        return None
    pool = await get_pool()
    async with pool.acquire() as conn:
        rows = await conn.fetch(_SAME_TITLE_SQL, law_name.strip(), title.strip())
    return rows[0]["article_no"] if len(rows) == 1 else None


def requested_unit(article_no: str) -> tuple[LawReference | None, str]:
    """'제89조 제1항 제3호' → (조·항·호·목 참조, 조문 번호 '제89조'). 참조를 읽지 못하면 None."""
    try:
        parsed = parse_law_reference(article_no)
    except InvalidLawReference:
        try:
            parsed = parse_law_reference(normalize_article_no(article_no))
        except InvalidLawReference:
            parsed = None
    return parsed, normalize_article_no(article_no)


def article_detail(parsed_reference: LawReference | None, **fields) -> LawArticleDetail:
    """조문 한 건에 요청한 항·호·목의 위치(target)를 붙인다. 저장 조문과 공식 API에서 바로 읽은 조문이 함께 쓴다."""
    reference = None
    target = None
    if parsed_reference and parsed_reference.article is not None:
        canonical_reference = LawReference(
            law_name=fields["law_name"],
            article=parsed_reference.article,
            article_branch=parsed_reference.article_branch,
            paragraph=parsed_reference.paragraph,
            item=parsed_reference.item,
            item_branch=parsed_reference.item_branch,
            subitem=parsed_reference.subitem,
        )
        reference = ParsedLawReference(
            law_name=fields["law_name"],
            article=canonical_reference.article,
            article_branch=canonical_reference.article_branch,
            paragraph=canonical_reference.paragraph,
            item=canonical_reference.item,
            item_branch=canonical_reference.item_branch,
            subitem=canonical_reference.subitem,
            canonical=canonical_reference.canonical,
        )
        resolved = resolve_reference_target(fields["article_text"], canonical_reference)
        if resolved is not None:
            target = LawReferenceTarget(
                exists=resolved.exists,
                level=resolved.level,
                paragraph=resolved.paragraph,
                item=resolved.item,
                item_branch=resolved.item_branch,
                subitem=resolved.subitem,
                text=resolved.text,
                detail=resolved.detail,
            )
    return LawArticleDetail(reference=reference, target=target, **fields)


async def has_law(law_name: str) -> bool:
    """이 법령의 현행 조문이 한 건이라도 저장돼 있는가(공백 표기 차이 무시)."""
    pool = await get_pool()
    async with pool.acquire() as conn:
        return bool(await conn.fetchval(_LAW_STORED_SQL, law_name.strip()))


async def get_law_article(law_name: str, article_no: str) -> LawArticleDetail | None:
    """법령명 + 조문번호로 조문 원문을 조회한다 (공백 표기 차이 무시).

    조문 원문 뷰어(채팅 답변의 인용을 클릭했을 때) 및 인용 검증에 사용.
    """
    law_name = law_name.strip()
    parsed_reference, article_no = requested_unit(article_no)
    pool = await get_pool()
    async with pool.acquire() as conn:
        row = await conn.fetchrow(_ARTICLE_LOOKUP_SQL, law_name, article_no)
        if row:
            row = await recover_article(row, conn)
    if not row:
        return None
    return article_detail(
        parsed_reference,
        law_name=row["law_name"],
        law_type=row["law_type"],
        tax_type=row["tax_type"],
        article_no=row["article_no"],
        article_title=row["article_title"],
        article_text=row["article_text"],
        effective_date=row["effective_date"],
        amendment_date=row["amendment_date"],
        source_url=row["source_url"] or "",
        source_id=str(row.get("id", "")),
        content_hash=row.get("content_hash", ""),
        in_force_since=row.get("in_force_since") or "",
    )
