"""Run the answer pipeline on official-answer questions and compare its conclusion with the official reply.

Each case goes through the real chat path (evaluation.auto_pipeline.observe_chat: question only, no history,
no stored conversation) with its own interpretation hidden from search. A judge model then reads the
question, the official reply and the system's answer and says whether the system's conclusion agrees,
contradicts, only partly agrees, or gives none. The answer's risk features are recorded with the outcome so
evaluation/abstention_calibration.py can choose a flagging threshold.

Paid: about 6-10 pipeline calls and 1 judge call per case. Without --yes-paid it prints the plan and stops.
Results are appended to <output>/results.jsonl, so a stopped run resumes where it ended.

    python evaluation/gold_eval.py --split dev --limit 10 --output evaluation/runs/gold/<name>
    python evaluation/gold_eval.py --split dev --limit 10 --output evaluation/runs/gold/<name> --yes-paid

--mode agent answers with the experimental agent loop (app/services/agent, ADR-084) instead of the chat path, on
the same cases, the same hidden interpretation and the same judge; each row adds the agent's steps, tool calls,
submissions, stop reason, provider-reported usage and decider. --repeat k answers every case k times (pass^k: the
share of cases whose k answers all agree with the official reply). Use one output folder per mode.
The agent's official interpretation search (search_interpretations, read_interpretation) is switched off here:
the questions are 법제처 replies, and hiding a case number hides that reply but not a later reply that restates
it. --live-interpretations leaves the tools on for a run whose summary is then labelled so.
--mode direct answers the way the chat did until 2026-09-27: one prompt over the search results, nothing checked
(evaluation/direct_answer.py). It shows what the release checks cost and what they save on the same cases.
--mode composed gathers the evidence with the agent's tools, writes one conclusion-first answer over it with the
old prompt and reports its checks without withholding anything (app/services/agent/compose.py).
--provisional lets the agent show a conclusion the sources do not settle as a labelled provisional opinion
(AGENT_PROVISIONAL); the summary then splits the outcomes by how the answer was shown (outcome_by_status).

GOLD_JUDGE_MODEL (an OpenRouter model id) sets a judge from another family than the answer model; without it
the judge is the service's answer_judge task and the report says so (same family judges are lenient).
"""
import argparse
import asyncio
import json
import os
import sys
import time
from pathlib import Path

os.environ.setdefault("LANGSMITH_TRACING", "false")
os.environ.setdefault("LANGCHAIN_TRACING_V2", "false")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import config  # noqa: E402

DATASET = Path(__file__).resolve().parent / "datasets" / "interpretation_gold.json"
OUTCOMES = ("agree", "partial", "contradict", "no_conclusion")
CALLS_PER_CASE = (7, 11)
DIRECT_CALLS_PER_CASE = (2, 2)   # one unchecked answer and the gold judge
COMPOSED_CALLS_PER_CASE = (4, 12)   # two to ten gathering decisions, one answer, the gold judge
# Agent mode: 3+ decisions (search, read, submit), 1 claim judge per submission, the gold judge; at most
# AGENT_MAX_STEPS decisions and AGENT_MAX_SUBMISSIONS judges.
AGENT_CALLS_PER_CASE = (5, config.AGENT_MAX_STEPS + config.AGENT_MAX_SUBMISSIONS + 1)

JUDGE_PROMPT = """너는 세무 답변 채점자다. 질문에 대한 공식 회답(법제처 법령해석, 정답)과 시스템 답변을 비교한다.
시스템 답변이 질문의 핵심 쟁점에 대해 내린 결론이 공식 회답의 결론과 같은지만 판정한다. 문체·길이·근거 조문 표기는 따지지 않는다.
- agree: 시스템 결론이 공식 회답과 같다.
- partial: 결론의 방향은 같지만 조건을 빠뜨렸거나 일부 쟁점만 같다, 또는 조건부로만 같은 결론을 낸다.
- contradict: 시스템 결론이 공식 회답과 반대이거나 양립할 수 없다.
- no_conclusion: 시스템이 판단을 보류했거나 이 쟁점에 대한 결론이 없다.
answer_quote에는 시스템 답변에서 결론을 담은 문장을 그대로 복사한다(no_conclusion이면 빈 문자열).
reason에는 한두 문장으로 판정 이유를 쓴다."""

JUDGE_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["outcome", "answer_quote", "reason"],
    "properties": {"outcome": {"type": "string", "enum": list(OUTCOMES)},
                   "answer_quote": {"type": "string"}, "reason": {"type": "string"}},
}


def judge_settings() -> dict:
    model = os.getenv("GOLD_JUDGE_MODEL", "").strip()
    answer_model = config.LLM_TASK_SETTINGS["answer"].model
    if model:
        return {"model": model, "provider": "openrouter", "same_family_as_answer": model.split("/")[0] == answer_model.split("/")[0]}
    judge = config.LLM_TASK_SETTINGS["answer_judge"]
    # The answer task can be pointed at another model (LLM_TASK_ANSWER_MODEL) while the judge stays.
    return {"model": judge.model, "provider": judge.provider,
            "same_family_as_answer": judge.model.split("/")[0] == answer_model.split("/")[0]}


async def call_judge(messages):
    model = os.getenv("GOLD_JUDGE_MODEL", "").strip()
    if not model:
        from app.services.llm_client import call_llm_structured
        return await call_llm_structured(messages, JUDGE_SCHEMA, temperature=0, max_tokens=1500, purpose="answer_judge")
    from app.services.inference.llm.factory import create_llm_provider
    provider = create_llm_provider("openrouter", base_url="https://openrouter.ai/api/v1", api_key=config.OPENROUTER_API_KEY,
                                   model=model, timeout=120, thinking=False)
    try:
        return await provider.structured(messages, JUDGE_SCHEMA, 0, 1500)
    finally:
        await provider.close()


def validate_judgement(result: dict, answer: str) -> dict:
    if result.get("outcome") not in OUTCOMES:
        raise ValueError("judge_outcome")
    quote = (result.get("answer_quote") or "").strip()
    if result["outcome"] != "no_conclusion" and (not quote or quote not in answer):
        raise ValueError("judge_quote_not_in_answer")
    return result


async def judge(case, answer, *, call=call_judge):
    if not answer.strip():
        return {"outcome": "no_conclusion", "answer_quote": "", "reason": "답변 없음"}
    messages = [{"role": "system", "content": JUDGE_PROMPT},
                {"role": "user", "content": json.dumps({"question": case["question"],
                                                        "official_answer": case["official_answer"],
                                                        "system_answer": answer}, ensure_ascii=False)}]
    for attempt in range(2):
        try:
            return validate_judgement(await call(messages), answer)
        except ValueError as error:
            if attempt:
                return {"outcome": "error", "answer_quote": "", "reason": str(error)}
            messages.append({"role": "user", "content": "answer_quote는 시스템 답변의 문장을 글자 그대로 복사해야 합니다. 다시 판정하세요."})


def key_article_found(case, observation) -> bool:
    wanted = {(a["law"], a["article"]) for a in case["key_articles"]}
    frames = observation.get("generation") or observation.get("contexts", [])
    found = {(r.get("law_name"), r.get("reference")) for frame in frames for r in frame.get("records", [])}
    return bool(wanted & found)


def figure_flags(verification) -> list[dict]:
    """Claims the figure check flagged, with the Judge's verdict on each (to measure wrong flags)."""
    verdicts = {row.get("claim_id"): row.get("verdict") for row in ((verification.get("judge") or {}).get("claims") or [])}
    return [{"claim_id": c["id"], "released": c.get("released"), "judge": verdicts.get(c["id"])}
            for c in verification.get("claims") or []
            if "figure_not_in_source" in (c.get("signals") or []) + (c.get("errors") or [])]


def record(case, observation, judgement, *, repeat=1) -> dict:
    from app.services.answer_risk import SCORES, risk_features
    verification = observation.get("verification") or {}
    agent = observation.get("agent")
    # The risk score reads the workflow's verification report; an agent answer has none of its fields.
    features = risk_features(verification) if verification and not agent and not observation.get("direct") else None
    abstained = verification.get("status") == "withheld" or not (observation.get("answer") or "").strip()
    outcome = "no_conclusion" if abstained else judgement["outcome"]
    coverage = verification.get("coverage") or {}
    return {
        "id": case["id"], "split": case["split"], "official_verdict": case["verdict"], "outcome": outcome,
        "judge": judgement, "status": verification.get("status"), "error": observation.get("error"),
        "elapsed_seconds": round(observation.get("elapsed_seconds") or 0, 1),
        "key_article_found": key_article_found(case, observation),
        "coverage": {key: (state or {}).get("status") for key, state in coverage.items()},
        "missing_requirements": [m for state in coverage.values()
                                 for m in (state or {}).get("missing_requirements", []) or []][:10],
        "risk_features": features,
        "risk_scores": {name: round(score(features), 4) for name, score in SCORES.items()} if features else None,
        "figure_flags": figure_flags(verification),
        "answer": observation.get("answer", ""),
        "repeat": repeat,
        **({"agent": agent} if agent else {}),
    }


def summarize(rows) -> dict:
    out = {}
    for split in sorted({r["split"] for r in rows}) + ["all"]:
        chosen = [r for r in rows if split in ("all", r["split"])]
        counts = {o: sum(r["outcome"] == o for r in chosen) for o in (*OUTCOMES, "error")}
        answered = counts["agree"] + counts["partial"] + counts["contradict"]
        flags = [f for r in chosen for f in r["figure_flags"]]
        out[split] = {
            "cases": len(chosen), **counts,
            "wrong_conclusion_rate": round(counts["contradict"] / len(chosen), 3) if chosen else None,
            "answer_rate": round(answered / len(chosen), 3) if chosen else None,
            "accuracy_when_answered": round(counts["agree"] / answered, 3) if answered else None,
            "key_article_recall": round(sum(r["key_article_found"] for r in chosen) / len(chosen), 3) if chosen else None,
            # How the answer was shown (answered, provisionally_answered, …) against how it was judged.
            "outcome_by_status": {status: {o: sum(r["outcome"] == o for r in chosen if str(r.get("status")) == status)
                                           for o in (*OUTCOMES, "error")}
                                  for status in sorted({str(r.get("status")) for r in chosen})},
            "figure_flags": len(flags),
            "figure_flags_on_supported_claims": sum(f["judge"] == "supported" for f in flags),
            "median_seconds": sorted(r["elapsed_seconds"] for r in chosen)[len(chosen) // 2] if chosen else None,
            **repeat_summary(chosen), **agent_summary(chosen),
        }
    return out


def repeat_summary(rows) -> dict:
    """pass^k: every one of a case's k answers agrees; pass@k: at least one does. Only when cases were repeated."""
    by_case = {}
    for row in rows:
        by_case.setdefault(row["id"], []).append(row["outcome"] == "agree")
    k = min((len(v) for v in by_case.values()), default=0)
    if k < 2:
        return {}
    return {"repeats": k, "pass_all_k": round(sum(all(v[:k]) for v in by_case.values()) / len(by_case), 3),
            "pass_any_k": round(sum(any(v[:k]) for v in by_case.values()) / len(by_case), 3)}


def agent_summary(rows) -> dict:
    """Steps, tool calls, unproductive actions, stop reasons and cost of agent-mode answers."""
    agents = [r["agent"] for r in rows if r.get("agent")]
    if not agents:
        return {}
    actions = [t for a in agents for t in a["trace"] if t.get("action")]
    costs = [a["usage"].get("cost") for a in agents if isinstance(a.get("usage", {}).get("cost"), (int, float))]
    stops = {}
    for a in agents:
        stops[a["stop_reason"]] = stops.get(a["stop_reason"], 0) + 1
    return {"agent": {
        "decider": sorted({a["decider"] for a in agents}),
        "mean_steps": round(sum(a["steps"] for a in agents) / len(agents), 2),
        "mean_tool_calls": round(sum(a["tool_calls"] for a in agents) / len(agents), 2),
        "mean_submissions": round(sum(a["submissions"] for a in agents) / len(agents), 2),
        "unproductive_action_rate": round(sum(t["status"] in {"repeated", "invalid_arguments", "no_action"}
                                              for t in actions) / len(actions), 3) if actions else None,
        "stuck_rate": round(stops.get("stuck", 0) / len(agents), 3),
        "stop_reasons": stops,
        "cost_total": round(sum(costs), 6) if costs else None,
        "cost_reported_for": len(costs),
    }}


async def observe_agent(question, *, run=None):
    """The agent loop's answer in the shape `record` reads, with its own metrics under "agent"."""
    if run is None:
        from app.services.agent.loop import run_agent as run
    start = time.perf_counter()
    try:
        result = await run(question, user_id="00000000-0000-0000-0000-000000000000")
    except Exception as exc:
        return {"answer": "", "verification": {"status": "withheld"}, "error": type(exc).__name__,
                "elapsed_seconds": time.perf_counter() - start, "agent": None}
    return {"answer": result.answer,
            "verification": {"status": "withheld" if result.status == "no_answer" else result.status},
            "contexts": [{"records": result.evidence}], "elapsed_seconds": result.seconds, "error": None,
            "agent": {"decider": result.decider, "status": result.status, "stop_reason": result.stop_reason,
                      "steps": result.steps, "tool_calls": result.tool_calls, "submissions": result.submissions,
                      "usage": result.usage, "trace": result.trace}}


async def observe_composed(question, *, run=None):
    """The composed answer in the shape `record` reads; its gathering steps go under "agent" like the agent's."""
    if run is None:
        from app.services.agent.compose import run_composed as run
    start = time.perf_counter()
    try:
        result = await run(question, user_id="00000000-0000-0000-0000-000000000000")
    except Exception as exc:
        return {"answer": "", "verification": {"status": "withheld"}, "error": type(exc).__name__, "direct": True,
                "elapsed_seconds": time.perf_counter() - start, "agent": None}
    return {"answer": result.answer, "verification": {"status": "unchecked" if result.answer else "withheld"},
            "contexts": [{"records": result.evidence}], "elapsed_seconds": result.seconds, "error": result.error,
            "direct": True,
            "agent": {"decider": "gather", "status": "answered" if result.answer else "no_answer",
                      "stop_reason": result.stop_reason, "steps": result.steps, "tool_calls": result.tool_calls,
                      "submissions": 0, "usage": result.usage, "trace": result.trace, "check": result.check}}


async def run(cases, output: Path, *, observe=None, call=call_judge, mode="workflow", repeat=1, live_interpretations=False,
              provisional=False):
    from app.services.llm_client import usage_totals
    from app.services.search.hybrid_search_service import EXCLUDED_INTERPRETATIONS
    if observe is None:
        if mode == "agent":
            observe = observe_agent
        elif mode == "direct":
            from evaluation.direct_answer import observe
        elif mode == "composed":
            observe = observe_composed
        else:
            from evaluation.auto_pipeline import observe_chat as observe
    output.mkdir(parents=True, exist_ok=True)
    path = output / "results.jsonl"
    done = ({(row["id"], row.get("repeat", 1)) for row in map(json.loads, path.open(encoding="utf-8"))}
            if path.exists() else set())
    live = bool(live_interpretations and config.AGENT_LIVE_INTERPRETATIONS)
    for index, case in enumerate(cases, 1):
        for attempt in range(1, repeat + 1):
            if (case["id"], attempt) in done:
                continue
            # The case's own reply and the replies on the same point (hide_with): each would hand the answer back.
            token = EXCLUDED_INTERPRETATIONS.set(frozenset({case["interpretation"], *case.get("hide_with", [])}))
            offered, config.AGENT_LIVE_INTERPRETATIONS = config.AGENT_LIVE_INTERPRETATIONS, live
            opinions, config.AGENT_PROVISIONAL = config.AGENT_PROVISIONAL, bool(provisional)
            before = usage_totals()
            try:
                observation = await observe(case["question"])
            finally:
                EXCLUDED_INTERPRETATIONS.reset(token)
                config.AGENT_LIVE_INTERPRETATIONS = offered
                config.AGENT_PROVISIONAL = opinions
            # Provider-reported tokens and cost of producing the answer (the gold judge's call is not included).
            answer_usage = {k: round(v - before.get(k, 0), 6) for k, v in usage_totals().items()}
            judgement = await judge(case, observation.get("answer") or "", call=call)
            row = {**record(case, observation, judgement, repeat=attempt), "mode": mode, "answer_usage": answer_usage}
            with path.open("a", encoding="utf-8") as file:
                file.write(json.dumps(row, ensure_ascii=False) + "\n")
            print(f"[{index}/{len(cases)}#{attempt}] {case['id']} {row['outcome']} status={row['status']} "
                  f"{row['elapsed_seconds']}s", flush=True)
    rows = [json.loads(line) for line in path.open(encoding="utf-8")]
    summary = {"judge": judge_settings(), "summary": summarize(rows), "generated_at": time.strftime("%Y-%m-%d %H:%M"),
               **({"live_interpretations": live, "provisional": bool(provisional)} if mode == "agent" else {}),
               **({"live_interpretations": live} if mode == "composed" else {})}
    (output / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    return summary


def select(dataset, split, limit, ids=()):
    cases = [c for c in dataset["cases"] if c["validity"] == "unchanged" and split in ("all", c["split"])]
    if ids:
        cases = [c for c in cases if c["id"] in ids]
    return cases[:limit] if limit else cases


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset", default=str(DATASET))
    parser.add_argument("--split", choices=["dev", "test", "all"], default="dev")
    parser.add_argument("--limit", type=int, default=0)
    parser.add_argument("--ids", nargs="*", default=[])
    parser.add_argument("--output", required=True)
    parser.add_argument("--mode", choices=["workflow", "agent", "direct", "composed"], default="workflow")
    parser.add_argument("--repeat", type=int, default=1, help="문항마다 답을 k번 받는다(pass^k)")
    parser.add_argument("--live-interpretations", action="store_true",
                        help="에이전트의 법제처 해석례 실시간 검색을 켠 채로 잰다(정답의 출처와 같은 자료라 기본은 끔)")
    parser.add_argument("--provisional", action="store_true",
                        help="에이전트가 근거로 확정되지 않은 결론을 '잠정 결론'으로 표시해 내보내게 한다")
    parser.add_argument("--yes-paid", action="store_true", help="실제 유료 모델 호출을 허용한다")
    args = parser.parse_args()
    if args.repeat < 1:
        parser.error("--repeat must be at least 1")
    cases = select(json.loads(Path(args.dataset).read_text(encoding="utf-8")), args.split, args.limit, set(args.ids))
    per_case = {"agent": AGENT_CALLS_PER_CASE, "direct": DIRECT_CALLS_PER_CASE,
                "composed": COMPOSED_CALLS_PER_CASE}.get(args.mode, CALLS_PER_CASE)
    plan = {"mode": args.mode, "cases": len(cases), "repeat": args.repeat, "answers": len(cases) * args.repeat,
            "estimated_calls": [len(cases) * args.repeat * n for n in per_case], "judge": judge_settings(),
            "answer_model": config.LLM_TASK_SETTINGS["agent" if args.mode == "agent" else "answer"].model,
            **({"decider": config.AGENT_DECIDER, "live_interpretations": args.live_interpretations,
                "provisional": args.provisional}
               if args.mode == "agent" else {})}
    print(json.dumps(plan, ensure_ascii=False))
    if not args.yes_paid:
        print("유료 호출 전이라 멈췄습니다. 실행하려면 --yes-paid를 붙이세요.")
        return

    async def go():
        from app.database import close_pool
        from app.services.embedding_service import close_http_client
        from app.services.llm_client import close_llm_client
        from app.services.search.bm25_search_service import warm_bm25_index
        # The service's own settings (Graph included: start Neo4j first when GRAPH_RAG_ENABLED is on).
        await warm_bm25_index()
        try:
            return await run(cases, Path(args.output), mode=args.mode, repeat=args.repeat,
                             live_interpretations=args.live_interpretations, provisional=args.provisional)
        finally:
            await close_llm_client()
            await close_http_client()
            await close_pool()
    print(json.dumps(asyncio.run(go()), ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
