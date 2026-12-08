"""The NL -> SQL pipeline with a self-correction loop.

    retrieve ─► generate ─► validate (SQLGlot) ─► EXPLAIN / dry-run ─► optimise ─► execute ─► sanity
                  ▲            │ error               │ error / too costly        │ error     │ empty
                  └──── repair ◄────────────────────────────────────────────────────────────┘
                       (diagnosis + schema-grounded hints + expanded context)

Every failure is classified, enriched with evidence from the catalog, and fed
back; identical SQL is never retried; the loop is bounded by `max_attempts`.
"""
from __future__ import annotations

import hashlib
import logging
import re
import time
from dataclasses import dataclass, field
from typing import Callable

from ..config import Settings
from ..db.base import Database, PlanInfo, QueryResult
from ..retrieval.retriever import RetrievedContext, SchemaRetriever
from ..schema.model import Catalog
from ..sqlcheck.validator import SQLValidator, strip_sql
from .llm import LLM
from .prompts import SYSTEM, generation_prompt, repair_prompt
from .repair import Diagnosis, diagnose

log = logging.getLogger(__name__)


@dataclass
class Attempt:
    sql: str
    stage: str                 # validate | plan | cost | execute | empty_result | ok
    error: str | None = None
    diagnosis: str | None = None
    elapsed_ms: int = 0


@dataclass
class Answer:
    question: str
    success: bool
    sql: str | None
    result: QueryResult | None
    attempts: list[Attempt] = field(default_factory=list)
    tables: list[str] = field(default_factory=list)
    plan: PlanInfo | None = None
    optimization: str | None = None
    warnings: list[str] = field(default_factory=list)
    message: str = ""


def fingerprint(sql: str) -> str:
    norm = re.sub(r"\s+", " ", strip_sql(sql)).strip().lower()
    return hashlib.sha1(norm.encode()).hexdigest()


class NL2SQL:
    def __init__(self, db: Database, catalog: Catalog, retriever: SchemaRetriever, llm: LLM,
                 settings: Settings | None = None):
        self.db, self.catalog, self.retriever, self.llm = db, catalog, retriever, llm
        self.s = settings or Settings(dialect=db.dialect)
        self.validator = SQLValidator(catalog, db.dialect, self.s.row_limit)

    # ------------------------------------------------------------------ main
    def ask(self, question: str, cancelled: Callable[[], bool] | None = None) -> Answer:
        ctx = self.retriever.retrieve(question)
        system = SYSTEM.format(dialect=self.db.dialect)
        raw = self.llm.complete(system, generation_prompt(question, ctx, self.catalog))

        attempts: list[Attempt] = []
        seen: set[str] = set()
        probed = False
        fallback: tuple[str, QueryResult, PlanInfo | None, list[str]] | None = None

        for _ in range(self.s.max_attempts):
            t0 = time.monotonic()
            if cancelled and cancelled():
                return self._cancelled(question, ctx, attempts, t0)
            unanswerable = re.match(r"^\s*UNANSWERABLE\s*:\s*(.+)", raw, re.IGNORECASE | re.DOTALL)
            if unanswerable:
                reason = unanswerable.group(1).strip()
                attempts.append(Attempt("", "unanswerable", error=reason, elapsed_ms=self._ms(t0)))
                return Answer(
                    question,
                    False,
                    None,
                    None,
                    attempts,
                    ctx.tables,
                    message=reason,
                )
            sql = strip_sql(raw)
            fp = fingerprint(sql)
            if fp in seen:
                failure = ("validate", "You returned a query identical to one that already failed.",
                           Diagnosis("repeat", None, ["Take a structurally different approach."]))
                raw = self._repair(question, ctx, sql, *failure, attempts, t0)
                continue
            seen.add(fp)

            # 1. static validation --------------------------------------------------
            v = self.validator.validate(sql)
            ctx.add_tables(v.tables)          # LLM may legitimately use tables beyond retrieval
            if not v.ok:
                err = "\n".join(str(i) for i in v.errors)
                diag = diagnose(err, self.catalog, v.tables, self.db.dialect)
                diag.hints = [i.hint for i in v.errors if i.hint] + diag.hints
                raw = self._repair(question, ctx, sql, "validate", err, diag, attempts, t0)
                continue
            sql = v.sql
            warnings = [str(i) for i in v.warnings]

            # 2. plan without executing (catches semantic errors, measures cost) ----
            try:
                plan = self.db.explain(sql)
            except Exception as exc:
                raw = self._repair(question, ctx, sql, "plan", str(exc),
                                   diagnose(str(exc), self.catalog, v.tables, self.db.dialect), attempts, t0)
                continue
            if cancelled and cancelled():
                return self._cancelled(question, ctx, attempts, t0)
            too_costly = self._over_budget(plan)
            if too_costly:
                diag = diagnose("statement timeout", self.catalog, v.tables, self.db.dialect)
                if plan.full_scans:
                    diag.hints.append(f"Full scans on large tables: {', '.join(plan.full_scans)}")
                raw = self._repair(question, ctx, sql, "cost", too_costly, diag, attempts, t0)
                continue

            # 3. optional cost-verified rewrite --------------------------------------
            opt_note = None
            if self.s.try_optimizer:
                from ..sqlcheck.optimizer import optimize_with_planner

                opt = optimize_with_planner(self.db, sql, plan, self.catalog, v.tables)
                if opt.improved:
                    sql, plan, opt_note = opt.sql, opt.plan, opt.note

            # 4. execute ------------------------------------------------------------
            if cancelled and cancelled():
                return self._cancelled(question, ctx, attempts, t0)
            try:
                result = self.db.execute(sql, limit=self.s.row_limit, timeout_ms=self.s.statement_timeout_ms)
            except Exception as exc:
                raw = self._repair(question, ctx, sql, "execute", str(exc),
                                   diagnose(str(exc), self.catalog, v.tables, self.db.dialect), attempts, t0)
                continue
            if cancelled and cancelled():
                return self._cancelled(question, ctx, attempts, t0)

            # 5. semantic sanity: empty result caused by a literal that isn't in the data?
            if not result.rows and self.s.probe_empty_results and not probed and v.ast is not None:
                probed = True
                from .probe import probe_values

                hints = probe_values(self.db, self.catalog, v.ast, v.tables)
                if hints:
                    fallback = (sql, result, plan, warnings)
                    diag = Diagnosis("empty_result", None, hints)
                    raw = self._repair(question, ctx, sql, "empty_result",
                                       "Query returned 0 rows.", diag, attempts, t0)
                    continue

            attempts.append(Attempt(sql, "ok", elapsed_ms=self._ms(t0)))
            if self.s.learn_from_success:
                self.retriever.add_example(question, sql)
            return Answer(question, True, sql, result, attempts, v.tables, plan, opt_note, warnings,
                          f"answered after {len(attempts)} attempt(s)")

        if fallback:   # an empty-but-valid answer beats a failure
            sql, result, plan, warnings = fallback
            return Answer(question, True, sql, result, attempts, ctx.tables, plan, None,
                          warnings + ["result is empty; value-repair did not find a better query"],
                          "returned empty result")
        last = attempts[-1] if attempts else None
        return Answer(question, False, last.sql if last else None, None, attempts, ctx.tables,
                      message=f"failed after {len(attempts)} attempts: {last.error if last else 'no attempt'}")

    def _cancelled(self, question: str, ctx: RetrievedContext, attempts: list[Attempt],
                   started: float) -> Answer:
        attempts.append(Attempt("", "cancelled", error="Stopped by user.", elapsed_ms=self._ms(started)))
        return Answer(question, False, None, None, attempts, ctx.tables, message="Stopped by user.")

    # --------------------------------------------------------------- helpers
    def _repair(self, question: str, ctx: RetrievedContext, sql: str, stage: str, error: str,
                diag: Diagnosis, attempts: list[Attempt], t0: float) -> str:
        attempts.append(Attempt(sql, stage, error, diag.render(), self._ms(t0)))
        log.info("attempt %d failed at %s: %s", len(attempts), stage, error.splitlines()[0][:200])
        if diag.related_tables:
            ctx.add_tables(diag.related_tables)
            ctx.join_plan = self.retriever.context_for(ctx.tables)
            ctx.add_tables(ctx.join_plan.bridges)
        history = [f"[{a.stage}] {a.error.splitlines()[0][:160]}" for a in attempts[:-1] if a.error]
        prompt = repair_prompt(question, ctx, self.catalog, sql, stage, error, diag.render(), history)
        return self.llm.complete(SYSTEM.format(dialect=self.db.dialect), prompt)

    def _over_budget(self, plan: PlanInfo) -> str | None:
        if plan.cost is not None and plan.cost > self.s.max_plan_cost:
            return f"estimated planner cost {plan.cost:,.0f} exceeds budget {self.s.max_plan_cost:,.0f}"
        if plan.bytes_processed is not None and plan.bytes_processed > self.s.max_bytes_scanned:
            gb = plan.bytes_processed / 2**30
            return f"query would scan {gb:,.1f} GiB (budget {self.s.max_bytes_scanned / 2**30:,.0f} GiB)"
        return None

    @staticmethod
    def _ms(t0: float) -> int:
        return int((time.monotonic() - t0) * 1000)
