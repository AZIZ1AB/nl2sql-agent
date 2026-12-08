"""SQLite adapter (stdlib) — for tests, demos and local evaluation."""
from __future__ import annotations

import sqlite3
import threading

from ..schema.model import Catalog, Column, Relationship, Table
from .base import Database, DatabaseError, PlanInfo, QueryResult


class SQLiteDatabase(Database):
    dialect = "sqlite"

    def __init__(self, path: str = ":memory:", conn: sqlite3.Connection | None = None):
        self.conn = conn or sqlite3.connect(path, check_same_thread=False)
        self._lock = threading.Lock()

    def execute(self, sql: str, limit: int = 1000, timeout_ms: int = 30_000) -> QueryResult:
        with self._lock:
            # Read-only guard: query_only rejects any write at the engine level.
            self.conn.execute("PRAGMA query_only = ON")
            deadline = [0]

            def _progress() -> int:  # crude timeout: abort after N VM steps
                deadline[0] += 1
                return 1 if deadline[0] > timeout_ms * 10 else 0

            self.conn.set_progress_handler(_progress, 1000)
            try:
                cur = self.conn.execute(sql)
                rows = cur.fetchmany(limit + 1)
                cols = [d[0] for d in cur.description or []]
            except sqlite3.Error as exc:
                raise DatabaseError(str(exc)) from exc
            finally:
                self.conn.set_progress_handler(None, 0)
                self.conn.execute("PRAGMA query_only = OFF")
        return QueryResult(cols, [tuple(r) for r in rows[:limit]], truncated=len(rows) > limit)

    def explain(self, sql: str) -> PlanInfo:
        try:
            rows = self.conn.execute(f"EXPLAIN QUERY PLAN {sql}").fetchall()
        except sqlite3.Error as exc:
            raise DatabaseError(str(exc)) from exc
        details = [r[-1] for r in rows]
        scans = [d.split()[1] for d in details if d.startswith("SCAN ") and "USING" not in d]
        return PlanInfo(full_scans=scans, raw=details)

    def introspect(self, schemas: list[str] | None = None, sample_rows: int = 3) -> Catalog:
        c = self.conn
        names = [r[0] for r in c.execute(
            "SELECT name FROM sqlite_master WHERE type IN ('table','view') "
            "AND name NOT LIKE 'sqlite_%' ORDER BY name")]
        tables, rels = [], []
        for name in names:
            info = c.execute(f"PRAGMA table_info({self.qident(name)})").fetchall()
            primary_key_columns = [r for r in info if r[5]]
            has_integer_rowid_primary_key = (
                len(primary_key_columns) == 1
                and (primary_key_columns[0][2] or "").strip().upper() == "INTEGER"
            )
            cols = [Column(
                name=r[1],
                data_type=(r[2] or "TEXT").upper(),
                nullable=not bool(r[3] or (has_integer_rowid_primary_key and r[5])),
                is_pk=bool(r[5]),
            )
                    for r in info]
            uniq = set()
            for idx in c.execute(f"PRAGMA index_list({self.qident(name)})").fetchall():
                if idx[2]:  # unique
                    icols = c.execute(f"PRAGMA index_info({self.qident(idx[1])})").fetchall()
                    if len(icols) == 1:
                        uniq.add(icols[0][2])
            for col in cols:
                col.is_unique = col.name in uniq
            n = c.execute(f"SELECT COUNT(*) FROM {self.qident(name)}").fetchone()[0]
            for col in cols:
                vals = c.execute(
                    f"SELECT DISTINCT {self.qident(col.name)} FROM {self.qident(name)} "
                    f"WHERE {self.qident(col.name)} IS NOT NULL LIMIT {sample_rows}").fetchall()
                col.sample_values = [str(v[0]) for v in vals]
            tables.append(Table(schema="main", name=name, columns=cols, row_estimate=n))
            for fk in c.execute(f"PRAGMA foreign_key_list({self.qident(name)})").fetchall():
                rels.append(Relationship(f"main.{name}", fk[3], f"main.{fk[2]}", fk[4] or "rowid", 1.0, "declared"))
        return Catalog(tables, rels, dialect="sqlite")

    def qtable(self, fqn: str) -> str:
        return self.qident(fqn.split(".")[-1])
