"""The agent's final answer: submitted in the workflow's claim format and released only through its checks.

The model states the issues it answers and its claims with evidence ids from the session ledger. The server
builds the plan (event dates come from the question, never from the model), runs `check_claims`, the Judge
and `release_claims` exactly as the workflow does, and returns what was withheld with the same repair hints.
Tax amounts come only from calculations in the ledger and are shown from the calculator's result.
"""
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
    law: str = Field(max_length=40, description="쟁점의 법령(알려진 세법) 또는 ALL")
    question: str = Field(max_length=300, description="이 쟁점에서 답할 것")


class SubmittedCitation(AIOutput):
    evidence_id: str = Field(max_length=40)
    quote: str = Field(max_length=600, description="그 근거 원문에서 그대로 복사한 부분")


class SubmittedClaim(AIOutput):
    id: str = Field(max_length=12, description="C1, C2 …")
    issue_id: str = Field(max_length=8)
    text: str = Field(max_length=1500, description="주장 한 개. 조문을 쓰면 인용한 근거의 법령명·조문을 그대로 쓴다")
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


def _plan(session: AgentSession, submitted: SubmitAnswerInput) -> tuple[QuestionPlan | None, list[str]]:
    problems = []
    ids = [i.id for i in submitted.issues]
    if len(set(ids)) != len(ids):
        problems.append("쟁점 ID가 중복됐습니다.")
    known = {law.replace(" ", "") for law in KNOWN_LAWS}
    for issue in submitted.issues:
        if issue.request_quote not in session.query:
            problems.append(f"{issue.id}: request_quote가 질문 원문에 그대로 없습니다. 질문에서 복사하세요.")
        if issue.law != "ALL" and issue.law.replace(" ", "") not in known:
            problems.append(f"{issue.id}: law는 알려진 세법({', '.join(KNOWN_LAWS)}) 또는 ALL이어야 합니다.")
    if problems:
        return None, problems
    issues = [Issue(id=i.id, request_quote=i.request_quote, law=i.law, question=i.question) for i in submitted.issues]
    dates = [d for d in dict.fromkeys(date_mentions(session.query)) if is_event_date(d)]
    return QuestionPlan(issues=issues, dates=dates), []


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
    checks = claim_checks.check_claims(draft, context, session.query)
    judge, judge_error = (await claim_verification.judge_claims(session.query, draft, context)
                          if draft.claims else (None, None))
    released, rejected = claim_checks.release_claims(draft, checks, judge, plan, mode=config.ANSWER_JUDGE_MODE)
    feedback = claim_checks.failure_feedback(draft, rejected, judge, context, session.query, checks)
    status = ("released" if released and not rejected else "partly_released" if released else
              "released" if not draft.claims and submitted.calculation_ids else "withheld")
    return Review(status, released, rejected, feedback, list(submitted.calculation_ids),
                  list(submitted.questions_for_user), plan, judge_error)
