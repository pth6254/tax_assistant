"""Agent mode of the chat calculation evaluation: replies are classified and scored like the workflow's (agent faked)."""
from types import SimpleNamespace

from evaluation import chat_flexibility as flex


def calc(params, tax, scenarios=()):
    return SimpleNamespace(params=params, result=SimpleNamespace(final_tax=tax), scenarios=scenarios)


def result(*, calculations=(), released=(), questions=(), stop="released", answer="답"):
    review = SimpleNamespace(released=list(released), questions=list(questions)) if (released or questions or calculations) else None
    return SimpleNamespace(review=review, calculations=list(calculations), answer=answer, stop_reason=stop, steps=3,
                           tool_calls=2, submissions=1, seconds=4.0, usage={"cost": 0.01},
                           trace=[{"action": "calculate", "status": "needs_input"},
                                  {"action": "calculate", "status": "repeated"}])


def test_agent_replies_map_to_the_workflow_kinds():
    assert flex.classify_agent(result(calculations=[calc({"gift_amount": 100}, 7)]))["kind"] == "amount"
    case = SimpleNamespace(label="거주 2년 이상", calculation=calc({"residence_years": 2}, 0))
    scen = flex.classify_agent(result(calculations=[calc({}, 0, scenarios=(case,))], questions=["거주기간"]))
    assert scen["kind"] == "scenarios" and scen["taxes"] == [0] and scen["asked"] == ["거주기간"]
    assert flex.classify_agent(result(questions=["취득가액"]))["kind"] == "ask_only"
    assert flex.classify_agent(result(released=["C1"], questions=["취득가액"]))["kind"] == "explain_ask"
    assert flex.classify_agent(result(released=["C1"]))["kind"] == "analysis"
    assert flex.classify_agent(result(stop="stuck", answer=""))["kind"] == "no_answer"


async def test_each_turn_sees_the_earlier_turns_and_repeats_report_all_k():
    case = {"id": "g1", "tool": "gift", "turns": ["아버지에게 증여받았어", "1억이야"],
            "expect": {"reply": "amount", "params": {"gift_amount": 100}, "final_tax": 7}}
    histories = []

    async def run(text, *, user_id, history):
        histories.append([m["content"] for m in history])
        if text == "1억이야":
            return result(calculations=[calc({"gift_amount": 100}, 7)])
        return result(questions=["증여 금액"], answer="증여 금액을 알려 주세요")

    turns = await flex.replay_agent(case, flex.CallCounter(True), run=run)
    assert histories == [[], ["아버지에게 증여받았어", "증여 금액을 알려 주세요"]]
    assert [t["kind"] for t in turns] == ["ask_only", "amount"]
    good = {"id": "g1", "expect": case["expect"], "turns": turns, "score": flex.score(case, turns)}
    bad_turns = turns[:1] + [{**turns[1], "kind": "no_answer", "params": [], "taxes": []}]
    bad = {"id": "g1", "expect": case["expect"], "turns": bad_turns, "score": flex.score(case, bad_turns)}
    assert good["score"]["reply_ok"] and good["score"]["tax_ok"] and not bad["score"]["reply_ok"]
    summary = flex.summarize([good, bad])
    assert summary["agent"]["repeats"] == 2 and summary["agent"]["reply_ok_all_k"] == "0/1"
    assert summary["agent"]["no_answer_turns"] == 1 and summary["agent"]["unproductive_action_rate"] == 0.5
    assert summary["agent"]["cost_total"] == 0.04
    assert "agent" not in flex.summarize([{**good, "turns": [{"kind": "amount", "params": [], "taxes": [7]}]}])
