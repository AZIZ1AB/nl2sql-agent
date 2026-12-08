"""Prompt templates for generation and repair."""
from __future__ import annotations

from ..retrieval.retriever import RetrievedContext
from ..schema.model import Catalog

SYSTEM = """You are a senior analytics engineer writing {dialect} SQL against a large, poorly documented
enterprise database. You only see the relevant slice of the schema.

Rules:
- If answerable, output ONE read-only SELECT statement (CTEs allowed) inside a ```sql block,
  preceded by a short plan.
- Use ONLY tables and columns that appear in the schema. Never invent names.
- Join using the JOIN PATHS provided; they were verified against the data. Qualify every column with an alias.
- Decide the grain first (one row per what?). Aggregate fact tables in CTEs BEFORE joining to avoid fan-out
  double counting.
- Use window functions (ROW_NUMBER, RANK, LAG, SUM() OVER) for rankings, top-N-per-group, running totals,
  period-over-period. Never put window functions or aggregates in WHERE.
- Prefer EXISTS / NOT EXISTS over IN / NOT IN with subqueries. Guard divisions with NULLIF.
- Filter on raw columns with ranges (no functions around filtered columns) so indexes/partitions apply.
- Match literal values to the sample values shown (case, codes, abbreviations).
- Never invent a table, column, join, metric definition, or business meaning. If the schema cannot
  support a reliable answer, respond exactly `UNANSWERABLE: <what information is missing>` and do not
  provide SQL. Do not substitute an unrelated metric just to produce a query."""

GENERATE = """### Schema (relevant subset)
{schema}

### Join paths
{joins}
{examples}
### Question
{question}

If answerable, write the plan (grain, tables, joins, filters, windows/aggregations), then the SQL.
If unanswerable, use the exact UNANSWERABLE format in the system instructions."""

REPAIR = """Your previous query failed. Fix it.

### Question
{question}

### Schema (relevant subset)
{schema}

### Join paths
{joins}

### Failed SQL
```sql
{sql}
```

### Failure ({stage})
{error}

### Diagnosis
{diagnosis}
{history}
If the schema cannot support a reliable answer, use the exact UNANSWERABLE format in the system instructions.
Otherwise return a short explanation of the fix, then the corrected SQL in a ```sql block. Do not repeat a failed query."""


def render_joins(ctx: RetrievedContext, limit: int = 25) -> str:
    edges = sorted(ctx.join_plan.edges, key=lambda r: -r.confidence)[:limit]
    lines = [f"- {r.describe()}" for r in edges]
    if ctx.join_plan.bridges:
        lines.append(f"(bridge tables added to connect the question's tables: {', '.join(ctx.join_plan.bridges)})")
    if ctx.join_plan.disconnected:
        lines.append(f"(no known join path to: {', '.join(ctx.join_plan.disconnected)} — join only if a key is obvious)")
    return "\n".join(lines) or "- (no relationships known between these tables)"


def render_examples(ctx: RetrievedContext) -> str:
    if not ctx.examples:
        return ""
    parts = ["\n### Verified examples from similar questions"]
    for q, sql in ctx.examples:
        parts.append(f"Q: {q}\n```sql\n{sql}\n```")
    return "\n".join(parts) + "\n"


def generation_prompt(question: str, ctx: RetrievedContext, catalog: Catalog) -> str:
    return GENERATE.format(schema=catalog.ddl(ctx.tables), joins=render_joins(ctx),
                           examples=render_examples(ctx), question=question)


def repair_prompt(question: str, ctx: RetrievedContext, catalog: Catalog, sql: str, stage: str,
                  error: str, diagnosis: str, history: list[str]) -> str:
    hist = ""
    if history:
        hist = "\n### Earlier failed attempts (do not repeat)\n" + "\n".join(f"- {h}" for h in history[-4:]) + "\n"
    return REPAIR.format(question=question, schema=catalog.ddl(ctx.tables), joins=render_joins(ctx),
                         sql=sql, stage=stage, error=error, diagnosis=diagnosis, history=hist)
