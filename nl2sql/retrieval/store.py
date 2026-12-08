"""Vector stores for schema documents: pgvector (production) and in-memory (tests).

Both do *hybrid* retrieval — dense similarity fused with lexical match via
Reciprocal Rank Fusion — because cryptic identifiers (`ord_hdr`, `stat_cd`)
are often matched better lexically than semantically.
"""
from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass, field
from typing import Protocol

from ..schema.naming import expanded_tokens

RRF_K = 60


@dataclass
class Doc:
    id: str
    kind: str                      # table | column | example
    content: str
    table_fqn: str | None = None
    metadata: dict = field(default_factory=dict)


@dataclass
class Hit:
    doc: Doc
    score: float


class VectorStore(Protocol):
    def upsert(self, docs: list[Doc], vectors: list[list[float]]) -> None: ...
    def search(self, vector: list[float], text: str, k: int, kinds: list[str]) -> list[Hit]: ...


def _lex_terms(text: str) -> set[str]:
    return {t for t in expanded_tokens(text) if len(t) > 1}


class InMemoryStore:
    def __init__(self):
        self.docs: dict[str, tuple[Doc, list[float], set[str]]] = {}

    def upsert(self, docs: list[Doc], vectors: list[list[float]]) -> None:
        for d, v in zip(docs, vectors):
            self.docs[d.id] = (d, v, _lex_terms(d.content))

    def search(self, vector: list[float], text: str, k: int, kinds: list[str]) -> list[Hit]:
        q_terms = _lex_terms(text)
        cands = [(d, v, terms) for d, v, terms in self.docs.values() if d.kind in kinds]
        n = max(len(self.docs), 1)
        df: dict[str, int] = {}
        for _, _, terms in cands:
            for t in terms & q_terms:
                df[t] = df.get(t, 0) + 1
        dense = sorted(cands, key=lambda c: -sum(a * b for a, b in zip(vector, c[1])))
        lexical = sorted(
            (c for c in cands if c[2] & q_terms),
            key=lambda c: -sum(math.log(1 + n / df[t]) for t in c[2] & q_terms))
        fused: dict[str, float] = {}
        for ranking in (dense[: 4 * k], lexical[: 4 * k]):
            for rank, (d, _, _) in enumerate(ranking, 1):
                fused[d.id] = fused.get(d.id, 0.0) + 1.0 / (RRF_K + rank)
        top = sorted(fused.items(), key=lambda kv: -kv[1])[:k]
        return [Hit(self.docs[i][0], s) for i, s in top]


class PgVectorStore:
    """Schema index in Postgres+pgvector (HNSW for dense, GIN tsvector for lexical)."""

    def __init__(self, dsn: str, dim: int, table: str = "nl2sql_schema_docs"):
        import psycopg

        if not re.fullmatch(r"[a-z_][a-z0-9_]*", table):
            raise ValueError("invalid table name")
        self.conn = psycopg.connect(dsn, autocommit=True)
        self.table, self.dim = table, dim
        self._ensure()

    def _ensure(self) -> None:
        t = self.table
        with self.conn.cursor() as cur:
            cur.execute("CREATE EXTENSION IF NOT EXISTS vector")
            cur.execute(f"""
                CREATE TABLE IF NOT EXISTS {t} (
                    id text PRIMARY KEY,
                    kind text NOT NULL,
                    table_fqn text,
                    content text NOT NULL,
                    metadata jsonb NOT NULL DEFAULT '{{}}',
                    lex text NOT NULL,
                    embedding vector({self.dim}) NOT NULL,
                    tsv tsvector GENERATED ALWAYS AS (to_tsvector('simple', lex)) STORED)""")
            cur.execute(f"CREATE INDEX IF NOT EXISTS {t}_hnsw ON {t} USING hnsw (embedding vector_cosine_ops)")
            cur.execute(f"CREATE INDEX IF NOT EXISTS {t}_tsv ON {t} USING gin (tsv)")
            cur.execute(f"CREATE INDEX IF NOT EXISTS {t}_kind ON {t} (kind)")

    @staticmethod
    def _vec(v: list[float]) -> str:
        return "[" + ",".join(f"{x:.6f}" for x in v) + "]"

    def upsert(self, docs: list[Doc], vectors: list[list[float]]) -> None:
        sql = f"""
            INSERT INTO {self.table} (id, kind, table_fqn, content, metadata, lex, embedding)
            VALUES (%s, %s, %s, %s, %s, %s, %s::vector)
            ON CONFLICT (id) DO UPDATE SET kind = EXCLUDED.kind, table_fqn = EXCLUDED.table_fqn,
              content = EXCLUDED.content, metadata = EXCLUDED.metadata, lex = EXCLUDED.lex,
              embedding = EXCLUDED.embedding"""
        rows = [(d.id, d.kind, d.table_fqn, d.content, json.dumps(d.metadata),
                 " ".join(sorted(_lex_terms(d.content))), self._vec(v)) for d, v in zip(docs, vectors)]
        with self.conn.cursor() as cur:
            cur.executemany(sql, rows)

    def search(self, vector: list[float], text: str, k: int, kinds: list[str]) -> list[Hit]:
        terms = sorted(_lex_terms(text))
        tsq = " | ".join(re.sub(r"[^a-z0-9]", "", t) for t in terms if re.sub(r"[^a-z0-9]", "", t)) or "zzzz"
        sql = f"""
        WITH dense AS (
            SELECT id, ROW_NUMBER() OVER (ORDER BY embedding <=> %(q)s::vector) AS r
            FROM (SELECT id, embedding FROM {self.table} WHERE kind = ANY(%(kinds)s)
                  ORDER BY embedding <=> %(q)s::vector LIMIT %(n)s) d),
        lexical AS (
            SELECT id, ROW_NUMBER() OVER (ORDER BY ts_rank_cd(tsv, query) DESC) AS r
            FROM {self.table}, to_tsquery('simple', %(tsq)s) query
            WHERE kind = ANY(%(kinds)s) AND tsv @@ query
            ORDER BY ts_rank_cd(tsv, query) DESC LIMIT %(n)s)
        SELECT d.id, d.kind, d.content, d.table_fqn, d.metadata,
               COALESCE(1.0 / ({RRF_K} + dense.r), 0) + COALESCE(1.0 / ({RRF_K} + lexical.r), 0) AS score
        FROM {self.table} d
        LEFT JOIN dense ON dense.id = d.id
        LEFT JOIN lexical ON lexical.id = d.id
        WHERE dense.id IS NOT NULL OR lexical.id IS NOT NULL
        ORDER BY score DESC LIMIT %(k)s"""
        with self.conn.cursor() as cur:
            cur.execute(sql, {"q": self._vec(vector), "kinds": kinds, "n": 4 * k, "tsq": tsq, "k": k})
            return [Hit(Doc(i, kind, content, fqn, meta or {}), float(score))
                    for i, kind, content, fqn, meta, score in cur.fetchall()]
