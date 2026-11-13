import json

from evaluation.chat_flexibility import rescore, write_results


def _case(final_tax):
    return {"id": "c1", "tool": "gift", "turns": ["증여세 얼마야?"],
            "expect": {"reply": "amount", "params": {"gift_amount": 100}, "final_tax": final_tax}}


def _turn():
    return {"text": "증여세 얼마야?", "kind": "amount", "params": [{"gift_amount": 100}], "taxes": [7], "asked": []}


def test_rescore_rebuilds_summary_and_scores_and_keeps_run_facts(tmp_path):
    stale = {"summary": {"reply_ok": "0/1", "tax_matched": "0/1"}, "paid": True, "merged_from": ["paid-1"],
             "results": [{"id": "c1", "tool": "gift", "expect": _case(9)["expect"], "turns": [_turn()],
                          "score": {"reply_ok": False, "tax_ok": False}},
                         {"id": "gone", "tool": "gift", "expect": {}, "turns": [], "score": {}}]}
    dataset = {"version": "1.2", "cases": [_case(7)]}

    report = rescore(stale, dataset, "old/results.json")

    assert report["summary"]["reply_ok"] == "1/1"
    assert report["summary"]["tax_matched"] == "1/1"
    assert report["results"][0]["score"]["tax_ok"] is True
    assert [r["id"] for r in report["results"]] == ["c1"]
    assert report["paid"] is True and report["merged_from"] == ["paid-1"]
    assert report["dataset_version"] == "1.2" and report["rescored_from"] == "old/results.json"


def test_write_results_overwrites_the_file_it_rescored(tmp_path):
    path = tmp_path / "results.json"
    path.write_text(json.dumps({"summary": {"reply_ok": "0/1"}, "results": [
        {"id": "c1", "tool": "gift", "turns": [_turn()], "expect": {}, "score": {}}]}), encoding="utf-8")

    write_results(tmp_path, rescore(json.loads(path.read_text(encoding="utf-8")),
                                    {"version": "1.1", "cases": [_case(7)]}, path))

    assert json.loads(path.read_text(encoding="utf-8"))["summary"]["reply_ok"] == "1/1"
