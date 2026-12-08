"""Schema linking: question -> relevant tables, join paths, value hints and few-shot examples."""
from __future__ import annotations

import hashlib
from dataclasses import dataclass, field

from ..schema.model import Catalog
from .embeddings import Embedder
from .join_graph import JoinGraph, JoinPlan
from .store import Doc, VectorStore


@dataclass
class RetrievedContext:
    question: str
    tables: list[str]                     # lower-case fqns, most relevant first (+ bridges)
    join_plan: JoinPlan
    examples: list[tuple[str, str]] = field(default_factory=list)
    column_hits: list[str] = field(default_factory=list)   # "table.column" matched by the question
    scores: dict[str, float] = field(default_factory=dict)

    def add_tables(self, fqns: list[str]) -> None:
        for f in fqns:
            if f.lower() not in self.tables:
                self.tables.append(f.lower())


def _table_doc(catalog: Catalog, fqn: str) -> Doc:
    t = catalog.tables[fqn]
    cols = ", ".join(c.name for c in t.columns[:60])
    text = f"table {t.fqn} {t.name}. {t.comment or ''} {t.description or ''}. columns: {cols}"
    return Doc(id=f"t:{fqn}", kind="table", content=text, table_fqn=fqn)


def _column_docs(catalog: Catalog, fqn: str) -> list[Doc]:
    t = catalog.tables[fqn]
    docs = []
    for c in t.columns:
        vals = ", ".join(c.sample_values[:5])
        text = f"column {c.name} of table {t.name} ({c.data_type}). {c.comment or ''} values: {vals}"
        docs.append(Doc(id=f"c:{fqn}.{c.name.lower()}", kind="column", content=text, table_fqn=fqn,
                        metadata={"column": c.name}))
    return docs


class SchemaRetriever:
    def __init__(self, catalog: Catalog, store: VectorStore, embedder: Embedder, *,
                 top_k_tables: int = 8, top_k_examples: int = 3, min_join_confidence: float = 0.5,
                 max_join_hops: int = 4):
        self.catalog, self.store, self.embedder = catalog, store, embedder
        self.top_k_tables, self.top_k_examples = top_k_tables, top_k_examples
        self.max_join_hops = max_join_hops
        self.graph = JoinGraph(catalog.relationships, min_join_confidence)

    # ----------------------------------------------------------------- index
    def index(self, include_columns: bool = True, batch: int = 512) -> int:
        docs: list[Doc] = []
        for fqn in self.catalog.tables:
            docs.append(_table_doc(self.catalog, fqn))
            if include_columns:
                docs.extend(_column_docs(self.catalog, fqn))
        for i in range(0, len(docs), batch):
            chunk = docs[i:i + batch]
            self.store.upsert(chunk, self.embedder.embed_documents([d.content for d in chunk]))
        return len(docs)

    def add_example(self, question: str, sql: str) -> None:
        """Store a verified question->SQL pair; future similar questions get it as a few-shot."""
        doc_id = "e:" + hashlib.sha1(question.strip().lower().encode()).hexdigest()[:16]
        doc = Doc(id=doc_id, kind="example", content=question, metadata={"sql": sql})
        self.store.upsert([doc], self.embedder.embed_documents([question]))

    # -------------------------------------------------------------- retrieve
    def retrieve(self, question: str) -> RetrievedContext:
        qv = self.embedder.embed_query(question)
        hits = self.store.search(qv, question, k=8 * self.top_k_tables, kinds=["table", "column"])
        scores: dict[str, float] = {}
        column_hits: list[str] = []
        for h in hits:
            fqn = (h.doc.table_fqn or "").lower()
            if fqn not in self.catalog.tables:
                continue
            weight = 1.0 if h.doc.kind == "table" else 0.6
            scores[fqn] = scores.get(fqn, 0.0) + weight * h.score
            if h.doc.kind == "column" and len(column_hits) < 15:
                column_hits.append(f"{fqn}.{h.doc.metadata.get('column')}")

        # Examples: tables used by similar verified queries are strong evidence.
        examples: list[tuple[str, str]] = []
        if self.top_k_examples:
            for h in self.store.search(qv, question, k=self.top_k_examples, kinds=["example"]):
                examples.append((h.doc.content, h.doc.metadata.get("sql", "")))

        ranked = sorted(scores, key=lambda f: -scores[f])[: self.top_k_tables]
        plan = self.graph.connect(ranked, max_hops=self.max_join_hops)
        return RetrievedContext(question, plan.tables, plan, examples, column_hits, scores)

    def context_for(self, fqns: list[str]) -> JoinPlan:
        return self.graph.connect(fqns, max_hops=self.max_join_hops)
