"""Static SQL validation with SQLGlot — runs before anything touches the database.

Checks, in order:
  1. parses in the target dialect (or transpiles from the dialect the LLM actually wrote)
  2. single, read-only statement (no DML/DDL anywhere, incl. data-modifying CTEs)
  3. every table exists in the catalog          -> fuzzy suggestions if not
  4. every column resolves (sqlglot `qualify`)  -> "did you mean / it lives in table X"
  5. semantic lints: aggregate/window in WHERE (errors), cartesian joins,
     NOT IN (subquery), non-sargable predicates, SELECT * (warnings)
  6. normalises: transpiles to target dialect and enforces a row LIMIT
"""
from __future__ import annotations

import difflib
import re
from dataclasses import dataclass, field

import sqlglot
from sqlglot import exp
from sqlglot.errors import OptimizeError, ParseError

from ..schema.model import Catalog

_WRITE_NODE_NAMES = ("Insert", "Update", "Delete", "Merge", "Drop", "Create", "Alter", "AlterTable",
                     "TruncateTable", "Command", "Into", "Grant", "Revoke", "Copy", "Set", "Use",
                     "Transaction", "Commit", "Rollback", "LoadData", "Pragma")
_WRITE_NODES = tuple(t for t in (getattr(exp, n, None) for n in _WRITE_NODE_NAMES) if isinstance(t, type))
_QUERY_ROOTS = tuple(t for t in (getattr(exp, n, None) for n in ("Query", "Select", "Union", "Intersect", "Except"))
                     if isinstance(t, type))
_DENY_FUNCS = {"pg_sleep", "pg_read_file", "pg_read_binary_file", "pg_ls_dir", "lo_import", "lo_export",
               "dblink", "dblink_exec", "pg_terminate_backend", "pg_cancel_backend", "set_config",
               "pg_reload_conf", "sleep", "benchmark", "load_file", "external_query"}
_FALLBACK_READS = ("postgres", "bigquery", "mysql", "duckdb", "snowflake", "tsql", None)


@dataclass
class Issue:
    code: str
    message: str
    severity: str = "error"        # error | warning
    hint: str | None = None

    def __str__(self) -> str:
        s = f"[{self.severity}:{self.code}] {self.message}"
        return s + (f"\n    hint: {self.hint}" if self.hint else "")


@dataclass
class ValidationResult:
    ok: bool
    sql: str
    issues: list[Issue] = field(default_factory=list)
    tables: list[str] = field(default_factory=list)       # resolved catalog fqns
    ast: exp.Expression | None = None

    @property
    def errors(self) -> list[Issue]:
        return [i for i in self.issues if i.severity == "error"]

    @property
    def warnings(self) -> list[Issue]:
        return [i for i in self.issues if i.severity == "warning"]

    def report(self) -> str:
        return "\n".join(str(i) for i in self.issues) or "OK"


def strip_sql(text: str) -> str:
    m = re.findall(r"```(?:sql)?\s*(.*?)```", text, flags=re.S | re.I)
    sql = m[-1] if m else text
    return sql.strip().rstrip(";").strip()


def suggest(name: str, candidates: list[str], n: int = 4) -> list[str]:
    low = name.lower()
    cmap = {c.lower(): c for c in candidates}
    close = difflib.get_close_matches(low, list(cmap), n=n, cutoff=0.55)
    contains = [c for c in cmap if low in c or (len(c) > 2 and c in low)]
    out = []
    for c in close + contains:
        if cmap[c] not in out:
            out.append(cmap[c])
    return out[:n]


class SQLValidator:
    def __init__(self, catalog: Catalog, dialect: str, row_limit: int = 1000):
        self.catalog, self.dialect, self.row_limit = catalog, dialect, row_limit

    # ---------------------------------------------------------------- public
    def validate(self, sql: str) -> ValidationResult:
        sql = strip_sql(sql)
        issues: list[Issue] = []

        ast, read_as = self._parse(sql, issues)
        if ast is None:
            return ValidationResult(False, sql, issues)
        if read_as != self.dialect:
            issues.append(Issue("transpiled", f"query was written in {read_as or 'generic'} SQL; "
                                f"transpiled to {self.dialect}", "warning"))

        self._check_read_only(ast, issues)
        if any(i.severity == "error" for i in issues):
            return ValidationResult(False, sql, issues, ast=ast)

        tables, alias_map = self._check_tables(ast, issues)
        if not any(i.code == "unknown_table" for i in issues):
            self._check_columns(ast, tables, alias_map, issues)
        self._lint(ast, issues)

        ast = self._enforce_limit(ast)
        out_sql = ast.sql(dialect=self.dialect, pretty=True)
        ok = not any(i.severity == "error" for i in issues)
        return ValidationResult(ok, out_sql, issues, sorted(set(tables)), ast)

    # ----------------------------------------------------------------- parse
    def _parse(self, sql: str, issues: list[Issue]):
        first_err: ParseError | None = None
        for read in (self.dialect,) + tuple(d for d in _FALLBACK_READS if d != self.dialect):
            try:
                stmts = [s for s in sqlglot.parse(sql, read=read) if s is not None]
            except ParseError as e:
                first_err = first_err or e
                continue
            except Exception as e:      # tokenizer errors etc.
                first_err = first_err or ParseError(str(e))
                continue
            if len(stmts) != 1:
                issues.append(Issue("multi_statement", f"expected exactly 1 statement, got {len(stmts)}",
                                    hint="Return a single SELECT (use CTEs to stage intermediate steps)."))
                return None, read
            return stmts[0], read
        detail = ""
        if first_err is not None and getattr(first_err, "errors", None):
            e = first_err.errors[0]
            detail = f" near line {e.get('line')}, col {e.get('col')}: {e.get('description')}"
            if e.get("highlight"):
                detail += f" (at '{e['highlight']}')"
        issues.append(Issue("syntax", f"SQL does not parse{detail or ': ' + str(first_err)}",
                            hint=f"Write valid {self.dialect} SQL."))
        return None, None

    # -------------------------------------------------------------- read-only
    def _check_read_only(self, ast: exp.Expression, issues: list[Issue]) -> None:
        if not isinstance(ast, _QUERY_ROOTS):
            issues.append(Issue("not_select", f"only SELECT queries are allowed (got {type(ast).__name__})"))
            return
        for node in ast.walk():
            node = node[0] if isinstance(node, tuple) else node   # sqlglot<20 yields tuples
            if isinstance(node, _WRITE_NODES):
                issues.append(Issue("write_operation", f"forbidden operation: {type(node).__name__}"))
                return
            if isinstance(node, exp.Anonymous) and str(node.name).lower() in _DENY_FUNCS:
                issues.append(Issue("forbidden_function", f"function {node.name} is not allowed"))
                return

    # ----------------------------------------------------------------- tables
    def _cte_names(self, ast: exp.Expression) -> set[str]:
        return {c.alias.lower() for c in ast.find_all(exp.CTE) if c.alias}

    def _check_tables(self, ast, issues):
        ctes = self._cte_names(ast)
        resolved: list[str] = []
        alias_map: dict[str, set[str]] = {}   # alias (lower) -> fqns (aliases can repeat across scopes)
        all_names = [t.fqn for t in self.catalog.tables.values()] + [t.name for t in self.catalog.tables.values()]
        for t in ast.find_all(exp.Table):
            if not isinstance(t.this, exp.Identifier):
                continue                       # table functions: generate_series(), UNNEST, ...
            name, db = t.name, t.db or None
            if not db and name.lower() in ctes:
                continue
            if "*" in name:                    # BigQuery wildcard tables
                prefix = name.split("*")[0].lower()
                if not any(x.name.lower().startswith(prefix) for x in self.catalog.tables.values()):
                    issues.append(Issue("unknown_table", f"no tables match wildcard {name}"))
                continue
            table = self.catalog.get(name, db)
            if table is None and db:
                table = self.catalog.get(name)   # tolerate wrong/missing schema prefix
                if table is not None:
                    issues.append(Issue("schema_prefix", f"{db}.{name} resolved to {table.fqn}", "warning",
                                        hint=f"Use {table.fqn}."))
            if table is None:
                ref = f"{db}.{name}" if db else name
                sugg = suggest(name, all_names)
                issues.append(Issue("unknown_table", f"table {ref} does not exist",
                                    hint=f"Did you mean: {', '.join(sugg)}" if sugg else
                                    "Use only tables from the provided schema."))
                continue
            resolved.append(table.fqn)
            alias_map.setdefault(t.alias_or_name.lower(), set()).add(table.fqn)
        return resolved, alias_map

    # ---------------------------------------------------------------- columns
    def _type_ok(self, t: str) -> str:
        try:
            exp.DataType.build(t, dialect=self.dialect)
            return t
        except Exception:
            return "TEXT"

    def _check_columns(self, ast, tables, alias_map, issues) -> None:
        """Catalog-grounded existence check (always), then sqlglot `qualify` for scope resolution.

        sqlglot does not verify that `alias.column` exists in the aliased table, so that
        check is ours. sqlglot's own scope errors are kept as warnings: EXPLAIN is the
        authority, and a false static error would block a valid query.
        """
        if not tables:
            return
        own = self._existence_issues(ast, tables, alias_map)
        issues.extend(own)
        if own:
            return
        from sqlglot.optimizer.qualify import qualify
        from sqlglot.schema import MappingSchema

        mapping = {s: {t: {c: self._type_ok(ty) for c, ty in cols.items()} for t, cols in ts.items()}
                   for s, ts in self.catalog.sqlglot_schema(tables).items()}
        work = ast.copy()
        ctes = self._cte_names(work)
        for t in work.find_all(exp.Table):     # pin every real table to its catalog schema
            if not isinstance(t.this, exp.Identifier) or (not t.db and t.name.lower() in ctes):
                continue
            table = self.catalog.get(t.name, t.db or None) or self.catalog.get(t.name)
            if table is not None:
                t.set("db", exp.to_identifier(table.schema or "main"))
                t.set("catalog", None)
        try:
            schema = MappingSchema(mapping, dialect=self.dialect)
            try:
                qualify(work, dialect=self.dialect, schema=schema, validate_qualify_columns=True, identify=False)
            except TypeError:   # older sqlglot signature
                qualify(work, dialect=self.dialect, schema=schema)
        except OptimizeError as e:
            issues.append(Issue("column_resolution", f"sqlglot: {str(e)[:300]}", "warning",
                                hint="Qualify every column with its table alias."))
        except Exception as e:   # sqlglot limitation, not necessarily a query bug
            issues.append(Issue("static_check_skipped", f"column check inconclusive: {e}", "warning"))

    def _existence_issues(self, ast, tables, alias_map) -> list[Issue]:
        tbls = [t for t in (self.catalog.get(f) for f in tables) if t]
        known_cols = {c.name.lower() for t in tbls for c in t.columns}
        derived = {a.alias.lower() for a in ast.find_all(exp.Alias) if a.alias}
        for ta in ast.find_all(exp.TableAlias):
            if ta.name:
                derived.add(ta.name.lower())
            derived |= {c.name.lower() for c in ta.columns}
        out: list[Issue] = []
        seen: set[str] = set()
        for col in ast.find_all(exp.Column):
            if isinstance(col.this, exp.Star):
                continue
            name, qual = col.name.lower(), (col.table or "").lower()
            if not name or (qual, name) in seen or col.args.get("db"):
                continue                       # db-qualified refs (struct paths etc.) are left to the engine
            seen.add((qual, name))
            owners = [t.fqn for t in self.catalog.tables_with_column(name)][:4]
            if qual:
                fqns = alias_map.get(qual)
                if not fqns:                   # CTE / subquery / UNNEST alias: not a catalog table
                    continue
                cands = [self.catalog.get(f) for f in fqns]
                if any(t and t.column(name) for t in cands):
                    continue
                table = cands[0]
                hint = []
                sugg = suggest(name, [c.name for c in table.columns])
                if sugg:
                    hint.append(f"columns in {table.fqn} like it: {', '.join(sugg)}")
                if owners:
                    hint.append(f"'{name}' exists in: {', '.join(owners)} (join it?)")
                out.append(Issue("unknown_column", f"column {qual}.{name} does not exist in {table.fqn}",
                                 hint="; ".join(hint) or None))
            elif name not in known_cols and name not in derived:
                hint = []
                sugg = suggest(name, [c.name for t in tbls for c in t.columns])
                if sugg:
                    hint.append(f"did you mean: {', '.join(sugg)}")
                if owners:
                    hint.append(f"'{name}' exists in: {', '.join(owners)} (join it?)")
                out.append(Issue("unknown_column", f"column {name} not found in referenced tables",
                                 hint="; ".join(hint) or None))
        return out

    # ------------------------------------------------------------------ lints
    def _lint(self, ast: exp.Expression, issues: list[Issue]) -> None:
        for select in ast.find_all(exp.Select):
            where = select.args.get("where")
            if where is not None:
                for w in where.find_all(exp.Window):
                    if w.find_ancestor(exp.Select) is select:
                        issues.append(Issue("window_in_where", "window function used in WHERE",
                                            hint="Compute it in a CTE/subquery and filter in the outer query"
                                                 + (" (or use QUALIFY)." if self.dialect in ("bigquery", "snowflake", "duckdb") else ".")))
                        break
                for agg in where.find_all(exp.AggFunc):
                    if agg.find_ancestor(exp.Select) is select and agg.find_ancestor(exp.Window) is None:
                        issues.append(Issue("aggregate_in_where", "aggregate function used in WHERE",
                                            hint="Move the condition to HAVING, or aggregate in a CTE first."))
                        break
                for cmp in where.find_all(exp.EQ, exp.GT, exp.GTE, exp.LT, exp.LTE):
                    left, right = cmp.left, cmp.right
                    if (isinstance(left, exp.Func) and not isinstance(left, exp.AggFunc) and left.find(exp.Column)
                            and not right.find(exp.Column)):
                        issues.append(Issue("non_sargable", f"predicate wraps a column in a function: {cmp.sql(self.dialect)[:80]}",
                                            "warning", hint="Prefer a range on the raw column (e.g. col >= '2024-01-01' AND col < '2025-01-01') so indexes/partitions are used."))
                        break
            for join in select.args.get("joins") or []:
                on = join.args.get("on")
                if ((on is None or on.find(exp.Column) is None) and not join.args.get("using")
                        and (join.kind or "").upper() != "CROSS"
                        and not isinstance(join.this, (exp.Unnest, exp.Lateral))
                        and not self._joined_in_where(join, where)):
                    issues.append(Issue("cartesian_join", f"join to {join.this.sql(self.dialect)[:60]} has no join condition",
                                        "warning", hint="Add an ON clause using the provided join paths."))
            for proj in select.expressions:
                if isinstance(proj, exp.Star) and select is ast:
                    issues.append(Issue("select_star", "SELECT * on the outer query", "warning",
                                        hint="Select only the columns needed to answer the question."))
        for node in ast.find_all(exp.Not):
            if isinstance(node.this, exp.In) and node.this.args.get("query") is not None:
                issues.append(Issue("not_in_subquery", "NOT IN (subquery) returns no rows if the subquery yields a NULL",
                                    "warning", hint="Use NOT EXISTS (...) instead."))
                break

    @staticmethod
    def _joined_in_where(join: exp.Join, where) -> bool:
        if where is None:
            return False
        alias = (join.this.alias_or_name or "").lower()
        for eq in where.find_all(exp.EQ):
            cols = [c for c in (eq.left, eq.right) if isinstance(c, exp.Column)]
            if len(cols) == 2 and alias in {(c.table or "").lower() for c in cols}:
                return True
        return False

    # ------------------------------------------------------------------ limit
    def _enforce_limit(self, ast: exp.Expression) -> exp.Expression:
        if not self.row_limit or ast.args.get("limit") is not None:
            return ast
        try:
            return ast.limit(self.row_limit)
        except Exception:
            return exp.select("*").from_(ast.subquery("_q")).limit(self.row_limit)
