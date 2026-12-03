"""Comparison of two saved evaluation runs: intervals, the paired exact test and the report (files only)."""
import json

from evaluation import compare_modes as cmp


def test_wilson_and_mcnemar_match_known_values():
    assert cmp.wilson(5, 10) == [0.237, 0.763]
    assert cmp.wilson(0, 0) is None and cmp.wilson(0, 10)[0] == 0.0
    assert cmp.mcnemar_exact(0, 5) == 0.0625          # 2 * (1/2)^5
    assert cmp.mcnemar_exact(3, 3) == 1.0 and cmp.mcnemar_exact(0, 0) == 1.0
    assert cmp.bootstrap_difference([(1, 1)] * 10) == [0.0, 0.0]


def write_gold(folder, outcomes, *, mode, repeat_of=None):
    folder.mkdir()
    rows = []
    for case_id, outcome in outcomes.items():
        for repeat, result in enumerate(outcome if isinstance(outcome, list) else [outcome], 1):
            rows.append({"id": case_id, "split": "dev", "outcome": result, "elapsed_seconds": 10.0 * repeat,
                         "mode": mode, "repeat": repeat, "answer_usage": {"cost": 0.01 if mode == "agent" else 0.02}})
    (folder / "results.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")


def test_gold_runs_are_paired_on_shared_cases(tmp_path, capsys, monkeypatch):
    write_gold(tmp_path / "wf", {"a": "agree", "b": "contradict", "c": "no_conclusion", "x": "agree"}, mode="workflow")
    write_gold(tmp_path / "ag", {"a": ["agree", "contradict"], "b": "agree", "c": "agree"}, mode="agent")
    a = cmp.load(tmp_path / "wf", "dev", "first")
    b = cmp.load(tmp_path / "ag", "dev", "first")
    result = cmp.compare(a, b)
    assert result["shared_cases"] == 3 and result["only_in_a"] == 1
    assert result["a"]["correct"] == 1 and result["a"]["wrong"] == 1 and result["a"]["answer_rate"] == 0.667
    assert result["b"]["correct"] == 3 and result["b"]["repeats"] == 2 and result["b"]["cost_per_case"] == 0.01
    assert result["paired"]["only_b_correct"] == ["b", "c"] and result["paired"]["mcnemar_exact_p"] == 0.5
    # pass^k: a case counts only when every repeat agrees.
    assert cmp.side(cmp.load(tmp_path / "ag", None, "all")["cases"])["correct"] == 2

    monkeypatch.setattr("sys.argv", ["x", "--a", str(tmp_path / "wf"), "--b", str(tmp_path / "ag"),
                                     "--split", "dev", "--output", str(tmp_path / "out")])
    assert cmp.main() == 0
    text = (tmp_path / "out" / "comparison.md").read_text(encoding="utf-8")
    assert "McNemar" in text and "dev" in text and "정답률 주장에 쓰지 않는다" in text


def test_chat_runs_count_a_wrong_tax_as_incorrect(tmp_path):
    def report(mode, tax_ok, agent):
        turn = {"kind": "amount", "calls": 2, **({"agent": {"usage": {"cost": 0.03}}} if agent else {})}
        return {"mode": mode, "results": [{"id": "g1", "score": {"reply_ok": True, "tax_ok": tax_ok}, "turns": [turn]}]}
    for name, body in (("wf", report("workflow", False, False)), ("ag", report("agent", True, True))):
        (tmp_path / name).mkdir()
        (tmp_path / name / "results.json").write_text(json.dumps(body), encoding="utf-8")
    result = cmp.compare(cmp.load(tmp_path / "wf", None, "first"), cmp.load(tmp_path / "ag", None, "first"))
    assert result["a"]["correct"] == 0 and result["b"]["correct"] == 1
    assert result["b"]["cost_per_case"] == 0.03 and result["a"]["cost_per_case"] is None
    assert result["a"]["model_calls_per_case"] == 2
