"""Check that this machine's embedding model reproduces the stored vectors (after moving to a new PC).

Question vectors are made at query time by the local Ollama, while article vectors were made on the PC
that indexed them. If the two runs differ (another quantization, another build), search quietly gets
worse without any error. This re-embeds a random sample of current articles and clauses from the exact
input recorded for their vector and reports the cosine against the stored vector.

    python scripts/check_vector_identity.py [--sample 40] [--min 0.995]

Exit code 1 when any sampled cosine is below --min. Only rows whose recorded input matches today's text
are sampled, so a low value means the model differs, not the text. Reads only; nothing is written.
"""
import argparse
import asyncio
import json
import os
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("LANGSMITH_TRACING", "false")

import numpy as np  # noqa: E402

from app.database import close_pool, get_pool  # noqa: E402
from app.services.embedding_service import close_http_client, embed_texts_for_version  # noqa: E402
from app.services.law.vector_provenance import ARTICLES, CLAUSES, article_input, clause_input, stale  # noqa: E402


def cosine(a, b) -> float:
    a, b = np.asarray(a, dtype=np.float32), np.asarray(b, dtype=np.float32)
    return float(a @ b / (np.linalg.norm(a) * np.linalg.norm(b)))


def summary(values, threshold):
    values = sorted(values)
    return {"rows": len(values), "min": round(values[0], 5) if values else None,
            "median": round(values[len(values) // 2], 5) if values else None,
            "below_min": sum(v < threshold for v in values)}


async def sample_rows(conn, query, build, table, size, rng):
    rows = [dict(r) for r in await conn.fetch(query)]
    fresh = [(r, build(r)) for r in rows if not stale(r, build(r))]
    picked = rng.sample(fresh, min(size, len(fresh)))
    ids = [r["id"] for r, _ in picked]
    stored = {r["id"]: r["embedding"] for r in await conn.fetch(
        f"SELECT id, embedding FROM {table} WHERE id = ANY($1::bigint[]) AND embedding IS NOT NULL", ids)}
    return [(text, stored[r["id"]]) for r, text in picked if r["id"] in stored]


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--sample", type=int, default=40, help="rows per table")
    parser.add_argument("--min", type=float, default=0.995, help="lowest acceptable cosine")
    parser.add_argument("--seed", type=int, default=7)
    args = parser.parse_args()
    rng = random.Random(args.seed)
    pool = await get_pool()
    report = {}
    try:
        async with pool.acquire() as conn:
            groups = {"articles": await sample_rows(conn, ARTICLES, article_input, "law_articles", args.sample, rng),
                      "clauses": await sample_rows(conn, CLAUSES, clause_input, "law_article_clauses", args.sample, rng)}
        for name, items in groups.items():
            vectors = await embed_texts_for_version([text for text, _ in items], "v1") if items else []
            report[name] = summary([cosine(old, new) for (_, old), new in zip(items, vectors)], args.min)
    finally:
        await close_http_client()
        await close_pool()
    ok = all(r["rows"] and r["below_min"] == 0 for r in report.values())
    print(json.dumps({"ok": ok, "threshold": args.min, **report}, ensure_ascii=False, indent=2))
    raise SystemExit(0 if ok else 1)


if __name__ == "__main__":
    asyncio.run(main())
