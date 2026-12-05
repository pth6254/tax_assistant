"""How often the agent's first conclusion agrees with the official reply, whether or not it was released.

gold_eval.py scores the answer that was shown. Most answers end as "no conclusion" because the release checks
withhold a conclusion the sources do not carry, so that score cannot tell a model that reasons well and is held
back from one that reasons badly and is rightly held back. This reads a finished agent run, takes each case's
first reviewed submission that states a legal conclusion (the draft), and has the same gold judge compare it with
the official reply. The cross table of draft outcome and release decision shows what the release boundary cost
(correct drafts withheld) and what it saved (wrong drafts withheld).

Paid: one judge call per case that has such a draft. Without --yes-paid it prints the plan and stops.

    python evaluation/draft_accuracy.py --results evaluation/runs/gold-agent/<name>
    python evaluation/draft_accuracy.py --results evaluation/runs/gold-agent/<name> --yes-paid

Writes <results>/drafts.jsonl and <results>/draft_summary.json. No answer is generated; nothing else is called.
"""
import argparse
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

DATASET = Path(__file__).resolve().parent / "datasets" / "interpretation_gold.json"
OUTCOMES = ("agree", "partial", "contradict", "no_conclusion", "error")


def draft_of(row: dict) -> dict | None:
    """The first reviewed submission with a legal claim: its legal claims' text and whether each was released."""
    for step in ((row.get("agent") or {}).get("trace") or []):
        if step.get("action") != "submit_answer" or step.get("status") == "invalid_arguments":
            continue
        legal = [c for c in (step.get("arguments") or {}).get("claims", []) if c.get("kind") == "legal"]
        if legal:
            released = set(step.get("released_claims") or [])
            return {"step": step["step"], "text": "\n\n".join(c["text"] for c in legal),
                    "released": all(c["id"] in released for c in legal),
                    "withheld_codes": sorted({code for c in legal for code in (step.get("withheld") or {}).get(c["id"], [])})}
    return None


def summarize(rows: list[dict]) -> dict:
    drafted = [r for r in rows if r["draft"]]
    table = {f"{'released' if released else 'withheld'}_{outcome}":
             sum(r["draft"]["released"] == released and r["draft_outcome"] == outcome for r in drafted)
             for released in (True, False) for outcome in OUTCOMES}
    concluded = [r for r in drafted if r["draft_outcome"] in ("agree", "partial", "contradict")]
    return {"cases": len(rows), "with_a_legal_draft": len(drafted),
            "draft_outcomes": {o: sum(r["draft_outcome"] == o for r in drafted) for o in OUTCOMES},
            "draft_accuracy_when_concluded": (round(sum(r["draft_outcome"] == "agree" for r in concluded) / len(concluded), 3)
                                              if concluded else None),
            "shown_outcomes": {o: sum(r["shown_outcome"] == o for r in rows) for o in OUTCOMES},
            "release_by_draft_outcome": {k: v for k, v in table.items() if v}}


async def run(results: Path, cases: dict, *, call=None) -> dict:
    from evaluation import gold_eval
    rows = []
    for row in map(json.loads, (results / "results.jsonl").open(encoding="utf-8")):
        draft = draft_of(row)
        judgement = (await gold_eval.judge(cases[row["id"]], draft["text"], call=call or gold_eval.call_judge)
                     if draft else None)
        rows.append({"id": row["id"], "repeat": row.get("repeat", 1), "official_verdict": row.get("official_verdict"),
                     "shown_outcome": row["outcome"], "draft": draft,
                     "draft_outcome": judgement["outcome"] if judgement else None, "draft_judge": judgement})
    (results / "drafts.jsonl").write_text("".join(json.dumps(r, ensure_ascii=False) + "\n" for r in rows), encoding="utf-8")
    summary = {"judge": gold_eval.judge_settings(), "summary": summarize(rows)}
    (results / "draft_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    return summary


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--results", required=True, type=Path)
    parser.add_argument("--dataset", default=str(DATASET))
    parser.add_argument("--yes-paid", action="store_true", help="실제 유료 판정 호출을 허용한다")
    args = parser.parse_args()
    rows = [json.loads(line) for line in (args.results / "results.jsonl").open(encoding="utf-8")]
    drafts = sum(draft_of(row) is not None for row in rows)
    print(json.dumps({"rows": len(rows), "with_a_legal_draft": drafts, "estimated_calls": drafts}, ensure_ascii=False))
    if not args.yes_paid:
        print("유료 호출 전이라 멈췄습니다. 실행하려면 --yes-paid를 붙이세요.")
        return
    cases = {c["id"]: c for c in json.loads(Path(args.dataset).read_text(encoding="utf-8"))["cases"]}

    async def go():
        from app.services.llm_client import close_llm_client
        try:
            return await run(args.results, cases)
        finally:
            await close_llm_client()
    print(json.dumps(asyncio.run(go()), ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
