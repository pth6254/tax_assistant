"""The agent's final answer: submitted in the workflow's claim format and released only through its checks.

The model states the issues it answers and its claims with evidence ids from the session ledger. The server
builds the plan (event dates come from the question, never from the model), runs `check_claims`, the Judge
and `release_claims` exactly as the workflow does, and returns what was withheld with the same repair hints.
Tax amounts come only from calculations in the ledger and are shown from the calculator's result.
"""
import re
from dataclasses import dataclass, field
from typing import Literal

import config
from pydantic import Field, ValidationError

from app.schemas.ai_output import AIOutput
from app.schemas.reliability import AnswerClaim, AnswerDraft, ClaimCitation, Issue, QuestionPlan
from app.services import claim_checks, claim_verification
from app.services.agent.session import AgentSession
from app.services.evidence import EvidenceContext
from app.services.question_planning import date_mentions
from app.services.tax_laws import KNOWN_LAWS
from app.services.temporal_scope import is_event_date


class SubmittedIssue(AIOutput):
    id: str = Field(max_length=8, description="I1, I2 …")
    request_quote: str = Field(max_length=300, description="이 쟁점을 묻는 질문 부분(질문 원문 그대로)")
    law: str = Field(max_length=40, description="쟁점의 법령(세법이면 그 이름, 세법 밖이거나 여러 법에 걸치면 ALL)")
    question: str = Field(max_length=300, description="이 쟁점에서 답할 것")


class SubmittedCitation(AIOutput):
    evidence_id: str = Field(max_length=40)
    quote: str = Field(max_length=600, description="그 근거 원문에서 그대로 복사한 부분")


class SubmittedClaim(AIOutput):
    id: str = Field(max_length=12, description="C1, C2 …")
    issue_id: str = Field(max_length=8)
    text: str = Field(max_length=1500, description="주장 한 개. 조문을 쓰면 인용한 근거의 법령명·조문을 그대로 쓴다. 시행일을 쓸 때는 그 근거의 "
                                                   "effective_from(시행본의 시행일)만 쓰고, 근거를 '현행'이라고 부르지 않는다")
    kind: Literal["legal", "source_summary", "guidance", "document", "fact"] = Field(
        description="legal: 질문 사실에 대한 법적 결론, source_summary: 확보한 원문 설명(그렇다고 밝힘), guidance: 절차 안내, "
                    "document: 사용자 문서 내용, fact: 질문에 적힌 사실(질문 문장 그대로)")
    citations: list[SubmittedCitation] = Field(max_length=6)
    conditions: list[str] = Field(max_length=4, description="이 주장이 성립하는 조건")
    depends_on: list[str] = Field(max_length=4, description="앞에 나온 전제 주장 ID")
    presentation_role: Literal["conclusion", "explanation", "procedure", "checklist"]


class SubmitAnswerInput(AIOutput):
    issues: list[SubmittedIssue] = Field(min_length=1, max_length=8)
    claims: list[SubmittedClaim] = Field(max_length=24)
    calculation_ids: list[str] = Field(max_length=4, description="답에 보일 calculate 결과의 calculation_id")
    questions_for_user: list[str] = Field(max_length=4, description="답을 정하려면 사용자에게 물어야 할 사실")


SUBMIT_DESCRIPTION = ("최종 답을 제출한다. 주장마다 근거 evidence_id와 그 원문에서 그대로 복사한 quote를 붙인다. 세액은 쓰지 말고 "
                      "calculation_ids로 계산 결과를 붙인다. 서버 검사를 통과한 주장만 공개되고, 보류된 주장과 고칠 점이 돌아온다.")


@dataclass
class Review:
    status: Literal["released", "partly_released", "withheld", "invalid"]
    released: list = field(default_factory=list)          # AnswerClaim
    rejected: dict = field(default_factory=dict)          # claim id -> codes
    feedback: list = field(default_factory=list)          # failure_feedback rows, or problems with the submission
    calculations: list = field(default_factory=list)      # calculation ids shown with the answer
    questions: list = field(default_factory=list)
    plan: QuestionPlan | None = None
    judge_error: str | None = None
    judgments: list = field(default_factory=list)         # the Judge's verdict and reason per claim, for the trace
    provisional: list = field(default_factory=list)       # AnswerClaim shown as an opinion the sources do not settle
    open_points: dict = field(default_factory=dict)       # provisional claim id -> why it is not settled (the Judge)


def asked_part(quote: str, query: str) -> str:
    """The part of the question an issue points at. The quote only says where the issue comes from and grants
    nothing, so spacing differences are ignored and a quote that is not in the question means the whole question."""
    if quote and quote in query:
        return quote
    wanted = re.sub(r"\s+", "", quote)
    positions = [i for i, ch in enumerate(query) if not ch.isspace()]
    start = "".join(query[i] for i in positions).find(wanted) if wanted else -1
    return query[positions[start]:positions[start + len(wanted) - 1] + 1] if start >= 0 else query


def issue_law(name: str) -> str:
    """The known tax law a submitted name belongs to (its decree and rule count as the law), otherwise ALL: an
    issue about another law (질서위반행위규제법) is an issue across laws, not an unreadable submission."""
    family = re.sub(r"\s*시행(?:령|규칙)$", "", name.strip()).replace(" ", "")
    return next((law for law in KNOWN_LAWS if law.replace(" ", "") == family), "ALL")


# A dotted date ("2008. 9. 21.") is an event date unless it dates a law ("2008. 12. 26. 법률 제9270호로 개정되기 전")
# or bounds a period ("2008. 9. 21. 이전에 양도"): a boundary read as the event's day withheld a correct comparison
# of the versions before and after it (paid smoke 2026-12-03, gold-10-0412).
_DOTTED_DATE = re.compile(r"(\d{4})\.\s*(\d{1,2})\.\s*(\d{1,2})\.?(?!\d)")
_DATES_A_LAW = re.compile(r"\s*(?:[가-힣]+\s*제\s*\d+\s*호|(?:전부|일부|타법)?\s*개정|시행|공포|신설|삭제|제정|이전|이후|[전후](?:에|까지|부터)?(?![가-힣])|까지|부터)")


def event_dates(query: str) -> list[str]:
    """Event dates in the question, in a form temporal_scope reads; the workflow's reader misses spaced dots."""
    found = [d for d in date_mentions(query) if is_event_date(d)]
    for match in _DOTTED_DATE.finditer(query):
        value = f"{match[1]}.{int(match[2])}.{int(match[3])}"
        if not _DATES_A_LAW.match(query, match.end()) and is_event_date(value):
            found.append(value)
    seen = {}
    for value in found:
        seen.setdefault(re.sub(r"\D+", ".", value).strip("."), value)   # 2008.9.21 and 2008-9-21 are one date
    return list(seen.values())


def _plan(session: AgentSession, submitted: SubmitAnswerInput) -> tuple[QuestionPlan | None, list[str]]:
    problems = []
    ids = [i.id for i in submitted.issues]
    if len(set(ids)) != len(ids):
        problems.append("쟁점 ID가 중복됐습니다.")
    if problems:
        return None, problems
    issues = [Issue(id=i.id, request_quote=asked_part(i.request_quote, session.query), law=issue_law(i.law),
                    question=i.question) for i in submitted.issues]
    return QuestionPlan(issues=issues, dates=event_dates(session.query)), []


def provisional_conclusions(draft, checks, judge, released, rejected) -> tuple[list, dict]:
    """Legal conclusions to show as a labelled opinion: withheld only because the sources do not settle them.

    A claim qualifies when the Judge alone held it back and did not find it contradicted, every code check is clean
    (its quotes are verbatim, it names no article outside its evidence, it states no figure the sources lack) and
    its premises were released or qualify too. Nothing else about the release boundary changes: these claims are
    still not released, they are shown apart and say what they are. Off unless AGENT_PROVISIONAL.
    """
    if not config.AGENT_PROVISIONAL or judge is None:
        return [], {}
    verdicts = {row.claim_id: row for row in judge.claims}
    standing = {claim.id for claim in released}
    chosen, reasons = [], {}
    for claim in draft.claims:
        verdict = verdicts.get(claim.id)
        if (claim.kind == "legal" and rejected.get(claim.id) == ["semantic_check_not_passed"] and not checks.get(claim.id)
                and verdict is not None and "contradicted" not in (verdict.support, verdict.applicability)
                and all(premise in standing for premise in claim.depends_on)):
            chosen.append(claim)
            reasons[claim.id] = verdict.reason
            standing.add(claim.id)
    return chosen, reasons


async def review(session: AgentSession, arguments: dict) -> Review:
    """Validate a submission and release its claims through the workflow's checks. Never raises."""
    try:
        submitted = SubmitAnswerInput.model_validate(arguments)
    except ValidationError as exc:
        problems = [f"{'.'.join(str(p) for p in e['loc'])}: {e['msg']}" for e in exc.errors()[:6]]
        return Review("invalid", feedback=problems)
    plan, problems = _plan(session, submitted)
    unknown_calcs = [c for c in submitted.calculation_ids if c not in session.calculations]
    if unknown_calcs:
        problems.append(f"calculation_ids {unknown_calcs}는 이 세션의 calculate 결과가 아닙니다.")
    if problems:
        return Review("invalid", feedback=problems)
    draft = AnswerDraft(claims=[AnswerClaim(
        id=c.id, issue_id=c.issue_id, text=c.text, kind=c.kind, conditions=c.conditions, depends_on=c.depends_on,
        presentation_role=c.presentation_role,
        citations=[ClaimCitation(evidence_id=x.evidence_id, quote=x.quote) for x in c.citations])
        for c in submitted.claims])
    base = session.context()
    context = EvidenceContext(base, base.records, plan=plan, coverage={})
    # The scope notes the workflow attaches after generation (claim_verification.generate_issue): the Judge is told
    # the server records them, so without them it withholds a summary for not saying what it is a summary of.
    for claim in draft.claims:
        if claim.kind == "source_summary":
            scope = ["확보한 원문 기준의 설명입니다."]
            if claim_verification.version_undetermined(claim, context):
                scope.append("질문의 거래·사건 연도에 적용되는 법령 버전은 미확정입니다.")
            claim.conditions = list(dict.fromkeys([*scope, *claim.conditions]))
        # Not on a conclusion: with the workflow's "general, conditional explanation" note the Judge passed a wrong
        # conditional conclusion it had withheld without it (paid run 2026-12-05, gold-15-0133).
    checks = claim_checks.check_claims(draft, context, session.query)
    judge, judge_error = (await claim_verification.judge_claims(session.query, draft, context)
                          if draft.claims else (None, None))
    released, rejected = claim_checks.release_claims(draft, checks, judge, plan, mode=config.ANSWER_JUDGE_MODE)
    feedback = claim_checks.failure_feedback(draft, rejected, judge, context, session.query, checks)
    provisional, open_points = provisional_conclusions(draft, checks, judge, released, rejected)
    status = ("released" if released and not rejected else "partly_released" if released else
              "released" if not draft.claims and submitted.calculation_ids else "withheld")
    judgments = [{"claim_id": j.claim_id, "support": j.support, "applicability": j.applicability, "reason": j.reason}
                 for j in (judge.claims if judge else [])]
    return Review(status, released, rejected, feedback, list(submitted.calculation_ids),
                  list(submitted.questions_for_user), plan, judge_error, judgments, provisional, open_points)
