"""One-call assembly: introspect -> discover joins -> document -> index -> pipeline."""
from __future__ import annotations

import logging
import os

from .config import Settings
from .db.base import Database
from .retrieval.embeddings import Embedder
from .retrieval.retriever import SchemaRetriever
from .retrieval.store import VectorStore
from .schema.describe import document_catalog
from .schema.model import Catalog
from .schema.relationships import discover

log = logging.getLogger(__name__)


def build_catalog(db: Database, *, schemas: list[str] | None = None, cache_path: str | None = None,
                  verify_joins: bool = True, doc_llm=None, settings: Settings | None = None) -> Catalog:
    """Introspection on a large DB is slow; cache the enriched catalog as JSON."""
    s = settings or Settings(dialect=db.dialect)
    if cache_path and os.path.exists(cache_path):
        with open(cache_path) as f:
            return Catalog.from_json(f.read())
    raw = db.introspect(schemas)
    log.info("introspected %d tables, %d declared FKs", len(raw), len(raw.relationships))
    cat = discover(raw, db if verify_joins else None, verify=verify_joins, min_confidence=s.min_join_confidence)
    log.info("relationships after inference/verification: %d", len(cat.relationships))
    cat = document_catalog(cat, doc_llm)
    if cache_path:
        with open(cache_path, "w") as f:
            f.write(cat.to_json())
    return cat


def build_pipeline(db: Database, llm, embedder: Embedder, store: VectorStore, *, catalog: Catalog | None = None,
                   settings: Settings | None = None, reindex: bool = True, **catalog_kwargs):
    from .agent.pipeline import NL2SQL

    s = settings or Settings(dialect=db.dialect)
    cat = catalog or build_catalog(db, settings=s, **catalog_kwargs)
    retriever = SchemaRetriever(cat, store, embedder, top_k_tables=s.top_k_tables,
                                top_k_examples=s.top_k_examples, min_join_confidence=s.min_join_confidence,
                                max_join_hops=s.max_join_hops)
    if reindex:
        n = retriever.index()
        log.info("indexed %d schema documents", n)
    return NL2SQL(db, cat, retriever, llm, s)
