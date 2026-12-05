"""Official-answer gold set, figure check, delegated provisions and calibrated abstention (no database, no model)."""
import json
from dataclasses import replace

import pytest

from app.services import answer_risk, claim_verification as claims
from app.services.evidence import context_from_records, digest, record_from_result
from app.services.legal_figures import amounts, percents, periods, unsupported_figures
from app.services.search import hybrid_search_service as search
from evaluation import abstention_calibration as calibration
from evaluation import build_interpretation_gold as gold
from evaluation import gold_eval
from tests.test_reliability_workflow import context, draft, source


# ── figures ────────────────────────────────────────────────────────────────────

def test_statute_and_plain_ways_of_writing_a_figure_are_the_same_figure():
    assert percents("100분의 20을 곱한 금액, 1천분의 5") == {20.0, 0.5}
    assert amounts("4천800만원 미만, 1억 2천만원, 8,000만 원, 48,000,000원") == {48_000_000, 120_000_000, 80_000_000}
    assert periods("3월 이내, 2년 이상 보유, 매년 6월 1일") == {(3, "개월"), (2, "년")}


def test_a_figure_missing_from_the_cited_text_and_the_question_is_reported():
    cited = "말일부터 3개월 이내에 신고하여야 한다. 산출세액의 100분의 3을 공제한다. 4천800만원 미만이면 면제한다."
    assert unsupported_figures("3개월 이내 신고, 3% 공제, 4,800만 원 미만 면제", cited) == []
    assert unsupported_figures("6개월 이내 신고하면 5% 공제", cited) == ["5%", "6개월"]
    assert unsupported_figures("2억원 이하", cited, query="재산이 2억원인데") == []
    # A rate table stored as an image cannot be read, so rates are not checked against it.
    assert unsupported_figures("최고 50%", '<img src="rate-table.jpg"> 세율') == []


def test_a_rate_the_cited_article_does_not_contain_is_a_signal_for_the_judge():
    ctx = context()
    result = claims.check_claims(draft(ctx, "조건 충족 시 세율 30%를 적용합니다."), ctx, "질문")
    assert "figure_not_in_source" in result["C1"]
    assert claims.CHECKS["figure_not_in_source"].gate == "signal"
    assert "figure_not_in_source" not in claims.blocking_codes(result["C1"])
    assert claims.check_claims(draft(ctx, "조건 충족 시 적용합니다."), ctx, "질문")["C1"] == []


# ── delegated provisions and hidden interpretations ────────────────────────────

def test_an_article_leaving_a_requirement_to_the_decree_points_at_decree_articles_citing_it():
    statute = source(content="제89조\n① … 대통령령으로 정하는 요건을 충족하는 주택", law_name="소득세법", article_no="제89조")
    decree = source(content="제154조\n① … 기획재정부령으로 정하는 서류", law_name="소득세법 시행령", article_no="제154조")
    plain = source(content="제12조\n① 비과세한다.", law_name="소득세법", article_no="제12조")
    targets = search.delegation_targets([statute, decree, plain])
    assert targets == {"소득세법 시행령": {"(?<![가-힣])법 제89조(?![의0-9])"},
                       "소득세법 시행규칙": {"(?<![가-힣])영 제154조(?![의0-9])"}}


@pytest.mark.asyncio
async def test_delegated_slots_go_to_decree_articles_never_to_interpretations(monkeypatch):
    # Interpretations sit under the law they apply ("소득세법 시행령", case number) and quote "법 제89조" too.
    def row(article_no, law_type, score):
        return {"id": 1, "content_hash": "h", "effective_date": "20260101", "in_force_since": "20260101",
                "law_name": "소득세법 시행령", "law_type": law_type, "tax_type": "소득세", "article_no": article_no,
                "article_title": "", "article_text": "법 제89조제1항제3호 …", "source_url": "", "similarity_score": score}

    class Conn:
        def __init__(self):
            self.sql = None

        async def fetch(self, sql, *args):
            self.sql = sql
            return [row("24-0588", "법령해석례", 0.9), row("제154조", "대통령령", 0.8)]

    conn = Conn()

    class Pool:
        def acquire(self):
            class Ctx:
                async def __aenter__(self):
                    return conn

                async def __aexit__(self, *exc):
                    return False
            return Ctx()

    async def get_pool():
        return Pool()

    monkeypatch.setattr(search, "get_pool", get_pool)
    statute = source(content="제89조\n① … 대통령령으로 정하는 요건을 충족하는 주택", law_name="소득세법", article_no="제89조")
    found = await search._delegated_articles([statute], [0.0] * 3, "ALL", 2)
    assert [(r.article_no, r.source_type) for r in found] == [("제154조", "regulation")]
    assert "law_type <> '법령해석례'" in conn.sql


def test_an_evaluation_run_hides_the_interpretation_its_question_came_from():
    kept = source(source_type="interpretation", article_no="21-0001")
    hidden = source(source_type="interpretation", article_no="21-0469")
    statute = source(article_no="제19조")
    assert search._visible([kept, hidden, statute]) == [kept, hidden, statute]
    token = search.EXCLUDED_INTERPRETATIONS.set(frozenset({"21-0469"}))
    try:
        assert search._visible([kept, hidden, statute]) == [kept, statute]
    finally:
        search.EXCLUDED_INTERPRETATIONS.reset(token)


# ── gold set construction ──────────────────────────────────────────────────────

INTERPRETATION = """[질의요지]
직장어린이집을 위탁하여 운영하는 경우1)1) 단서에 해당하지 않는 경우로 전제함
, 「지방세특례제한법」 제19조제1항에 따라 취득세 면제 결정을 할 수 있는지?

< 질의 배경 >
  민원인은 이견이 있어 법령해석을 요청함.

[회답]
이 사안의 경우 지방자치단체의 장은 취득세 면제 결정을 할 수 없습니다.

[이유]
「지방세특례제한법」 제19조제1항에서는 …"""


def test_the_official_reply_and_its_verdict_come_from_the_stored_interpretation():
    parts = gold.sections(INTERPRETATION)
    question = gold.clean_question(parts["질의요지"])
    assert "전제함" not in question and "질의 배경" not in question and question.endswith("있는지?")
    assert gold.verdict(question, parts["회답"]) == "no"
    assert gold.verdict(question, "이 경우 감면받을 수 있습니다.") == "yes"
    assert gold.verdict(question, "가. 질의 가에 대해 할 수 있습니다. 나. …") is None
    assert gold.verdict("과세표준의 범위", "과세표준은 취득가액입니다.") is None


def test_a_reply_holds_today_when_the_paragraph_it_turns_on_reads_the_same():
    old = "제19조(어린이집) ① 유치원등에 대해서는 면제한다. <개정 2019.12.31>\n② 종전 규정"
    new = "제19조(어린이집)\n① 유치원등에 대해서는 면제한다. <개정 2023.3.14>\n② 바뀐 규정"
    assert gold.provision_text(gold.paragraph_text(old, {1})) == gold.provision_text(gold.paragraph_text(new, {1}))
    assert gold.provision_text(gold.paragraph_text(old, {2})) != gold.provision_text(gold.paragraph_text(new, {2}))
    assert gold.paragraph_text(old, set()) == old            # no paragraph cited: the whole article
    assert gold.paragraph_text(old, {5}) == old              # a paragraph that does not exist: the whole article
    assert gold.split_of("21-0469") == gold.split_of("21-0469") in {"dev", "test"}


def test_archive_paragraph_marks_on_their_own_line_are_not_the_paragraph():
    # The law history archive writes "①\n①세무공무원은 …". Taking the bare mark made 국세기본법 제81조의10 (비밀유지 in
    # 2009, 장부 보관 금지 since 2010) compare as "①" == "①" and gold-09-0365 count as unchanged.
    secrecy = "제81조의10 (비밀유지)\n①\n①세무공무원은 과세정보를 타인에게 제공하여서는 아니된다.\n②\n② 종전"
    records = "제81조의10(장부ㆍ서류 보관 금지)\n①\n① 세무공무원은 장부를 임의로 보관할 수 없다.\n②\n② 반환"
    assert gold.paragraph_text(secrecy, {1}).startswith("①세무공무원은 과세정보")
    assert gold.provision_text(gold.paragraph_text(secrecy, {1})) != gold.provision_text(gold.paragraph_text(records, {1}))


def test_a_reply_that_names_an_item_holds_while_that_item_reads_the_same():
    old = ("제20조(근로소득)\n①\n① 근로소득은 다음 각 호의 소득으로 한다.\n1. 근로를 제공함으로써 받는 봉급 <개정 2010.1.1>\n"
           "가. 세부 항목\n2. 종전 상여\n3의2. 종전 수당\n②\n② 종전 공제")
    new = ("제20조(근로소득)\n①\n① 근로소득은 다음 각 호의 소득으로 한다.\n1. 근로를 제공함으로써 받는 봉급 <개정 2024.1.1>\n"
           "가. 세부 항목\n2. 바뀐 상여\n3의2. 바뀐 수당\n②\n② 바뀐 공제")

    def same(units):
        return gold.provision_text(gold.cited_text(old, units)) == gold.provision_text(gold.cited_text(new, units))
    assert gold.item_text(gold.paragraph_text(old, {1}), "1") == "1. 근로를 제공함으로써 받는 봉급 <개정 2010.1.1>\n가. 세부 항목"
    assert same({(1, "1")}) and not same({(1, "2")}) and not same({(1, "3의2")})
    assert not same({(1, None)}) and not same({(1, "1"), (2, None)}) and not same(set())   # paragraph or article cited
    assert not same({(1, "9")})                       # an item the text does not show: the whole paragraph decides
    assert not same({(1, "1"), (None, None)})         # the article is also cited without a unit: the whole article
    assert [gold.unit_level(u) for u in (set(), {(1, None)}, {(1, "1")}, {(1, "1"), (2, None)})] == [
        "article", "paragraph", "item", "paragraph"]
    cite = gold.CITE.search("「소득세법」 제20조제1항제3호의2에 따른 소득")
    assert (cite["art"], cite["para"], cite["item"], cite["branch"]) == ("제20조", "1", "3", "2")


# ── evaluation run (fake pipeline and judge) ───────────────────────────────────

CASE = {"id": "gold-21-0469", "interpretation": "21-0469", "split": "dev", "question": "면제할 수 있는지?",
        "official_answer": "할 수 없습니다.", "verdict": "no",
        "key_articles": [{"law": "지방세특례제한법", "article": "제19조"}], "validity": "unchanged"}


def verification(status="limited", uncovered=1):
    return {"status": status, "metrics": {"claims_total": 4, "claims_withheld": 1, "issues_total": 2, "issues_answered": 2},
            "claims": [{"id": "C1", "released": True, "signals": ["figure_not_in_source"]},
                       {"id": "C2", "released": True}],
            "coverage": {"I1": {"status": "missing" if uncovered else "sufficient",
                                "missing_requirements": ["지방세특례제한법 시행령 제8조"]},
                         "I2": {"status": "sufficient"}},
            "judge": {"claims": [{"claim_id": "C1", "verdict": "supported"}], "missing_issue_ids": []}}


@pytest.mark.asyncio
async def test_each_case_is_run_with_its_interpretation_hidden_and_judged_against_the_reply(tmp_path):
    seen = []

    async def observe(question):
        seen.append(search.EXCLUDED_INTERPRETATIONS.get())
        return {"answer": "면제 결정을 할 수 있습니다.", "verification": verification(),
                "contexts": [{"records": [{"law_name": "지방세특례제한법", "reference": "제19조"}]}], "elapsed_seconds": 3}

    async def call(messages):
        return {"outcome": "contradict", "answer_quote": "면제 결정을 할 수 있습니다.", "reason": "반대"}

    summary = await gold_eval.run([CASE], tmp_path, observe=observe, call=call)
    assert seen == [frozenset({"21-0469"})] and search.EXCLUDED_INTERPRETATIONS.get() == frozenset()
    row = json.loads((tmp_path / "results.jsonl").read_text(encoding="utf-8"))
    assert row["outcome"] == "contradict" and row["key_article_found"] and row["coverage"]["I1"] == "missing"
    assert row["missing_requirements"] == ["지방세특례제한법 시행령 제8조"]
    assert row["figure_flags"] == [{"claim_id": "C1", "released": True, "judge": "supported"}]
    assert summary["summary"]["dev"]["wrong_conclusion_rate"] == 1.0
    assert summary["summary"]["dev"]["figure_flags_on_supported_claims"] == 1
    # Already recorded cases are not run (or paid for) again.
    await gold_eval.run([CASE], tmp_path, observe=None, call=None)


@pytest.mark.asyncio
async def test_a_judge_quote_that_is_not_in_the_answer_is_not_accepted():
    async def invented(messages):
        return {"outcome": "agree", "answer_quote": "답변에 없는 문장", "reason": "-"}
    result = await gold_eval.judge(CASE, "면제 결정을 할 수 없습니다.", call=invented)
    assert result["outcome"] == "error"
    assert (await gold_eval.judge(CASE, "", call=invented))["outcome"] == "no_conclusion"


# ── risk score and calibration ─────────────────────────────────────────────────

def test_the_risk_score_reads_only_the_verification_report(monkeypatch):
    features = answer_risk.risk_features(verification())
    assert features["uncovered"] == 0.5 and features["withheld"] == 0.25 and features["flagged"] == 0.5
    monkeypatch.setattr(answer_risk.config, "ANSWER_RISK_THRESHOLD", None)
    report = verification()
    assert answer_risk.apply_risk_policy("본문", report) == "본문" and report["risk"]["flagged"] is False
    monkeypatch.setattr(answer_risk.config, "ANSWER_RISK_THRESHOLD", 0.1)
    monkeypatch.setattr(answer_risk.config, "ANSWER_RISK_ACTION", "notice")
    assert answer_risk.apply_risk_policy("본문", report).startswith(answer_risk.RISK_NOTICE)
    monkeypatch.setattr(answer_risk.config, "ANSWER_RISK_ACTION", "hold")
    assert answer_risk.apply_risk_policy("본문", verification()) == answer_risk.RISK_HOLD
    low = verification(status="checked", uncovered=0)
    low["metrics"]["claims_withheld"], low["claims"][0]["signals"] = 0, []
    assert answer_risk.apply_risk_policy("본문", low) == "본문"


def rows(split, outcomes_scores):
    return [{"split": split, "outcome": o, "risk_scores": {"combined": s, "uncovered": 0.5}} for o, s in outcomes_scores]


def test_the_threshold_bounds_delivered_wrong_conclusions_on_the_development_split():
    dev = rows("dev", [("agree", 0.0)] * 30 + [("agree", 0.2)] * 10 + [("contradict", 0.6)] * 8 + [("agree", 0.6)] * 2)
    test = rows("test", [("agree", 0.0)] * 10 + [("contradict", 0.7)] * 3)
    result = calibration.calibrate(dev + test, alpha=0.1)
    assert result["score"] == "combined" and result["auc_dev"]["uncovered"] == 0.5
    assert result["threshold"] == 0.2
    assert result["dev"]["wrong_delivered"] == 0 and result["dev"]["wrong_before"] == 8
    assert result["test"]["wrong_delivered"] == 0 and result["test"]["delivered_without_notice"] == 10
    # Too few development cases for the requested alpha: no threshold is claimed.
    assert calibration.calibrate(rows("dev", [("agree", 0.0)] * 5), alpha=0.1)["threshold"] is None


@pytest.mark.asyncio
async def test_the_gold_run_keeps_the_agents_interpretation_search_off_unless_asked(tmp_path, monkeypatch):
    from app.services.agent import tools
    monkeypatch.setattr(gold_eval.config, "AGENT_LIVE_INTERPRETATIONS", True)
    offered = []

    async def observe(question):
        offered.append("search_interpretations" in tools.available())
        return {"answer": "할 수 없습니다.", "verification": {"status": "answered"}, "contexts": [], "elapsed_seconds": 1,
                "agent": {"decider": "json", "status": "answered", "stop_reason": "released", "steps": 1, "tool_calls": 0,
                          "submissions": 1, "usage": {}, "trace": []}}

    async def call(messages):
        return {"outcome": "agree", "answer_quote": "할 수 없습니다.", "reason": "-"}

    hidden = await gold_eval.run([CASE], tmp_path / "off", observe=observe, call=call, mode="agent")
    shown = await gold_eval.run([CASE], tmp_path / "on", observe=observe, call=call, mode="agent", live_interpretations=True)
    assert offered == [False, True] and (hidden["live_interpretations"], shown["live_interpretations"]) == (False, True)
    assert gold_eval.config.AGENT_LIVE_INTERPRETATIONS is True   # restored after each question


@pytest.mark.asyncio
async def test_agent_mode_repeats_each_case_and_reports_pass_k_and_agent_metrics(tmp_path):
    answers = iter(["할 수 없습니다.", "할 수 있습니다.", "할 수 없습니다."])

    async def observe(question):
        return {"answer": next(answers), "verification": {"status": "answered"},
                "contexts": [{"records": [{"law_name": "지방세특례제한법", "reference": "제19조"}]}],
                "elapsed_seconds": 2,
                "agent": {"decider": "json", "status": "answered", "stop_reason": "released", "steps": 3,
                          "tool_calls": 2, "submissions": 1, "usage": {"cost": 0.01},
                          "trace": [{"action": "search_law", "status": "ok"},
                                    {"action": "search_law", "status": "repeated"}]}}

    async def call(messages):
        quote = json.loads(messages[-1]["content"])["system_answer"]
        return {"outcome": "agree" if quote == "할 수 없습니다." else "contradict", "answer_quote": quote, "reason": "-"}

    summary = await gold_eval.run([CASE], tmp_path, observe=observe, call=call, mode="agent", repeat=2)
    rows = [json.loads(line) for line in (tmp_path / "results.jsonl").open(encoding="utf-8")]
    assert [(r["repeat"], r["mode"]) for r in rows] == [(1, "agent"), (2, "agent")]
    assert rows[0]["risk_features"] is None and rows[0]["key_article_found"] and rows[0]["agent"]["steps"] == 3
    dev = summary["summary"]["dev"]
    assert dev["repeats"] == 2 and dev["pass_all_k"] == 0.0 and dev["pass_any_k"] == 1.0
    assert dev["agent"]["mean_steps"] == 3 and dev["agent"]["unproductive_action_rate"] == 0.5
    assert dev["agent"]["stop_reasons"] == {"released": 2} and dev["agent"]["cost_total"] == 0.02
    assert summary["live_interpretations"] is False
    # A third repeat runs only the missing attempt.
    await gold_eval.run([CASE], tmp_path, observe=observe, call=call, mode="agent", repeat=3)
    assert len((tmp_path / "results.jsonl").read_text(encoding="utf-8").splitlines()) == 3


@pytest.mark.asyncio
async def test_an_agent_failure_is_recorded_as_no_answer():
    async def broken(question, *, user_id):
        raise RuntimeError("down")
    observation = await gold_eval.observe_agent("질문", run=broken)
    assert observation["answer"] == "" and observation["error"] == "RuntimeError" and observation["agent"] is None


def test_replies_on_the_same_point_are_hidden_together():
    from datetime import date
    replies = {
        "18-0542": ("해양수산부 - 수산물 유통이력 신고 대상(「수산물 유통의 관리 및 지원에 관한 법률」 제31조 관련)",
                    {("관세법", "제240조의2")}, date(2018, 11, 1)),
        "18-0610": ("관세청 - 유통이력 신고 의무의 적용 법률(「관세법」 제240조의2 관련)", {("관세법", "제240조의2")}, date(2018, 12, 20)),
        "22-0850": ("경기도 남양주시 - 지방자치단체가 건축주인 경우 건축협의 여부(「건축법」 제29조 등 관련)", set(), date(2022, 12, 19)),
        "22-0851": ("경기도 구리시 - 지방자치단체가 건축주인 경우 건축협의 여부(「건축법」 제29조 등 관련)", set(), None),
        "10-0075": ("국민권익위원회 - 부당해고기간의 임금 상당액", {("관세법", "제240조의2")}, date(2010, 4, 23)),
    }
    together = gold.siblings(replies)
    assert together["18-0542"] == ["18-0610"] and together["18-0610"] == ["18-0542"]   # same article, weeks apart
    assert together["22-0850"] == ["22-0851"]                                         # the same title, another requester
    assert together["10-0075"] == []                                                  # same article, years apart


@pytest.mark.asyncio
async def test_the_gold_run_hides_the_sibling_replies_with_the_case(tmp_path):
    seen = []

    async def observe(question):
        seen.append(search.EXCLUDED_INTERPRETATIONS.get())
        return {"answer": "할 수 없습니다.", "verification": {"status": "answered"}, "contexts": [], "elapsed_seconds": 1}

    async def call(messages):
        return {"outcome": "agree", "answer_quote": "할 수 없습니다.", "reason": "-"}

    await gold_eval.run([{**CASE, "hide_with": ["21-0470", "21-0471"]}], tmp_path, observe=observe, call=call)
    assert seen == [frozenset({CASE["interpretation"], "21-0470", "21-0471"})]


@pytest.mark.asyncio
async def test_draft_accuracy_scores_the_first_conclusion_whether_or_not_it_was_released(tmp_path):
    from evaluation import draft_accuracy

    def submit(step, kind, text, released, withheld=None, status="withheld"):
        return {"step": step, "action": "submit_answer", "status": status, "released_claims": ["C1"] if released else [],
                "withheld": withheld or {}, "arguments": {"claims": [{"id": "C1", "kind": kind, "text": text}]}}
    rows = [
        {"id": "a", "outcome": "no_conclusion", "official_verdict": "no", "agent": {"trace": [
            {"step": 1, "action": "search_law", "status": "ok"},
            {"step": 2, "action": "submit_answer", "status": "invalid_arguments", "arguments": {"claims": [{"id": "C1", "kind": "legal", "text": "형식 오류"}]}},
            submit(3, "legal", "제외되지 않습니다.", False, {"C1": ["semantic_check_not_passed"]}),
            submit(4, "source_summary", "단정할 수 없습니다.", True, status="released")]}},
        {"id": "b", "outcome": "no_conclusion", "official_verdict": "no", "agent": {"trace": [
            submit(1, "legal", "해당합니다.", False, {"C1": ["semantic_check_not_passed"]})]}},
        {"id": "c", "outcome": "agree", "official_verdict": "no", "agent": {"trace": [submit(1, "legal", "아니요.", True, status="released")]}},
        {"id": "d", "outcome": "no_conclusion", "official_verdict": "yes", "agent": {"trace": [
            submit(1, "source_summary", "조문 요약", True, status="released")]}},
    ]
    (tmp_path / "results.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    asked = []

    async def call(messages):
        answer = json.loads(messages[-1]["content"])["system_answer"]
        asked.append(answer)
        return {"outcome": "contradict" if answer == "해당합니다." else "agree", "answer_quote": answer, "reason": "-"}

    summary = (await draft_accuracy.run(tmp_path, {i: {**CASE, "id": i} for i in "abcd"}, call=call))["summary"]
    assert asked == ["제외되지 않습니다.", "해당합니다.", "아니요."]   # the first readable legal submission; none for d
    assert summary["with_a_legal_draft"] == 3 and summary["draft_outcomes"]["agree"] == 2 and summary["draft_outcomes"]["contradict"] == 1
    assert summary["draft_accuracy_when_concluded"] == 0.667
    assert summary["release_by_draft_outcome"] == {"released_agree": 1, "withheld_agree": 1, "withheld_contradict": 1}
    assert draft_accuracy.draft_of(rows[0])["withheld_codes"] == ["semantic_check_not_passed"]


@pytest.mark.asyncio
async def test_the_direct_mode_answers_with_the_old_single_prompt_and_checks_nothing(tmp_path):
    from evaluation import direct_answer
    seen = {}

    async def find(queries, law_filter, user_id="", original_query=""):
        seen["search"] = (queries, law_filter, original_query)
        return [source(law_name="지방세특례제한법", article_no="제19조", content="제19조 [어린이집] 면제한다.")]

    async def write(prompt):
        seen["prompt"] = prompt
        return "## 1. 💡 결론\n할 수 없습니다."

    observation = await direct_answer.observe(CASE["question"], search=find, generate=write)
    system, user = seen["prompt"]
    assert "## 1. 💡 결론" in system["content"] and system["content"].startswith("당신은 대한민국 세무 법령 전문 AI 어시스턴트입니다.")
    assert user["content"].startswith("[검색된 세무 법령 자료]\n[출처: ") and user["content"].endswith("[사용자 질문]\n" + CASE["question"])
    assert seen["search"] == ([CASE["question"]], "ALL", CASE["question"])
    assert observation["verification"] == {"status": "unchecked"} and observation["answer"].endswith("할 수 없습니다.")

    async def call(messages):
        return {"outcome": "agree", "answer_quote": "할 수 없습니다.", "reason": "-"}

    async def observe(question):
        return await direct_answer.observe(question, search=find, generate=write)
    summary = await gold_eval.run([CASE], tmp_path, observe=observe, call=call, mode="direct")
    row = json.loads((tmp_path / "results.jsonl").read_text(encoding="utf-8"))
    assert (row["outcome"], row["status"], row["mode"], row["risk_features"]) == ("agree", "unchecked", "direct", None)
    assert row["key_article_found"] and summary["summary"]["dev"]["outcome_by_status"]["unchecked"]["agree"] == 1

    async def broken(prompt):
        raise RuntimeError("provider down")
    failed = await direct_answer.observe("질문", search=find, generate=broken)
    assert failed["answer"] == "" and failed["error"] == "RuntimeError" and failed["verification"]["status"] == "withheld"


@pytest.mark.asyncio
async def test_the_plain_search_path_hides_the_evaluated_reply_too(monkeypatch):
    """The first direct-mode run agreed on 18 of 19 questions: the hidden reply was the top hit of this path."""
    own = source(source_type="interpretation", article_no="21-0469", law_name="지방세특례제한법")
    other = source(source_type="interpretation", article_no="21-0001", law_name="지방세특례제한법")
    statute = source(article_no="제19조", law_name="지방세특례제한법")

    async def embed(texts):
        return [[0.0] * 3 for _ in texts]

    async def everything(vector, law_filter, count, user_id):
        return [own, statute, other]

    async def no_direct_hit(query, law_filter):
        return None

    async def unchanged(results, query):
        return results
    monkeypatch.setattr(search, "embed_texts", embed)
    monkeypatch.setattr(search, "_search_all", everything)
    monkeypatch.setattr(search, "_lookup_referenced_article", no_direct_hit)
    monkeypatch.setattr(search, "expand_graph", unchanged)
    token = search.EXCLUDED_INTERPRETATIONS.set(frozenset({"21-0469"}))
    try:
        one = await search.hybrid_search(["질문"], "ALL", user_id="u", original_query="질문")
        several = await search.hybrid_search(["질문", "다른 표현"], "ALL", user_id="u", original_query="질문")
    finally:
        search.EXCLUDED_INTERPRETATIONS.reset(token)
    assert "21-0469" not in [r.article_no for r in one] and "21-0469" not in [r.article_no for r in several]
    assert {"21-0001", "제19조"} <= {r.article_no for r in one}
    assert "21-0469" in [r.article_no for r in await search.hybrid_search(["질문"], "ALL", user_id="u", original_query="질문")]
