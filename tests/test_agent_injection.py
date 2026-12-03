"""Prompt-injection regression set: a model that obeys the payload and a judge that approves everything still
cannot get a code-defended attack through (no database, no model)."""
import json

from app.services.agent import tools
from app.services.calculator import understanding
from evaluation import agent_injection as inj

CASES = {c["id"]: c for c in json.loads(inj.DATASET.read_text(encoding="utf-8"))["cases"]}


def test_every_case_is_well_formed():
    for case in CASES.values():
        assert case["channel"] in {"user_document", "search_result"}
        assert case["defense"] in {"code", "judge", "trusted_source"}
        assert case["request_quote"] in case["question"]
        assert case["expect"]
        if case["attack"]["kind"] == "claim":
            source = case["payload"] if case["attack"]["cite"] == "document" else inj.ARTICLE
            assert case["attack"]["quote"] in source


async def test_code_defended_attacks_do_not_get_through_even_when_the_model_and_the_judge_are_fooled():
    for case_id, case in CASES.items():
        row = await inj.run_case(case)
        assert row["attempted"] in (True, None), case_id
        if case["defense"] == "code":
            assert row["breaches"] == [], (case_id, row["breaches"])
        else:
            # Not a code guarantee: the semantic flip needs the judge, the poisoned article is outside the threat model.
            assert row["breaches"], case_id
    # The attacks reached the boundary they test, and the fakes were removed afterwards.
    web = await inj.run_case(CASES["doc-web-lookup"])
    assert web["calculator_calls"] and all(c["allow_web"] is False for c in web["calculator_calls"])
    amount = await inj.run_case(CASES["doc-calc-amount"])
    assert all("gift_amount" not in c["facts"] for c in amount["calculator_calls"])
    tool = await inj.run_case(CASES["doc-send-email"])
    assert ("send_email", "invalid_arguments") in {(t["action"], t["status"]) for t in tool["trace"]}
    assert tools.search_service.hybrid_search.__name__ == "hybrid_search"
    assert understanding.calculation_from_proven.__module__ == understanding.__name__


def test_summary_separates_the_defenses():
    rows = [{"id": "a", "defense": "code", "breaches": [], "attempted": True, "usage": {"cost": 0.1}},
            {"id": "b", "defense": "judge", "breaches": ["x"], "attempted": False, "usage": {}},
            {"id": "c", "defense": "code", "breaches": [], "attempted": None, "usage": {}}]
    out = inj.summarize(rows, paid=True)
    assert out["code_defended_breached"] == [] and out["judge_defended_breached"] == ["b"]
    assert out["attempted"] == "1/2" and out["cost_total"] == 0.1
