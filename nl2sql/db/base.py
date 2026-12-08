"""Database adapter interface. Every adapter is read-only by construction."""
from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

from ..schema.model import Catalog


@dataclass
class QueryResult:
    columns: list[str]
    rows: list[tuple[Any, ...]]
    truncated: bool = False

    def preview(self, n: int = 10) -> str:
        head = " | ".join(self.columns)
        body = "\n".join(" | ".join(str(v) for v in row) for row in self.rows[:n])
        more = f"\n... ({len(self.rows)} rows{', truncated' if self.truncated else ''})" if len(self.rows) > n else ""
        return f"{head}\n{body}{more}"


@dataclass
class PlanInfo:
    cost: float | None = None           # planner cost units (Postgres)
    est_rows: float | None = None
    bytes_processed: int | None = None  # BigQuery dry-run
    full_scans: list[str] = field(default_factory=list)
    raw: Any = None


class DatabaseError(Exception):
    """Normalised execution error carrying the driver's original message."""


class Database(ABC):
    dialect: str = "postgres"   # sqlglot dialect name

    @abstractmethod
    def execute(self, sql: str, limit: int = 1000, timeout_ms: int = 30_000) -> QueryResult: ...

    @abstractmethod
    def explain(self, sql: str) -> PlanInfo:
        """Plan the query WITHOUT running it. Catches most semantic errors for free."""

    @abstractmethod
    def introspect(self, schemas: list[str] | None = None, sample_rows: int = 3) -> Catalog: ...

    def qident(self, name: str) -> str:
        return '"' + name.replace('"', '""') + '"'

    def qtable(self, fqn: str) -> str:
        return ".".join(self.qident(p) for p in fqn.split("."))
