"""End-to-end self-correction against SQLite with a scripted LLM (no network)."""
import pytest
import threading

pytest.importorskip("sqlglot")

from nl2sql.agent.llm import ScriptedLLM  # noqa: E402
from nl2sql.agent.pipeline import NL2SQL  # noqa: E402
from nl2sql.config import Settings  # noqa: E402
from nl2sql.retrieval.embeddings import HashingEmbedder  # noqa: E402
from nl2sql.retrieval.retriever import SchemaRetriever  # noqa: E402
from nl2sql.retrieval.store import InMemoryStore  # noqa: E402

GOOD = """```sql
WITH rev AS (
  SELECT h.cust_ref, SUM(l.qty * l.unit_prc) AS revenue
  FROM ord_hdr h JOIN ord_ln l ON l.ord_ref = h.ord_id
  WHERE h.stat_cd = 'SHP'
  GROUP BY h.cust_ref)
SELECT r.rgn_nm, c.nm, rev.revenue,
       ROW_NUMBER() OVER (PARTITION BY r.rgn_nm ORDER BY rev.revenue DESC) AS rnk
FROM rev JOIN cust_mst c ON c.cust_id = rev.cust_ref
JOIN rgn_ref r ON r.rgn_cd = c.rgn_cd
ORDER BY r.rgn_nm, rnk
```"""


def make(db, catalog, responses, **kw):
    retriever = SchemaRetriever(catalog, InMemoryStore(), HashingEmbedder())
    retriever.index()
    llm = ScriptedLLM(responses)
    return NL2SQL(db, catalog, retriever, llm, Settings(dialect="sqlite", try_optimizer=False, **kw)), llm


def test_static_error_is_repaired(db, catalog):
    bad = "```sql\nSELECT c.nm, c.rgn_nm, SUM(l.qty) FROM cust_mst c JOIN ord_ln l GROUP BY c.nm\n```"
    p, llm = make(db, catalog, [bad, GOOD])
    ans = p.ask("revenue ranking of customers within each region for shipped orders")
    assert ans.success, ans.message
    assert [a.stage for a in ans.attempts] == ["validate", "ok"]
    repair_prompt = llm.calls[1][1]
    assert "main.rgn_ref" in repair_prompt          # owner of rgn_nm surfaced as a hint
    assert ("Acme" in str(ans.result.rows)) and len(ans.result.rows) == 3


def test_runtime_error_is_repaired(db, catalog):
    # Passes static checks but fails in the engine (misuse of aggregate inside window ordering in sqlite)
    bad = "```sql\nSELECT h.ord_id, SUM(SUM(l.qty)) FROM ord_hdr h JOIN ord_ln l ON l.ord_ref = h.ord_id\n```"
    p, _ = make(db, catalog, [bad, GOOD])
    ans = p.ask("revenue per customer")
    assert ans.success
    assert ans.attempts[0].stage in ("validate", "plan", "execute")


def test_empty_result_triggers_value_probe(db, catalog):
    cancelled_wrong = "```sql\nSELECT COUNT(*) AS n FROM ord_hdr h WHERE h.stat_cd = 'cancelled' GROUP BY h.stat_cd\n```"
    fixed = "```sql\nSELECT COUNT(*) AS n FROM ord_hdr h WHERE h.stat_cd = 'CNCL' GROUP BY h.stat_cd\n```"
    p, llm = make(db, catalog, [cancelled_wrong, fixed])
    ans = p.ask("how many cancelled orders")
    assert ans.success and ans.result.rows == [(1,)]
    assert "'CNCL'" in llm.calls[1][1]               # probe surfaced the real code


def test_repeat_is_detected_and_bounded(db, catalog):
    bad = "```sql\nSELECT nope FROM prd\n```"
    p, _ = make(db, catalog, [bad], max_attempts=3)
    ans = p.ask("anything")
    assert not ans.success and len(ans.attempts) == 3
    assert ans.attempts[1].error.startswith("You returned a query identical")


def test_unanswerable_model_response_does_not_run_guessed_sql(db, catalog):
    p, _ = make(
        db,
        catalog,
        ["UNANSWERABLE: The schema has no return timestamp to calculate a return rate."],
    )

    ans = p.ask("Which region has the highest return rate?")

    assert not ans.success
    assert ans.sql is None
    assert ans.result is None
    assert ans.attempts[0].stage == "unanswerable"
    assert "no return timestamp" in ans.message


def test_cancelling_generation_prevents_query_validation_and_execution(db, catalog):
    cancelled = threading.Event()
    llm = ScriptedLLM([lambda _system, _prompt: (cancelled.set() or GOOD)])
    p, _ = make(db, catalog, [GOOD])
    p.llm = llm
    executed = []
    db.execute = lambda *args, **kwargs: executed.append((args, kwargs))

    ans = p.ask("Rank customers by revenue", cancelled=cancelled.is_set)

    assert not ans.success
    assert ans.sql is None
    assert ans.attempts[-1].stage == "cancelled"
    assert not executed


def test_success_is_learned(db, catalog):
    p, _ = make(db, catalog, [GOOD])
    p.ask("rank customers by revenue in each region")
    ctx = p.retriever.retrieve("rank customers by revenue in each region")
    assert ctx.examples and "ROW_NUMBER" in ctx.examples[0][1]
