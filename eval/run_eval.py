"""Execution-accuracy evaluation.

Input JSONL: {"question": "...", "gold_sql": "..."} per line.
A prediction is correct when its result set equals the gold result set
(order-insensitive unless the gold query has a top-level ORDER BY).

  python eval/run_eval.py --pg "$DSN" --cache catalog.json --model openai:gpt-4.1 eval/questions.jsonl
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
from collections import Counter
from decimal import Decimal


def _norm(rows, ordered):
    def cell(v):
        if isinstance(v, (float, Decimal)):
            return round(float(v), 4)
        return v
    rows = [tuple(cell(v) for v in r) for r in rows]
    return rows if ordered else sorted(rows, key=repr)


def main():
    p = argparse.ArgumentParser()
    p.add_argument("dataset"); p.add_argument("--pg"); p.add_argument("--sqlite")
    p.add_argument("--cache", default="catalog.json"); p.add_argument("--model", default="openai:gpt-4.1")
    p.add_argument("--embeddings", default="openai:text-embedding-3-small")
    a = p.parse_args()

    sys.path.insert(0, ".")
    from nl2sql.agent.llm import LangChainLLM
    from nl2sql.builder import build_pipeline
    from nl2sql.cli import _db, _embedder
    from nl2sql.config import Settings
    from nl2sql.retrieval.store import InMemoryStore

    a.bq_project = None
    db = _db(a)
    emb = _embedder(a)
    pipe = build_pipeline(db, LangChainLLM.from_name(a.model, temperature=0), emb, InMemoryStore(),
                          settings=Settings(dialect=db.dialect, learn_from_success=False), cache_path=a.cache)

    rows = [json.loads(l) for l in open(a.dataset) if l.strip()]
    correct, attempts, stages = 0, [], Counter()
    first_try = 0
    for ex in rows:
        gold = db.execute(ex["gold_sql"], limit=100_000)
        ans = pipe.ask(ex["question"])
        attempts.append(len(ans.attempts))
        for at in ans.attempts:
            stages[at.stage] += 1
        ordered = "order by" in ex["gold_sql"].lower().rsplit(")", 1)[-1]
        ok = ans.success and ans.result is not None and \
            _norm(ans.result.rows, ordered) == _norm(gold.rows, ordered)
        correct += ok
        first_try += ok and len(ans.attempts) == 1
        print(f"{'PASS' if ok else 'FAIL'}  [{len(ans.attempts)}]  {ex['question']}")
    n = len(rows)
    print(f"\nexecution accuracy: {correct}/{n} = {correct / n:.1%}")
    print(f"first-attempt accuracy: {first_try / n:.1%}  (gain from self-correction: {(correct - first_try) / n:+.1%})")
    print(f"mean attempts: {statistics.mean(attempts):.2f}; failure stages: {dict(stages)}")


if __name__ == "__main__":
    main()
