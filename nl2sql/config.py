from __future__ import annotations

from dataclasses import dataclass


@dataclass
class Settings:
    dialect: str = "postgres"
    max_attempts: int = 4                 # generate + up to 3 repairs
    row_limit: int = 1000
    statement_timeout_ms: int = 30_000
    max_plan_cost: float = 5e7            # Postgres planner cost units
    max_bytes_scanned: int = 50 * 2**30   # BigQuery dry-run budget
    top_k_tables: int = 8
    top_k_examples: int = 3
    min_join_confidence: float = 0.5
    max_join_hops: int = 4
    try_optimizer: bool = True            # keep SQLGlot rewrite only if EXPLAIN says it's cheaper
    probe_empty_results: bool = True
    learn_from_success: bool = True       # store verified question->SQL pairs as few-shots
