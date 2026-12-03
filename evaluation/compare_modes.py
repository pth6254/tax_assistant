"""Compare two evaluation runs on the same cases (workflow vs agent, or two deciders). Reads saved results only: free.

Gold runs (`gold_eval.py`, results.jsonl): a case counts as correct when the judge says the answer agrees with the
official reply, and as a wrong conclusion when it contradicts it. Chat calculation runs (`chat_flexibility.py`,
results.json): correct is `reply_ok` (and, where the case has an expected tax, `tax_ok`).

Only cases present in both runs are compared. With repeats, the first answer of each case is used for the paired
test (`--repeat-use first`), or a case counts as correct only when every repeat is (`all`, pass^k).

Reported:
- per run: correct and wrong-conclusion shares with Wilson 95% intervals, answer rate, median and p90 seconds,
  provider-reported cost per case where recorded
- paired: McNemar exact test on correct (b = only A correct, c = only B correct, two-sided binomial p) and a
  bootstrap 95% interval of the difference B - A (cases resampled, fixed seed)

    python evaluation/compare_modes.py --a evaluation/runs/gold/<workflow> --b evaluation/runs/gold-agent/<agent> \
        --split dev --output evaluation/runs/compare/<name>

Small sets give wide intervals (34 test cases: about ±17 points); the report says so instead of naming a winner.
A dev-split result is a development measurement, not an accuracy claim.
"""
import argparse
import json
import math
import random
import sys
from pathlib import Path

Z = 1.959964


def wilson(k: int, n: int) -> list[float] | None:
    if not n:
        return None
    p = k / n
    centre = (p + Z * Z / (2 * n)) / (1 + Z * Z / n)
    half = Z * math.sqrt(p * (1 - p) / n + Z * Z / (4 * n * n)) / (1 + Z * Z / n)
    return [round(max(0.0, centre - half), 3), round(min(1.0, centre + half), 3)]


def mcnemar_exact(b: int, c: int) -> float:
    """Two-sided exact p-value of the discordant pairs under p = 1/2."""
    n = b + c
    if not n:
        return 1.0
    tail = sum(math.comb(n, i) for i in range(min(b, c) + 1)) / 2 ** n
    return round(min(1.0, 2 * tail), 4)


def bootstrap_difference(pairs, *, draws=10000, seed=20261203) -> list[float] | None:
    """Percentile 95% interval of mean(B) - mean(A) over cases resampled with replacement."""
    if not pairs:
        return None
    rng = random.Random(seed)
    n = len(pairs)
    diffs = sorted(sum(b - a for a, b in (pairs[rng.randrange(n)] for _ in range(n))) / n for _ in range(draws))
    return [round(diffs[int(0.025 * draws)], 3), round(diffs[int(0.975 * draws) - 1], 3)]


def _percentile(values, q):
    values = sorted(v for v in values if v is not None)
    return round(values[min(len(values) - 1, int(q * len(values)))], 1) if values else None


def load(folder: Path, split: str | None, repeat_use: str) -> dict:
    """{case id: {"correct", "wrong", "answered", "seconds", "cost"}} plus the run's kind and mode."""
    if (folder / "results.jsonl").exists():
        rows = [json.loads(line) for line in (folder / "results.jsonl").open(encoding="utf-8")]
        rows = [r for r in rows if split in (None, "all", r.get("split"))]
        by_case = {}
        for row in rows:
            by_case.setdefault(row["id"], []).append(row)
        cases = {}
        for case_id, runs in by_case.items():
            runs.sort(key=lambda r: r.get("repeat", 1))
            chosen = runs if repeat_use == "all" else runs[:1]
            cost = [((r.get("answer_usage") or {}).get("cost")) for r in chosen]
            cases[case_id] = {"correct": all(r["outcome"] == "agree" for r in chosen),
                              "wrong": any(r["outcome"] == "contradict" for r in chosen),
                              "answered": all(r["outcome"] in ("agree", "partial", "contradict") for r in chosen),
                              "seconds": chosen[0].get("elapsed_seconds"),
                              "cost": sum(cost) / len(cost) if all(isinstance(x, (int, float)) for x in cost) else None}
        mode = rows[0].get("mode", "workflow") if rows else None
        return {"kind": "gold", "mode": mode, "repeats": max((len(v) for v in by_case.values()), default=0),
                "cases": cases}
    report = json.loads((folder / "results.json").read_text(encoding="utf-8"))
    by_case = {}
    for result in report["results"]:
        by_case.setdefault(result["id"], []).append(result)
    cases = {}
    for case_id, runs in by_case.items():
        chosen = runs if repeat_use == "all" else runs[:1]
        ok = [r["score"]["reply_ok"] and r["score"].get("tax_ok") is not False for r in chosen]
        costs = [sum((t.get("agent") or {}).get("usage", {}).get("cost") or 0 for t in r["turns"]) for r in chosen]
        has_cost = any("agent" in t for r in chosen for t in r["turns"])
        cases[case_id] = {"correct": all(ok), "wrong": False, "answered": True, "seconds": None,
                          "cost": sum(costs) / len(costs) if has_cost else None,
                          "model_calls": sum(t.get("calls", 0) for t in chosen[0]["turns"])}
    return {"kind": "chat", "mode": report.get("mode", "workflow"),
            "repeats": max((len(v) for v in by_case.values()), default=0), "cases": cases}


def side(cases: dict) -> dict:
    n = len(cases)
    correct = sum(c["correct"] for c in cases.values())
    wrong = sum(c["wrong"] for c in cases.values())
    costs = [c["cost"] for c in cases.values() if c["cost"] is not None]
    seconds = [c["seconds"] for c in cases.values()]
    return {"cases": n, "correct": correct, "correct_rate": round(correct / n, 3) if n else None,
            "correct_ci95": wilson(correct, n), "wrong": wrong, "wrong_rate": round(wrong / n, 3) if n else None,
            "wrong_ci95": wilson(wrong, n),
            "answer_rate": round(sum(c["answered"] for c in cases.values()) / n, 3) if n else None,
            "median_seconds": _percentile(seconds, 0.5), "p90_seconds": _percentile(seconds, 0.9),
            "cost_per_case": round(sum(costs) / len(costs), 6) if costs else None, "cost_recorded_for": len(costs),
            **({"model_calls_per_case": round(sum(c["model_calls"] for c in cases.values()) / n, 2)}
               if n and all("model_calls" in c for c in cases.values()) else {})}


def compare(a: dict, b: dict) -> dict:
    shared = sorted(set(a["cases"]) & set(b["cases"]))
    left = {k: a["cases"][k] for k in shared}
    right = {k: b["cases"][k] for k in shared}
    only_a = [k for k in shared if left[k]["correct"] and not right[k]["correct"]]
    only_b = [k for k in shared if right[k]["correct"] and not left[k]["correct"]]
    pairs = [(int(left[k]["correct"]), int(right[k]["correct"])) for k in shared]
    n = len(shared)
    return {
        "shared_cases": n, "only_in_a": len(set(a["cases"]) - set(shared)), "only_in_b": len(set(b["cases"]) - set(shared)),
        "a": {"mode": a["mode"], "repeats": a["repeats"], **side(left)},
        "b": {"mode": b["mode"], "repeats": b["repeats"], **side(right)},
        "paired": {"only_a_correct": only_a, "only_b_correct": only_b,
                   "mcnemar_exact_p": mcnemar_exact(len(only_a), len(only_b)),
                   "difference_b_minus_a": round((len(only_b) - len(only_a)) / n, 3) if n else None,
                   "difference_ci95_bootstrap": bootstrap_difference(pairs)},
        "half_width_at_50pct": round(Z * math.sqrt(0.25 / n), 3) if n else None,
    }


def markdown(result: dict, names: tuple[str, str], split: str | None) -> str:
    a, b, paired = result["a"], result["b"], result["paired"]

    def pct(x):
        return "-" if x is None else f"{x * 100:.1f}%"

    def ci(x):
        return "-" if not x else f"{x[0] * 100:.1f}~{x[1] * 100:.1f}%"
    rows = [("정답 일치", f"{a['correct']}/{a['cases']} ({pct(a['correct_rate'])})", f"{b['correct']}/{b['cases']} ({pct(b['correct_rate'])})"),
            ("정답 일치 95% 구간", ci(a["correct_ci95"]), ci(b["correct_ci95"])),
            ("틀린 결론", f"{a['wrong']} ({pct(a['wrong_rate'])})", f"{b['wrong']} ({pct(b['wrong_rate'])})"),
            ("답변률", pct(a["answer_rate"]), pct(b["answer_rate"])),
            ("중앙값·p90 시간(초)", f"{a['median_seconds']} · {a['p90_seconds']}", f"{b['median_seconds']} · {b['p90_seconds']}"),
            ("문항당 비용", "-" if a["cost_per_case"] is None else f"${a['cost_per_case']:.4f} ({a['cost_recorded_for']}건 기록)",
             "-" if b["cost_per_case"] is None else f"${b['cost_per_case']:.4f} ({b['cost_recorded_for']}건 기록)")]
    lines = [f"# 모드 비교: {names[0]} ({a['mode']}) vs {names[1]} ({b['mode']})", "",
             f"- 분할: {split or '전체'}, 공통 문항 {result['shared_cases']}개"
             f" (A에만 {result['only_in_a']}, B에만 {result['only_in_b']}), 반복 A {a['repeats']}·B {b['repeats']}",
             "", "| 지표 | A | B |", "|---|---|---|", *[f"| {r[0]} | {r[1]} | {r[2]} |" for r in rows], "",
             f"- 짝지은 비교: A만 맞힘 {len(paired['only_a_correct'])}, B만 맞힘 {len(paired['only_b_correct'])}, "
             f"McNemar 정확검정 p={paired['mcnemar_exact_p']}",
             f"- 차이(B-A) {pct(paired['difference_b_minus_a'])}, 부트스트랩 95% 구간 {ci(paired['difference_ci95_bootstrap'])}",
             f"- 이 문항 수에서 50% 근처 비율의 95% 구간 반폭은 약 ±{result['half_width_at_50pct'] * 100:.0f}%p다."
             if result["half_width_at_50pct"] else "- 공통 문항이 없다.",
             "- 구간이 0을 포함하면 두 모드의 차이를 이 측정으로 말할 수 없다. 개발용(dev) 결과는 정답률 주장에 쓰지 않는다."]
    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--a", required=True, type=Path, help="기준 실행 폴더(보통 워크플로)")
    parser.add_argument("--b", required=True, type=Path, help="비교 실행 폴더(보통 에이전트)")
    parser.add_argument("--split", help="정답셋 분할(dev, test); 없으면 전체")
    parser.add_argument("--repeat-use", choices=["first", "all"], default="first")
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    a, b = load(args.a, args.split, args.repeat_use), load(args.b, args.split, args.repeat_use)
    if a["kind"] != b["kind"]:
        parser.error(f"서로 다른 평가의 결과입니다: {a['kind']} vs {b['kind']}")
    result = {"a_folder": str(args.a), "b_folder": str(args.b), "split": args.split, "repeat_use": args.repeat_use,
              "kind": a["kind"], **compare(a, b)}
    args.output.mkdir(parents=True, exist_ok=True)
    (args.output / "comparison.json").write_text(json.dumps(result, ensure_ascii=False, indent=1), encoding="utf-8")
    text = markdown(result, (args.a.name, args.b.name), args.split)
    (args.output / "comparison.md").write_text(text, encoding="utf-8")
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
