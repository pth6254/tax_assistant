"""Build evaluation/datasets/interpretation_gold.json: questions whose correct answer is an official reply.

Every legal interpretation stored in the database (법제처 법령해석, law_type='법령해석례') carries the question
([질의요지]), the official answer ([회답]) and the reasoning ([이유]). The official answer is the label, so the
set needs no tax expert. A case is usable for current-law evaluation only when the articles it turns on read
the same today as on the reply date: the law history archive gives each article's text over
[reply date, today], and one unchanged text means the reply still holds (validity "unchanged"). The text
compared is the unit the reply names: the item (호) when it names one, else the paragraph, else the article
(`compared_at`). `outside_laws` lists the laws a question cites that the database holds no article of.
`hide_with` lists the stored replies on the same point (`siblings`): an evaluation hides them with the case's
own reply, because a sibling reply states the same answer.

Evaluation hides the interpretation itself from search (hybrid_search_service.EXCLUDED_INTERPRETATIONS),
otherwise the system would read the answer. Cases are split into development (calibration and tuning) and
test (acceptance only) by a hash of the interpretation number, so the split never changes between builds.

    python evaluation/build_interpretation_gold.py
"""
import asyncio
import difflib
import hashlib
import json
import re
import sys
from datetime import date, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import asyncpg  # noqa: E402

import config  # noqa: E402

OUTPUT = Path(__file__).resolve().parent / "datasets" / "interpretation_gold.json"
MAX_QUESTION_CHARS = 1500
TEST_SHARE = 0.4
# Replies on the same point: the same cited article answered within this many days, or nearly the same title.
SIBLING_DAYS = 120
SIBLING_TITLE = 0.8

SECTION = re.compile(r"\[(질의요지|회답|이유)\]")
FOOTNOTE = re.compile(r"(\d+)\)\1\)[^\n]*\n?")
BACKGROUND = re.compile(r"<\s*질의\s*배경\s*>.*", re.S)
CITE = re.compile(r"「(?P<law>[^」]+)」\s*(?P<art>제\d+조(?:의\d+)?)(?:\s*제(?P<para>\d+)항)?"
                  r"(?:\s*제(?P<item>\d+)호(?:의(?P<branch>\d+))?)?")
ITEM_LINE = re.compile(r"(\d+(?:의\d+)?)\.")
TITLE_CITE = re.compile(r"\((?P<cite>「[^」]+」\s*제[^)]*)\)\s*$")
MULTI_PART = re.compile(r"^\s*(?:가\.|1\.|질의\s*가)")
YES_NO = re.compile(r"(?:지\s*\??\s*$|여부|지\?|는지|ㄴ지|할\s*수\s*있는지)")
# The reply's verdict is the predicate that ends its first sentence.
NEGATIVE = re.compile(r"(?:수\s*없습니다|않습니다|아닙니다|없습니다|불가합니다|아니합니다)\s*$")
POSITIVE = re.compile(r"(?:수\s*있습니다|합니다|됩니다|입니다|있습니다)\s*$")


def sections(text: str) -> dict:
    parts, names = SECTION.split(text), {}
    for name, body in zip(parts[1::2], parts[2::2]):
        names.setdefault(name, body.strip())
    return names


def clean_question(text: str) -> str:
    text = BACKGROUND.sub("", FOOTNOTE.sub("", text))
    return re.sub(r"\s+", " ", text).strip()


def first_sentence(text: str) -> str:
    match = re.search(r"^(.*?(?:습니다|니다))\s*[.。]", re.sub(r"\s+", " ", text).strip())
    return match[1] if match else ""


def verdict(question: str, answer: str) -> str | None:
    """'yes' / 'no' for a yes-or-no question with a single answer, otherwise None."""
    if MULTI_PART.match(answer) or not YES_NO.search(question):
        return None
    sentence = first_sentence(answer)
    if NEGATIVE.search(sentence):
        return "no"
    if POSITIVE.search(sentence):
        return "yes"
    return None


def siblings(replies: dict) -> dict:
    """For each stored reply, the other replies that answer the same point and so hand its answer back.

    `replies` maps a case number to (title, cited (law, article) pairs, reply date or None). Two replies are
    siblings when they cite a common article and were answered within SIBLING_DAYS of each other (the same
    question from two requesters, or its follow-up), or when their titles are nearly the same.
    """
    def subject(title):
        return title.split(" - ", 1)[-1].replace(" ", "")
    numbers = sorted(replies)
    found = {number: [] for number in numbers}
    for i, a in enumerate(numbers):
        title_a, cited_a, day_a = replies[a]
        for b in numbers[i + 1:]:
            title_b, cited_b, day_b = replies[b]
            close = day_a and day_b and abs((day_a - day_b).days) <= SIBLING_DAYS
            same_title = difflib.SequenceMatcher(None, subject(title_a), subject(title_b)).ratio() >= SIBLING_TITLE
            if (close and cited_a & cited_b) or same_title:
                found[a].append(b)
                found[b].append(a)
    return found


def split_of(case_id: str) -> str:
    bucket = int(hashlib.sha256(case_id.encode()).hexdigest()[:8], 16) / 0xFFFFFFFF
    return "test" if bucket < TEST_SHARE else "dev"


def item_text(paragraph: str, item: str) -> str:
    """One numbered item ("3" or "3의2") of a paragraph with its sub-items; "" when the paragraph has no such item."""
    lines, inside = [], False
    for line in (paragraph or "").split("\n"):
        mark = ITEM_LINE.match(line.strip())
        if mark:
            inside = mark[1] == item
        if inside:
            lines.append(line.strip())
    return "\n".join(lines)


def cited_text(body: str, units) -> str:
    """The text a reply turns on: each cited unit (paragraph, item) of the article, or the whole article.

    A reply that names an item (제20조제1항제1호) holds while that item reads the same, also when another item of
    the paragraph was amended. A reply that names only the paragraph, or an item the text does not show as its
    own line, is compared on the whole paragraph. `units` are (paragraph or None, item or None).
    """
    if not units or any(paragraph is None and item is None for paragraph, item in units):
        return body
    parts = []
    for paragraph, item in sorted(units, key=lambda u: (u[0] or 0, u[1] or "")):
        text = paragraph_text(body, {paragraph} if paragraph else ())
        parts.append((item and item_text(text, item)) or text)
    return "\n".join(parts)


def unit_level(units) -> str:
    if not units or any(paragraph is None and item is None for paragraph, item in units):
        return "article"
    return "item" if all(item for _, item in units) else "paragraph"


async def validity(conn, law: str, article: str, replied_on: date, today: date, units=()) -> str:
    """unchanged: the cited units (or the whole article) read the same from the reply date to today;
    changed: amended since; unknown: not archived."""
    from app.services.historical_evidence import archived_articles
    from app.services.law.reference_parser import extract_law_reference
    reference = extract_law_reference(f"{law} {article}")
    if not reference or reference.article is None:
        return "unknown"
    texts = await archived_articles(law, reference, replied_on, today, pool=conn)
    if not texts:
        return "unknown"
    # Amendment notes (<개정 2019.12.31>, [전문개정 …]) change with every amendment of the law; only the
    # provision's own wording decides whether the reply still holds.
    return "unchanged" if len({provision_text(cited_text(t.body, units)) for t in texts}) == 1 else "changed"


def paragraph_text(body: str, paragraphs) -> str:
    """The cited paragraphs (① = 1) of an article; the whole article when none is cited or found.

    Tax laws are amended every year, usually in other paragraphs than the one a reply turns on.
    """
    if not paragraphs:
        return body
    parts = {}
    # The archive writes each paragraph mark on a line of its own before the paragraph ("①\n①세무공무원은 …"):
    # a segment that is only the mark is skipped, or every cited paragraph would compare as "①" alone.
    for segment in re.split(r"(?=[①-⑳])", body or ""):
        if segment and "①" <= segment[0] <= "⑳" and segment[1:].strip():
            parts.setdefault(ord(segment[0]) - ord("①") + 1, segment)
    chosen = [parts[p] for p in sorted(paragraphs) if p in parts]
    return "\n".join(chosen) if len(chosen) == len(set(paragraphs)) else body


ANNOTATION = re.compile(r"<(?:개정|신설|삭제|타법개정|본조신설)[^>]*>|\[(?:전문개정|본조신설|제목개정|종전[^\]]*)[^\]]*\]")


def provision_text(body: str) -> str:
    return re.sub(r"\s+", "", ANNOTATION.sub("", body or ""))


async def build(today: date | None = None) -> dict:
    today = today or date.today()
    conn = await asyncpg.connect(config.DATABASE_URL)
    try:
        current = {(r["law_name"], r["article_no"]) for r in await conn.fetch(
            "SELECT law_name, article_no FROM law_articles WHERE is_current AND law_type <> '법령해석례'")}
        stored_laws = {law for law, _ in current}
        rows = await conn.fetch(
            "SELECT id, article_no, article_title, article_text, effective_date, source_url FROM law_articles "
            "WHERE law_type = '법령해석례' ORDER BY article_no")
        cases, skipped, replies = [], {}, {}

        def skip(reason):
            skipped[reason] = skipped.get(reason, 0) + 1

        for row in rows:
            parts = sections(row["article_text"] or "")
            cited = {(m["law"], m["art"]) for m in CITE.finditer((row["article_title"] or "") + " " + parts.get("질의요지", ""))}
            day = (datetime.strptime(row["effective_date"], "%Y%m%d").date()
                   if re.fullmatch(r"\d{8}", row["effective_date"] or "") else None)
            replies[row["article_no"]] = (row["article_title"] or "", cited, day)
            question, answer = clean_question(parts.get("질의요지", "")), parts.get("회답", "").strip()
            if not question or not answer:
                skip("missing_question_or_answer")
                continue
            if len(question) > MAX_QUESTION_CHARS:
                skip("question_too_long")
                continue
            title_cite = TITLE_CITE.search(row["article_title"] or "")
            matches = list(CITE.finditer(
                (title_cite["cite"] if title_cite else "") + " " + question + " " + first_sentence(answer)))
            articles = [pair for pair in dict.fromkeys((m["law"], m["art"]) for m in matches) if pair in current]
            if not articles:
                skip("no_current_article")
                continue
            if not re.fullmatch(r"\d{8}", row["effective_date"] or ""):
                skip("no_reply_date")
                continue
            replied_on = datetime.strptime(row["effective_date"], "%Y%m%d").date()
            units = {pair: {(int(m["para"]) if m["para"] else None,
                             (m["item"] + (f"의{m['branch']}" if m["branch"] else "")) if m["item"] else None)
                            for m in matches if (m["law"], m["art"]) == pair} for pair in articles}
            states = [await validity(conn, law, art, replied_on, today, units[(law, art)])
                      for law, art in articles[:3]]
            # Laws the question cites that the database holds no article of (the agent reads them from the official API).
            outside = [law for law in dict.fromkeys(m["law"] for m in matches) if law not in stored_laws]
            state = ("changed" if "changed" in states else "unknown" if "unknown" in states else "unchanged")
            cases.append({
                "id": f"gold-{row['article_no']}", "interpretation": row["article_no"],
                "split": split_of(row["article_no"]), "question": question,
                "official_answer": answer, "official_reason": parts.get("이유", "")[:4000],
                "verdict": verdict(question, answer), "key_articles": [{"law": l, "article": a} for l, a in articles],
                "replied_on": replied_on.isoformat(), "validity": state, "article_validity": states,
                "compared_at": [unit_level(units[pair]) for pair in articles[:3]], "outside_laws": outside,
                "source_url": row["source_url"] or ""})
    finally:
        await conn.close()
    together = siblings(replies)
    for case in cases:
        case["hide_with"] = together.get(case["interpretation"], [])
    summary = {
        "cases": len(cases), "skipped": skipped,
        "validity": {s: sum(c["validity"] == s for c in cases) for s in ("unchanged", "changed", "unknown")},
        "verdict": {str(v): sum(c["verdict"] == v for c in cases) for v in ("yes", "no", None)},
        "usable_now": {split: sum(c["validity"] == "unchanged" and c["split"] == split for c in cases)
                       for split in ("dev", "test")},
        "usable_without_outside_laws": {split: sum(c["validity"] == "unchanged" and c["split"] == split
                                                   and not c["outside_laws"] for c in cases) for split in ("dev", "test")},
        "cite_outside_laws": sum(bool(c["outside_laws"]) for c in cases),
        "with_sibling_replies": sum(bool(c["hide_with"]) for c in cases),
    }
    dataset = {"name": "interpretation-gold", "version": "1.2.0", "built_on": today.isoformat(),
               "description": "Questions from 법제처 legal interpretations; the official reply is the label. "
                              "Use only validity=unchanged cases for current-law evaluation.",
               "summary": summary, "cases": cases}
    OUTPUT.write_text(json.dumps(dataset, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return summary


if __name__ == "__main__":
    print(json.dumps(asyncio.run(build()), ensure_ascii=False, indent=1))
