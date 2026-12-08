"""Cost-aware rewriting: run SQLGlot's optimizer and keep the rewrite only if the
database planner agrees it is cheaper (never trust a rewrite blindly)."""
from __future__ import annotations

import logging
from dataclasses import dataclass

from ..db.base import Database, PlanInfo
from ..schema.model import Catalog

log = logging.getLogger(__name__)

# Rules that change *shape* (predicate pushdown, subquery unnesting/merging, join/CTE
# elimination) but not semantics. `canonicalize` is skipped: it adds noisy casts.
_RULE_NAMES = ("qualify", "pushdown_projections", "normalize", "unnest_subqueries", "pushdown_predicates",
               "optimize_joins", "eliminate_subqueries", "merge_subqueries", "eliminate_joins",
               "eliminate_ctes", "quote_identifiers", "simplify")


@dataclass
class OptimizationResult:
    sql: str
    plan: PlanInfo | None
    improved: bool
    note: str = ""


def _cost(p: PlanInfo | None) -> float | None:
    if p is None:
        return None
    if p.cost is not None:
        return p.cost
    if p.bytes_processed is not None:
        return float(p.bytes_processed)
    return None


def rewrite(sql: str, catalog: Catalog, tables: list[str], dialect: str) -> str | None:
    import sqlglot
    from sqlglot.optimizer import RULES, optimize

    rules = tuple(r for r in RULES if r.__name__ in _RULE_NAMES)
    try:
        ast = sqlglot.parse_one(sql, read=dialect)
        out = optimize(ast, schema=catalog.sqlglot_schema(tables), dialect=dialect, rules=rules)
        return out.sql(dialect=dialect, pretty=True)
    except Exception as exc:
        log.debug("optimizer skipped: %s", exc)
        return None


def optimize_with_planner(db: Database, sql: str, base_plan: PlanInfo | None, catalog: Catalog,
                          tables: list[str], min_gain: float = 0.10) -> OptimizationResult:
    base_cost = _cost(base_plan)
    if base_cost is None:
        return OptimizationResult(sql, base_plan, False, "no planner cost available")
    candidate = rewrite(sql, catalog, tables, db.dialect)
    if not candidate or candidate.strip() == sql.strip():
        return OptimizationResult(sql, base_plan, False, "no rewrite")
    try:
        plan = db.explain(candidate)
    except Exception as exc:
        return OptimizationResult(sql, base_plan, False, f"rewrite rejected by planner: {exc}")
    new_cost = _cost(plan)
    if new_cost is not None and new_cost < base_cost * (1 - min_gain):
        return OptimizationResult(candidate, plan, True, f"cost {base_cost:,.0f} -> {new_cost:,.0f}")
    return OptimizationResult(sql, base_plan, False, "rewrite not cheaper")
