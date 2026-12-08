"""LangChain SQL-agent mode.

Mirrors LangChain's SQL agent loop (list tables -> get schema -> check query ->
run query -> on error rewrite) but swaps each tool for a stronger one:

  search_schema   pgvector hybrid retrieval + join-graph bridging (not "list every table")
  describe_tables compact DDL with inferred FKs and sample values
  check_sql       SQLGlot validation + EXPLAIN, returns precise, schema-grounded fixes
  run_sql         guarded execution (re-validates; read-only; timeouts; row limit)

Use `NL2SQL` (pipeline.py) for deterministic production traffic; use this agent
for exploratory, multi-step questions where the model benefits from choosing tools.
"""
from __future__ import annotations

from ..config import Settings
from ..db.base import Database
from ..retrieval.retriever import SchemaRetriever
from ..schema.model import Catalog
from ..sqlcheck.validator import SQLValidator
from .prompts import render_joins
from .repair import diagnose

AGENT_PROMPT = """You are an agent that answers questions by querying a {dialect} database.
The schema is huge and undocumented, so:
1. ALWAYS call search_schema first to find relevant tables and verified join paths.
2. Call describe_tables for tables you intend to use (and others the hints mention).
3. Write ONE read-only SELECT (CTEs, window functions and subqueries are fine).
4. ALWAYS call check_sql before run_sql. If it reports errors, fix them using the hints.
5. If run_sql fails, read the diagnosis, adjust (you may search/describe again), and retry.
   Never repeat a query that already failed. Stop after {max_attempts} failed executions and explain.
6. Answer in plain language and show the final SQL."""


def build_tools(db: Database, catalog: Catalog, retriever: SchemaRetriever, settings: Settings | None = None):
    from langchain_core.tools import tool

    s = settings or Settings(dialect=db.dialect)
    validator = SQLValidator(catalog, db.dialect, s.row_limit)

    @tool
    def search_schema(question: str) -> str:
        """Find tables, columns and join paths relevant to a natural-language question."""
        ctx = retriever.retrieve(question)
        lines = ["Relevant tables (most relevant first):"]
        for f in ctx.tables:
            t = catalog.get(f)
            if t:
                lines.append(f"- {t.fqn}: {t.comment or t.description or ''}".rstrip(": "))
        if ctx.column_hits:
            lines.append("Matching columns: " + ", ".join(ctx.column_hits[:10]))
        lines.append("Join paths:\n" + render_joins(ctx))
        for q, sql in ctx.examples:
            lines.append(f"Similar verified question: {q}\n{sql}")
        return "\n".join(lines)

    @tool
    def describe_tables(tables: str) -> str:
        """Schema with types, keys, inferred foreign keys and sample values. Input: comma-separated table names."""
        names = [n.strip() for n in tables.split(",") if n.strip()]
        found = [t.fqn for t in (catalog.get(n) for n in names) if t]
        missing = [n for n in names if catalog.get(n) is None]
        out = catalog.ddl(found)
        plan = retriever.context_for(found)
        if plan.edges:
            out += "\n\nJoin paths:\n" + "\n".join(f"- {r.describe()}" for r in plan.edges)
        if missing:
            out += f"\n\nUnknown tables: {', '.join(missing)} (use search_schema)"
        return out

    @tool
    def check_sql(sql: str) -> str:
        """Validate a SQL query without running it: syntax, safety, unknown tables/columns, lints, cost."""
        v = validator.validate(sql)
        if not v.ok:
            return "INVALID\n" + v.report()
        try:
            plan = db.explain(v.sql)
        except Exception as exc:
            d = diagnose(str(exc), catalog, v.tables, db.dialect)
            return f"INVALID (planner): {exc}\n{d.render()}"
        cost = f"cost={plan.cost:,.0f}" if plan.cost is not None else (
            f"bytes={plan.bytes_processed:,}" if plan.bytes_processed is not None else "cost=n/a")
        warn = ("\n" + "\n".join(str(i) for i in v.warnings)) if v.warnings else ""
        return f"VALID ({cost})\nNormalized SQL:\n{v.sql}{warn}"

    @tool
    def run_sql(sql: str) -> str:
        """Execute a validated read-only SELECT and return up to the configured number of rows."""
        v = validator.validate(sql)
        if not v.ok:
            return "REFUSED: query failed validation; call check_sql.\n" + v.report()
        try:
            res = db.execute(v.sql, limit=s.row_limit, timeout_ms=s.statement_timeout_ms)
        except Exception as exc:
            d = diagnose(str(exc), catalog, v.tables, db.dialect)
            return f"ERROR: {exc}\n{d.render()}"
        if not res.rows:
            return "0 rows. If unexpected, check literal values against sample values (describe_tables)."
        return res.preview(50)

    return [search_schema, describe_tables, check_sql, run_sql]


def build_agent(model, db: Database, catalog: Catalog, retriever: SchemaRetriever, settings: Settings | None = None):
    """Return a LangChain/LangGraph agent. `model` is a chat model or a "provider:model" string."""
    s = settings or Settings(dialect=db.dialect)
    tools = build_tools(db, catalog, retriever, s)
    prompt = AGENT_PROMPT.format(dialect=db.dialect, max_attempts=s.max_attempts)
    try:   # LangChain >= 1.0
        from langchain.agents import create_agent

        return create_agent(model, tools=tools, system_prompt=prompt)
    except ImportError:   # LangGraph prebuilt agent (LangChain 0.3 era)
        from langgraph.prebuilt import create_react_agent

        if isinstance(model, str):
            from langchain.chat_models import init_chat_model
            model = init_chat_model(model)
        return create_react_agent(model, tools, prompt=prompt)
