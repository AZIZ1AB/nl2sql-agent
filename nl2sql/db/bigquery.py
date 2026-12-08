"""BigQuery adapter. Validation uses free dry-runs; execution is capped by maximum_bytes_billed.

Grant the service account only roles/bigquery.dataViewer + roles/bigquery.jobUser:
the validator blocks DML/DDL, and IAM makes that guarantee hold even if it didn't.
"""
from __future__ import annotations

import re

from ..schema.model import Catalog, Column, Relationship, Table
from .base import Database, DatabaseError, PlanInfo, QueryResult


class BigQueryDatabase(Database):
    dialect = "bigquery"

    def __init__(self, project: str, datasets: list[str], max_bytes_billed: int = 50 * 2**30,
                 location: str | None = None):
        project_id = project.strip()
        if not (
            re.fullmatch(r"[a-z][a-z0-9-]{4,28}[a-z0-9]", project_id)
            or re.fullmatch(r"\d{6,20}", project_id)
        ):
            raise ValueError("Enter a valid BigQuery project ID.")
        if any(not re.fullmatch(r"[A-Za-z0-9_]{1,1024}", dataset) for dataset in datasets):
            raise ValueError("BigQuery dataset IDs may contain only letters, numbers, and underscores.")
        if location and not re.fullmatch(r"[A-Za-z0-9-]{1,63}", location):
            raise ValueError("Enter a valid BigQuery processing location.")

        from google.cloud import bigquery  # lazy: optional dependency

        self.bq = bigquery
        self.client = bigquery.Client(project=project_id, location=location)
        self.project = project_id
        self.datasets = datasets
        self.max_bytes_billed = max_bytes_billed

    def qident(self, name: str) -> str:
        return "`" + name.replace("`", "\\`") + "`"

    def qtable(self, fqn: str) -> str:
        return f"`{self.project}.{fqn}`"

    def _config(self, **kw):
        return self.bq.QueryJobConfig(use_legacy_sql=False, default_dataset=None, **kw)

    def execute(self, sql: str, limit: int = 1000, timeout_ms: int = 30_000) -> QueryResult:
        from google.api_core import exceptions as gexc

        cfg = self._config(maximum_bytes_billed=self.max_bytes_billed)
        try:
            job = self.client.query(sql, job_config=cfg)
            it = job.result(max_results=limit + 1, timeout=timeout_ms / 1000)
            rows = [tuple(r.values()) for r in it]
            cols = [f.name for f in it.schema]
        except gexc.GoogleAPICallError as exc:
            raise DatabaseError(getattr(exc, "message", str(exc))) from exc
        except TimeoutError as exc:
            raise DatabaseError("query timed out") from exc
        return QueryResult(cols, rows[:limit], truncated=len(rows) > limit)

    def explain(self, sql: str) -> PlanInfo:
        from google.api_core import exceptions as gexc

        try:
            job = self.client.query(sql, job_config=self._config(dry_run=True, use_query_cache=False))
        except gexc.GoogleAPICallError as exc:
            raise DatabaseError(getattr(exc, "message", str(exc))) from exc
        return PlanInfo(bytes_processed=job.total_bytes_processed, raw=job.referenced_tables)

    def introspect(self, schemas: list[str] | None = None, sample_rows: int = 3) -> Catalog:
        tables: dict[tuple[str, str], Table] = {}
        rels: list[Relationship] = []
        for ds in schemas or self.datasets:
            base = f"`{self.project}.{ds}`"
            for r in self.client.query(
                f"SELECT table_name, column_name, data_type, is_nullable FROM {base}.INFORMATION_SCHEMA.COLUMNS "
                f"ORDER BY table_name, ordinal_position").result():
                t = tables.setdefault((ds, r.table_name), Table(schema=ds, name=r.table_name, columns=[]))
                t.columns.append(Column(r.column_name, r.data_type, nullable=r.is_nullable == "YES"))
            for r in self.client.query(f"SELECT table_id, row_count FROM {base}.__TABLES__").result():
                if (ds, r.table_id) in tables:
                    tables[(ds, r.table_id)].row_estimate = r.row_count
            for r in self.client.query(
                f"SELECT table_name, column_name, description FROM {base}.INFORMATION_SCHEMA.COLUMN_FIELD_PATHS "
                f"WHERE description IS NOT NULL AND field_path = column_name").result():
                t = tables.get((ds, r.table_name))
                c = t.column(r.column_name) if t else None
                if c:
                    c.comment = r.description
            # Unenforced PK/FK constraints (BigQuery supports declaring them).
            for r in self.client.query(f"""
                SELECT tc.constraint_type, k.table_name, k.column_name, u.table_schema AS ref_ds,
                       u.table_name AS ref_table, u.column_name AS ref_col
                FROM {base}.INFORMATION_SCHEMA.TABLE_CONSTRAINTS tc
                JOIN {base}.INFORMATION_SCHEMA.KEY_COLUMN_USAGE k USING (constraint_name)
                LEFT JOIN {base}.INFORMATION_SCHEMA.CONSTRAINT_COLUMN_USAGE u
                  ON tc.constraint_type = 'FOREIGN KEY' AND u.constraint_name = tc.constraint_name""").result():
                t = tables.get((ds, r.table_name))
                c = t.column(r.column_name) if t else None
                if c is None:
                    continue
                if r.constraint_type == "PRIMARY KEY":
                    c.is_pk = True
                elif r.ref_table:
                    rels.append(Relationship(f"{ds}.{r.table_name}", r.column_name,
                                             f"{r.ref_ds}.{r.ref_table}", r.ref_col, 1.0, "declared"))
            if sample_rows:   # tabledata.list is free — never SELECT * LIMIT n on BigQuery
                for (d, name), t in tables.items():
                    if d != ds:
                        continue
                    try:
                        rows = list(self.client.list_rows(f"{self.project}.{ds}.{name}", max_results=sample_rows))
                    except Exception:
                        continue
                    for c in t.columns:
                        c.sample_values = [str(r.get(c.name)) for r in rows if r.get(c.name) is not None][:sample_rows]
        return Catalog(tables.values(), rels, dialect="bigquery")
