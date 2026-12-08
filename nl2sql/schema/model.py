"""Catalog data model: tables, columns, and (declared or inferred) relationships."""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from typing import Iterable


@dataclass
class Column:
    name: str
    data_type: str
    nullable: bool = True
    is_pk: bool = False
    is_unique: bool = False
    comment: str | None = None
    n_distinct: float | None = None      # Postgres convention: negative = fraction of rows
    null_frac: float | None = None
    sample_values: list[str] = field(default_factory=list)

    @property
    def key_like(self) -> bool:
        """True if the column can plausibly be the target side of a join."""
        if self.is_pk or self.is_unique:
            return True
        if self.n_distinct is not None and self.n_distinct <= -0.99:
            return True
        return self.name.lower() == "id"


@dataclass
class Table:
    schema: str
    name: str
    columns: list[Column]
    row_estimate: int | None = None
    comment: str | None = None
    kind: str = "table"                   # table | view | materialized_view
    description: str | None = None        # auto-generated documentation

    @property
    def fqn(self) -> str:
        return f"{self.schema}.{self.name}" if self.schema else self.name

    def column(self, name: str) -> Column | None:
        low = name.lower()
        for c in self.columns:
            if c.name.lower() == low:
                return c
        return None

    @property
    def pk_columns(self) -> list[Column]:
        return [c for c in self.columns if c.is_pk]


@dataclass(frozen=True)
class Relationship:
    src_table: str      # fqn of the referencing ("many") side
    src_column: str
    dst_table: str      # fqn of the referenced ("one") side
    dst_column: str
    confidence: float
    source: str         # declared | name | same_name
    verified_ratio: float | None = None

    def on_clause(self) -> str:
        return (f"{self.src_table}.{self.src_column} = "
                f"{self.dst_table}.{self.dst_column}")

    def describe(self) -> str:
        tag = "declared FK" if self.source == "declared" else f"inferred, conf={self.confidence:.2f}"
        return f"{self.on_clause()}  ({tag})"


class Catalog:
    """In-memory view of a (possibly huge, undocumented) database schema."""

    def __init__(self, tables: Iterable[Table], relationships: Iterable[Relationship] = (),
                 dialect: str = "postgres"):
        self.dialect = dialect
        self.tables: dict[str, Table] = {t.fqn.lower(): t for t in tables}
        self.relationships: list[Relationship] = list(relationships)
        self._by_name: dict[str, list[Table]] = {}
        for t in self.tables.values():
            self._by_name.setdefault(t.name.lower(), []).append(t)

    # ---------------------------------------------------------------- lookup
    def get(self, name: str, schema: str | None = None) -> Table | None:
        """Resolve `schema.table` or a bare table name (only if unambiguous)."""
        name = name.strip('"`[]').lower()
        if schema:
            return self.tables.get(f"{schema.strip(chr(34) + '`').lower()}.{name}")
        if name in self.tables:
            return self.tables[name]
        if "." in name:
            parts = name.split(".")
            return self.tables.get(".".join(parts[-2:]))
        hits = self._by_name.get(name, [])
        return hits[0] if len(hits) == 1 else None

    def __contains__(self, fqn: str) -> bool:
        return fqn.lower() in self.tables

    def __len__(self) -> int:
        return len(self.tables)

    def tables_with_column(self, column: str) -> list[Table]:
        low = column.lower()
        return [t for t in self.tables.values() if t.column(low)]

    def relationships_for(self, fqns: Iterable[str]) -> list[Relationship]:
        wanted = {f.lower() for f in fqns}
        return [r for r in self.relationships
                if r.src_table.lower() in wanted and r.dst_table.lower() in wanted]

    # ------------------------------------------------------------- rendering
    def ddl(self, fqns: Iterable[str], max_samples: int = 3) -> str:
        """Compact, LLM-friendly schema description (cheaper than raw DDL)."""
        fks: dict[tuple[str, str], Relationship] = {}
        for r in self.relationships:
            key = (r.src_table.lower(), r.src_column.lower())
            if key not in fks or r.confidence > fks[key].confidence:
                fks[key] = r
        blocks = []
        for fqn in fqns:
            t = self.tables.get(fqn.lower())
            if not t:
                continue
            head = f"TABLE {t.fqn}"
            if t.row_estimate is not None:
                head += f"  (~{t.row_estimate:,} rows)"
            lines = [head]
            doc = t.comment or t.description
            if doc:
                lines.append(f"  -- {doc}")
            for c in t.columns:
                parts = [f"  {c.name} {c.data_type}"]
                if c.is_pk:
                    parts.append("PK")
                fk = fks.get((t.fqn.lower(), c.name.lower()))
                if fk:
                    tag = "FK" if fk.source == "declared" else f"likely FK {fk.confidence:.2f}"
                    parts.append(f"-> {fk.dst_table}.{fk.dst_column} ({tag})")
                if c.comment:
                    parts.append(f"-- {c.comment}")
                if c.sample_values:
                    vals = ", ".join(repr(v)[:40] for v in c.sample_values[:max_samples])
                    parts.append(f"e.g. {vals}")
                lines.append("  ".join(parts))
            blocks.append("\n".join(lines))
        return "\n\n".join(blocks)

    def sqlglot_schema(self, fqns: Iterable[str]) -> dict:
        """Nested {schema: {table: {column: type}}} mapping for sqlglot."""
        out: dict = {}
        for fqn in fqns:
            t = self.tables.get(fqn.lower())
            if t:
                out.setdefault(t.schema or "main", {})[t.name] = {
                    c.name: c.data_type for c in t.columns}
        return out

    # ----------------------------------------------------------- persistence
    def to_json(self) -> str:
        return json.dumps({
            "dialect": self.dialect,
            "tables": [asdict(t) for t in self.tables.values()],
            "relationships": [asdict(r) for r in self.relationships],
        })

    @classmethod
    def from_json(cls, text: str) -> "Catalog":
        data = json.loads(text)
        tables = []
        for t in data["tables"]:
            cols = [Column(**c) for c in t.pop("columns")]
            tables.append(Table(columns=cols, **t))
        rels = [Relationship(**r) for r in data["relationships"]]
        return cls(tables, rels, dialect=data.get("dialect", "postgres"))
