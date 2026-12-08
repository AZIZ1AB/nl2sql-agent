"""PostgreSQL adapter (psycopg 3). Read-only transactions + per-statement timeouts."""
from __future__ import annotations

import threading

from ..schema.model import Catalog, Column, Relationship, Table
from .base import Database, DatabaseError, PlanInfo, QueryResult

_SYS = "n.nspname NOT IN ('pg_catalog','information_schema') AND n.nspname NOT LIKE 'pg_toast%%' AND n.nspname NOT LIKE 'pg_temp%%'"

_TABLES = f"""
SELECT n.nspname, c.relname, c.relkind, GREATEST(c.reltuples, 0)::bigint, obj_description(c.oid, 'pg_class')
FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE c.relkind IN ('r','p','v','m','f') AND NOT c.relispartition AND {_SYS}
  AND (%(schemas)s::text[] IS NULL OR n.nspname = ANY(%(schemas)s::text[]))
"""

_COLUMNS = f"""
SELECT n.nspname, c.relname, a.attname, format_type(a.atttypid, a.atttypmod), NOT a.attnotnull,
       col_description(c.oid, a.attnum)
FROM pg_attribute a
JOIN pg_class c ON c.oid = a.attrelid JOIN pg_namespace n ON n.oid = c.relnamespace
WHERE a.attnum > 0 AND NOT a.attisdropped AND c.relkind IN ('r','p','v','m','f')
  AND NOT c.relispartition AND {_SYS}
  AND (%(schemas)s::text[] IS NULL OR n.nspname = ANY(%(schemas)s::text[]))
ORDER BY n.nspname, c.relname, a.attnum
"""

_CONSTRAINTS = f"""
SELECT con.contype, n.nspname, c.relname, a.attname, fn.nspname, fc.relname, fa.attname,
       cardinality(con.conkey)
FROM pg_constraint con
JOIN pg_class c ON c.oid = con.conrelid JOIN pg_namespace n ON n.oid = c.relnamespace
CROSS JOIN LATERAL unnest(con.conkey, con.confkey) WITH ORDINALITY AS k(attnum, fattnum, ord)
JOIN pg_attribute a ON a.attrelid = con.conrelid AND a.attnum = k.attnum
LEFT JOIN pg_class fc ON fc.oid = con.confrelid
LEFT JOIN pg_namespace fn ON fn.oid = fc.relnamespace
LEFT JOIN pg_attribute fa ON fa.attrelid = con.confrelid AND fa.attnum = k.fattnum
WHERE con.contype IN ('p','u','f') AND {_SYS}
  AND (%(schemas)s::text[] IS NULL OR n.nspname = ANY(%(schemas)s::text[]))
"""

# Planner statistics give distinctness and representative values without scanning tables.
_STATS = """
SELECT schemaname, tablename, attname, null_frac, n_distinct, most_common_vals::text
FROM pg_stats
WHERE (%(schemas)s::text[] IS NULL OR schemaname = ANY(%(schemas)s::text[]))
"""


def _parse_pg_array(text: str | None, n: int) -> list[str]:
    if not text:
        return []
    body = text.strip("{}")
    out, cur, quoted, esc = [], "", False, False
    for ch in body:
        if esc:
            cur += ch; esc = False
        elif ch == "\\":
            esc = True
        elif ch == '"':
            quoted = not quoted
        elif ch == "," and not quoted:
            out.append(cur); cur = ""
            if len(out) >= n:
                return out
        else:
            cur += ch
    out.append(cur)
    return out[:n]


class PostgresDatabase(Database):
    dialect = "postgres"

    def __init__(self, dsn: str):
        import psycopg  # lazy: optional dependency

        self._psycopg = psycopg
        self.dsn = dsn
        self.conn = psycopg.connect(dsn, autocommit=False)
        self.conn.read_only = True            # every transaction is READ ONLY
        self._lock = threading.Lock()

    def _run(self, sql: str, params=None, timeout_ms: int = 30_000, limit: int | None = None):
        with self._lock:
            try:
                with self.conn.cursor() as cur:
                    cur.execute(f"SET LOCAL statement_timeout = {int(timeout_ms)}")
                    cur.execute(sql, params) if params is not None else cur.execute(sql)
                    cols = [d.name for d in cur.description or []]
                    rows = cur.fetchmany(limit + 1) if limit is not None else cur.fetchall()
                return cols, rows
            except self._psycopg.Error as exc:
                raise DatabaseError(str(exc).strip()) from exc
            finally:
                self.conn.rollback()

    def execute(self, sql: str, limit: int = 1000, timeout_ms: int = 30_000) -> QueryResult:
        cols, rows = self._run(sql, timeout_ms=timeout_ms, limit=limit)
        return QueryResult(cols, [tuple(r) for r in rows[:limit]], truncated=len(rows) > limit)

    def explain(self, sql: str) -> PlanInfo:
        _, rows = self._run(f"EXPLAIN (FORMAT JSON) {sql}", timeout_ms=10_000)
        plan = rows[0][0][0]["Plan"]
        scans: list[str] = []

        def walk(node):
            if node.get("Node Type") == "Seq Scan" and node.get("Plan Rows", 0) > 100_000:
                scans.append(node.get("Relation Name", "?"))
            for child in node.get("Plans", []):
                walk(child)

        walk(plan)
        return PlanInfo(cost=plan.get("Total Cost"), est_rows=plan.get("Plan Rows"), full_scans=scans, raw=plan)

    def introspect(self, schemas: list[str] | None = None, sample_rows: int = 3) -> Catalog:
        p = {"schemas": schemas}
        _, trows = self._run(_TABLES, p, timeout_ms=120_000)
        _, crows = self._run(_COLUMNS, p, timeout_ms=120_000)
        _, krows = self._run(_CONSTRAINTS, p, timeout_ms=120_000)
        _, srows = self._run(_STATS, p, timeout_ms=120_000)

        kinds = {"r": "table", "p": "table", "f": "table", "v": "view", "m": "materialized_view"}
        tables: dict[tuple[str, str], Table] = {
            (s, n): Table(schema=s, name=n, columns=[], row_estimate=int(rt), comment=cm, kind=kinds[k])
            for s, n, k, rt, cm in trows}
        for s, n, col, typ, nullable, cm in crows:
            if (s, n) in tables:
                tables[(s, n)].columns.append(Column(col, typ, nullable=nullable, comment=cm))

        rels: list[Relationship] = []
        for ctype, s, n, col, fs, fn, fcol, ncols in krows:
            t = tables.get((s, n))
            c = t.column(col) if t else None
            if c is None:
                continue
            if ctype == "p" and ncols == 1:
                c.is_pk = True
            elif ctype == "u" and ncols == 1:
                c.is_unique = True
            elif ctype == "f" and fn:
                rels.append(Relationship(f"{s}.{n}", col, f"{fs}.{fn}", fcol, 1.0, "declared"))

        for s, n, col, null_frac, n_distinct, mcv in srows:
            t = tables.get((s, n))
            c = t.column(col) if t else None
            if c is not None:
                c.null_frac, c.n_distinct = null_frac, n_distinct
                if sample_rows:
                    c.sample_values = _parse_pg_array(mcv, sample_rows)
        return Catalog(tables.values(), rels, dialect="postgres")
