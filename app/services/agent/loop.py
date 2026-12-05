"""The agent loop: decide → check and run → record, until a submission is released or a limit stops it.

A submission the server could not read (wrong shape, unknown issue law) is answered with its problems and does not
use up the submission limit; like any invalid call it counts as unproductive.
Stop conditions: the step limit, the submission limit, a wall-clock limit, a provider-reported cost limit, three
unproductive actions in a row (repeated or invalid calls, steps without an action), and two decider failures in a
row. When it stops without a released answer it returns no answer: nothing unchecked is ever shown.
Each step is kept in `trace` (action, reason, status, error code, seconds) for evaluation; a reviewed submission
also keeps why claims were withheld (check codes per claim, the repair feedback, the Judge's verdicts and reasons).
"""
import json
import logging
import time
from dataclasses import dataclass, field

import config
from app.services import llm_client
from app.services.agent import answer as agent_answer
from app.services.agent import tools as agent_tools
from app.services.agent.deciders import SUBMIT, Decider, Decision, Observation, Step, decider as make_decider
from app.services.agent.session import AgentSession, ToolCall
from app.services.calculator.engine import format_calculation_answer
from app.services.claim_checks import render_placeholders

logger = logging.getLogger(__name__)
UNPRODUCTIVE = {"repeated", "invalid_arguments", "no_action"}


@dataclass
class Limits:
    max_steps: int = config.AGENT_MAX_STEPS
    max_submissions: int = config.AGENT_MAX_SUBMISSIONS
    time_limit_sec: float = config.AGENT_TIME_LIMIT_SEC
    max_cost: float = config.AGENT_MAX_COST          # 0: no limit
    max_unproductive: int = 3


@dataclass
class AgentResult:
    status: str                       # answered | partly_answered | provisionally_answered | no_answer
    stop_reason: str                  # released | max_steps | max_submissions | time_limit | budget | stuck | decider_error
    answer: str = ""
    review: agent_answer.Review | None = None
    trace: list = field(default_factory=list)
    steps: int = 0
    tool_calls: int = 0
    submissions: int = 0
    seconds: float = 0.0
    usage: dict = field(default_factory=dict)
    decider: str = ""
    evidence: list = field(default_factory=list)   # law and reference of every record the tools fetched
    calculations: list = field(default_factory=list)   # the CalcRuns the answer shows


def render(session: AgentSession, review: agent_answer.Review) -> str:
    """Released claims in order, then the calculator's tables and the questions; nothing else."""
    parts = []
    for claim in review.released:
        cited = {c.evidence_id: session.records[c.evidence_id] for c in claim.citations if c.evidence_id in session.records}
        text = render_placeholders(claim.text, cited)
        parts.append(text + (f" (조건: {'; '.join(claim.conditions)})" if claim.conditions else ""))
    for claim in review.provisional:
        cited = {c.evidence_id: session.records[c.evidence_id] for c in claim.citations if c.evidence_id in session.records}
        parts.append(PROVISIONAL_HEADING + "\n" + render_placeholders(claim.text, cited)
                     + (f" (조건: {'; '.join(claim.conditions)})" if claim.conditions else "")
                     + f"\n- 확정되지 않은 이유: {review.open_points.get(claim.id, '')}\n" + PROVISIONAL_NOTE)
    for key in review.calculations:
        parts.append(format_calculation_answer(session.calculations[key]))
    if review.questions:
        parts.append("확인이 필요한 사실: " + ", ".join(review.questions))
    return "\n\n".join(parts)


PROVISIONAL_HEADING = "**잠정 결론 (공식 근거로 확정되지 않은 해석 의견)**"
PROVISIONAL_NOTE = ("- 이 결론은 인용한 조문의 문언만으로는 확정되지 않습니다. 해석례·심판례가 달리 판단했을 수 있으니, 신고·계약 전에 "
                    "세무 전문가나 과세관청에 확인하세요.")


def _usage_delta(before: dict) -> dict:
    after = llm_client.usage_totals()
    return {k: after.get(k, 0) - before.get(k, 0) for k in set(after) | set(before)}


def _submission_feedback(review: agent_answer.Review, left: int) -> tuple[str, str]:
    if review.status == "invalid":
        return "invalid_arguments", json.dumps({"problems": review.feedback, "submissions_left": left}, ensure_ascii=False)
    body = {"status": review.status, "released_claims": [c.id for c in review.released],
            "withheld": review.feedback, "submissions_left": left}
    if review.provisional:
        body["provisional_claims"] = [c.id for c in review.provisional]
        body["provisional_note"] = ("이 주장들은 근거가 결론을 확정하지 못해 '잠정 결론'으로만 표시됩니다. 해석례·조세심판원 결정·판례에서 "
                                    "뒷받침을 찾아 인용하면 확정 결론이 됩니다. 찾지 못해도 다시 제출할 때 이 주장을 빼지 마세요.")
    if review.status != "released":
        body["note"] = ("보류된 주장은 공개되지 않습니다. 남은 제출 횟수 안에서 근거를 더 찾거나 주장을 고쳐 다시 제출하세요. "
                        "다시 제출하지 않으면 지금까지 통과한 주장만 공개됩니다. 다시 제출할 때는 통과한 주장(released_claims)을 "
                        "그대로 포함하세요. 빼면 그 결론이 답에서 사라집니다.")
    return review.status, json.dumps(body, ensure_ascii=False)


def _better(review, best):
    """More released legal conclusions first: a submission that drops a checked conclusion and keeps only a summary
    of the sources is not an improvement, however clean it is (paid smoke 2026-12-03, gold-10-0412). Then more
    released claims, more calculations, fewer withheld claims; on a tie the later submission, which the model wrote
    after reading the feedback on the earlier one."""
    def rank(r):
        conclusions = sum(getattr(c, "kind", "") == "legal" for c in r.released)
        # A confirmed conclusion first, then a provisional one: either beats a submission that only describes the sources.
        return conclusions, len(r.provisional), len(r.released), len(r.calculations), -len(r.rejected)
    return best is None or rank(review) >= rank(best)


async def run_agent(query: str, *, user_id: str, history=None, decider: Decider | None = None,
                    limits: Limits | None = None, today=None) -> AgentResult:
    limits = limits or Limits()
    decider = decider or make_decider(config.AGENT_DECIDER)
    session = AgentSession(user_id=user_id, query=query, history=list(history or []),
                           **({"today": today} if today else {}))
    started, before = time.monotonic(), llm_client.usage_totals()
    steps: list[Step] = []
    trace, best, submissions, unproductive, failures = [], None, 0, 0, 0
    stop = "max_steps"

    for number in range(1, limits.max_steps + 1):
        if time.monotonic() - started > limits.time_limit_sec:
            stop = "time_limit"
            break
        if limits.max_cost and _usage_delta(before).get("cost", 0) >= limits.max_cost:
            stop = "budget"
            break
        clock = time.monotonic()
        try:
            decision = await decider.decide(session, steps)
            failures = 0
        except Exception as exc:
            failures += 1
            trace.append({"step": number, "action": None, "status": "decider_error", "error_code": type(exc).__name__,
                          "seconds": round(time.monotonic() - clock, 2)})
            if failures >= 2:
                stop = "decider_error"
                break
            continue
        if not decision.actions:
            unproductive += 1
            steps.append(Step(decision, []))
            trace.append({"step": number, "action": None, "reason": decision.reason, "status": "no_action",
                          "seconds": round(time.monotonic() - clock, 2)})
            if unproductive >= limits.max_unproductive:
                stop = "stuck"
                break
            continue
        observations, released = [], False
        for action in decision.actions:
            if action.name == SUBMIT:
                review = await agent_answer.review(session, action.arguments)
                session.calls.append(ToolCall(SUBMIT, {}, review.status))
                detail = {}
                if review.status != "invalid":
                    submissions += 1
                    detail = {"released_claims": [c.id for c in review.released], "withheld": review.rejected,
                              "provisional_claims": [c.id for c in review.provisional],
                              "feedback": review.feedback, "judge_error": review.judge_error,
                              "judgments": review.judgments}
                    if _better(review, best):
                        best = review
                else:
                    detail = {"problems": review.feedback}
                status, content = _submission_feedback(review, limits.max_submissions - submissions)
                released = review.status == "released"
                code = None
            else:
                result = await agent_tools.run_tool(session, action.name, action.arguments)
                status, content, code, detail = result.status, result.content, result.error_code, {}
            observations.append(Observation(action, status, content))
            trace.append({"step": number, "action": action.name, "arguments": action.arguments,
                          "reason": decision.reason, "status": status, "error_code": code,
                          "seconds": round(time.monotonic() - clock, 2), **detail})
            unproductive = unproductive + 1 if status in UNPRODUCTIVE else 0
            if released or submissions >= limits.max_submissions:
                break
        steps.append(Step(decision, observations))
        if released:
            stop = "released"
            break
        if submissions >= limits.max_submissions:
            stop = "max_submissions"
            break
        if unproductive >= limits.max_unproductive:
            stop = "stuck"
            break

    shown = best if best and (best.released or best.calculations or best.provisional) else None
    confirmed = shown is not None and any(getattr(c, "kind", "") == "legal" for c in shown.released)
    status = ("answered" if shown and shown.status == "released" else
              "provisionally_answered" if shown and shown.provisional and not confirmed else
              "partly_answered" if shown else "no_answer")
    result = AgentResult(
        status=status, stop_reason=stop, answer=render(session, shown) if shown else "", review=shown, trace=trace,
        steps=len(steps), tool_calls=sum(1 for c in session.calls if c.tool != SUBMIT), submissions=submissions,
        seconds=round(time.monotonic() - started, 2), usage=_usage_delta(before), decider=decider.name,
        evidence=[{"law_name": r.law_name, "reference": r.reference, "origin": r.origin}
                  for r in session.records.values()],
        calculations=[session.calculations[key] for key in shown.calculations] if shown else [])
    logger.info("[AGENT] decider=%s status=%s stop=%s steps=%d tools=%d submissions=%d seconds=%.1f",
                result.decider, result.status, result.stop_reason, result.steps, result.tool_calls,
                result.submissions, result.seconds)
    return result
