"""Semantic check for queries that *succeed* but return nothing.

An empty result usually means a literal didn't match the data ('cancelled' vs 'CNCL').
For each `column = 'literal'` / `IN (...)` / `LIKE` predicate we look up the real
values of that column so the repair step can fix the filter.
"""
from __future__ import annotations

from sqlglot import exp, transpile

from ..db.base import Database
from ..schema.model import Catalog


def _string_filters(ast: exp.Expression) -> list[tuple[exp.Column, str]]:
    out = []
    for node in ast.find_all(exp.EQ, exp.Like, exp.ILike, exp.In):
        col = node.this if isinstance(node, (exp.In, exp.Like, exp.ILike)) else None
        lits: list[exp.Literal] = []
        if isinstance(node, exp.EQ):
            for a, b in ((node.left, node.right), (node.right, node.left)):
                if isinstance(a, exp.Column) and isinstance(b, exp.Literal) and b.is_string:
                    col, lits = a, [b]
        elif isinstance(node, exp.In):
            lits = [e for e in node.expressions if isinstance(e, exp.Literal) and e.is_string]
        else:
            if isinstance(node.expression, exp.Literal):
                lits = [node.expression]
        if isinstance(col, exp.Column):
            for lit in lits:
                out.append((col, lit.this.strip("%")))
    return out


def probe_values(db: Database, catalog: Catalog, ast: exp.Expression, tables: list[str],
                 max_filters: int = 4) -> list[str]:
    alias_map = {}
    for t in ast.find_all(exp.Table):
        tbl = catalog.get(t.name, t.db or None) or catalog.get(t.name)
        if tbl:
            alias_map[t.alias_or_name.lower()] = tbl
    hints: list[str] = []
    for col, literal in _string_filters(ast)[:max_filters]:
        owner = alias_map.get((col.table or "").lower())
        if owner is None:   # unqualified: first referenced table that has the column
            owner = next((catalog.get(f) for f in tables if catalog.get(f) and catalog.get(f).column(col.name)), None)
        if owner is None:
            continue
        c = db.qident(col.name)
        lit = literal.lower().replace("'", "''")
        generic = (f"SELECT {c}, COUNT(*) AS n FROM {db.qtable(owner.fqn)} "
                   f"WHERE LOWER(CAST({c} AS TEXT)) LIKE '%{lit}%' GROUP BY {c} ORDER BY n DESC LIMIT 5")
        top = (f"SELECT {c}, COUNT(*) AS n FROM {db.qtable(owner.fqn)} "
               f"GROUP BY {c} ORDER BY n DESC LIMIT 10")
        try:
            res = db.execute(_to_dialect(generic, db), limit=5, timeout_ms=10_000)
            if res.rows:
                vals = ", ".join(repr(r[0]) for r in res.rows)
                hints.append(f"{owner.fqn}.{col.name} has no exact '{literal}', but similar values exist: {vals}")
                continue
            res = db.execute(_to_dialect(top, db), limit=10, timeout_ms=10_000)
            vals = ", ".join(repr(r[0]) for r in res.rows)
            hints.append(f"{owner.fqn}.{col.name} never contains '{literal}'. Most common values: {vals}")
        except Exception:
            continue
    return hints


def _to_dialect(sql: str, db: Database) -> str:
    # probes are authored in the DB's own quoting; only fix function/type spelling (TEXT -> STRING on BigQuery)
    if db.dialect == "bigquery":
        return sql.replace("AS TEXT)", "AS STRING)")
    return sql if db.dialect in ("postgres", "sqlite") else transpile(sql, read="postgres", write=db.dialect)[0]
