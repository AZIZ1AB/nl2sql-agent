"""Join-path discovery for schemas without (or with partial) declared foreign keys.

Three candidate generators, each scored:
  1. declared FKs from the catalog                        (confidence 1.0)
  2. naming conventions: `cust_ref` -> cust_mst.cust_id   (0.6 - 0.9)
  3. shared key-column names: orders.store_id -> stores.store_id (0.85)

Inferred candidates are then *verified against data*: a sample of child values
must appear in the parent key (inclusion dependency). Verification is what makes
this usable on real, messy enterprise schemas where naming lies.
"""
from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from .model import Catalog, Relationship, Table
from .naming import canonical, key_stem, singular_forms, strip_table_prefix, tokens

if TYPE_CHECKING:
    from ..db.base import Database

log = logging.getLogger(__name__)


def _type_family(t: str) -> str:
    t = t.lower()
    if "uuid" in t:
        return "uuid"
    if any(k in t for k in ("int", "serial", "numeric", "decimal", "number", "float", "double", "real")):
        return "num"
    if any(k in t for k in ("char", "text", "string", "clob")):
        return "str"
    if any(k in t for k in ("date", "time")):
        return "time"
    return "other"


def _compatible(a: str, b: str) -> bool:
    fa, fb = _type_family(a), _type_family(b)
    return fa == fb or "other" in (fa, fb)


def _table_forms(t: Table) -> dict[str, float]:
    """Name forms under which a column stem may refer to this table, with match strength."""
    norm = strip_table_prefix(t.name)
    toks = tokens(norm)
    forms: dict[str, float] = {}
    full_variants = {norm, "_".join(canonical(x) for x in toks)}
    for v in full_variants:
        for f in singular_forms(v):
            forms[f] = max(forms.get(f, 0), 0.9)
    if toks:
        first = toks[0]
        for f in singular_forms(first) | singular_forms(canonical(first)):
            forms.setdefault(f, 0.72)
    if len(toks) > 1:   # detail tables: `ln_ref` -> ord_ln, `dtl_id` -> inv_dtl
        last = toks[-1]
        for f in singular_forms(last) | singular_forms(canonical(last)):
            forms.setdefault(f, 0.65)
    return forms


def _target_column(parent: Table, src_col: str, stem: str):
    pks = parent.pk_columns
    if len(pks) == 1:
        return pks[0]
    for cand in ("id", src_col, f"{stem}_id", f"{stem}id"):
        c = parent.column(cand)
        if c is not None and (c.key_like or cand == src_col):
            return c
    return None


def infer_relationships(catalog: Catalog, *, max_candidates_per_column: int = 2) -> list[Relationship]:
    """Generate scored relationship candidates from metadata alone (no DB access)."""
    rels: dict[tuple, Relationship] = {}

    def add(r: Relationship) -> None:
        key = (r.src_table.lower(), r.src_column.lower(), r.dst_table.lower(), r.dst_column.lower())
        if key not in rels or rels[key].confidence < r.confidence:
            rels[key] = r

    for r in catalog.relationships:          # declared FKs pass straight through
        add(r)
    declared_cols = {(r.src_table.lower(), r.src_column.lower()) for r in catalog.relationships}

    # Index tables by name forms, and key-like columns by name — O(columns), not O(tables^2).
    form_index: dict[str, list[tuple[Table, float]]] = {}
    for t in catalog.tables.values():
        for form, strength in _table_forms(t).items():
            form_index.setdefault(form, []).append((t, strength))
    key_cols: dict[str, list[Table]] = {}
    for t in catalog.tables.values():
        for c in t.columns:
            if c.key_like and c.name.lower() != "id":
                key_cols.setdefault(c.name.lower(), []).append(t)

    for child in catalog.tables.values():
        for col in child.columns:
            if (child.fqn.lower(), col.name.lower()) in declared_cols:
                continue
            stem = key_stem(col.name)
            if not stem:
                continue
            cands: list[Relationship] = []

            # (3) same-named key column in another table
            for parent in key_cols.get(col.name.lower(), []):
                if parent is child:
                    continue
                pcol = parent.column(col.name)
                if col.is_pk and len(child.pk_columns) == 1 and pcol.is_pk:
                    conf = 0.6       # shared PK: 1:1 extension table, weaker evidence of intent
                else:
                    conf = 0.85
                if _compatible(col.data_type, pcol.data_type):
                    cands.append(Relationship(child.fqn, col.name, parent.fqn, pcol.name, conf, "same_name"))

            # (2) stem -> table name
            stem_forms = singular_forms(stem) | singular_forms("_".join(canonical(x) for x in tokens(stem)))
            for form in stem_forms:
                for parent, strength in form_index.get(form, []):
                    if parent is child and stem not in ("parent", "manager", "parent_id"):
                        continue
                    pcol = _target_column(parent, col.name, stem)
                    if pcol is None or (parent is child and pcol.name == col.name):
                        continue
                    if not _compatible(col.data_type, pcol.data_type):
                        continue
                    if col.is_pk and parent is not child and pcol.name.lower() != col.name.lower():
                        continue  # a table's own PK rarely references a differently-named key
                    cands.append(Relationship(child.fqn, col.name, parent.fqn, pcol.name, strength, "name"))

            cands.sort(key=lambda r: -r.confidence)
            for r in cands[:max_candidates_per_column]:
                add(r)
    return list(rels.values())


def verify_relationships(db: "Database", rels: list[Relationship], *, sample_size: int = 2000,
                         min_ratio: float = 0.6, max_checks: int = 500) -> list[Relationship]:
    """Keep inferred joins whose sampled child values are (mostly) present in the parent key."""
    out: list[Relationship] = []
    inferred = sorted((r for r in rels if r.source != "declared"), key=lambda r: -r.confidence)
    for r in rels:
        if r.source == "declared":
            out.append(r)
    for i, r in enumerate(inferred):
        if i >= max_checks:
            out.append(r)        # unverified tail keeps its heuristic score
            continue
        ratio = _inclusion_ratio(db, r, sample_size)
        if ratio is None:
            out.append(r)
        elif ratio >= min_ratio:
            conf = round(0.5 * r.confidence + 0.5 * ratio, 3)
            out.append(Relationship(r.src_table, r.src_column, r.dst_table, r.dst_column,
                                    conf, r.source, verified_ratio=round(ratio, 3)))
        else:
            log.debug("rejected %s (inclusion %.2f)", r.on_clause(), ratio)
    return out


def _inclusion_ratio(db: "Database", r: Relationship, sample_size: int) -> float | None:
    c, p = db.qident(r.src_column), db.qident(r.dst_column)
    sql = (
        f"SELECT COUNT(*) AS n, "
        f"SUM(CASE WHEN EXISTS (SELECT 1 FROM {db.qtable(r.dst_table)} p WHERE p.{p} = s.v) "
        f"THEN 1 ELSE 0 END) AS hit "
        f"FROM (SELECT {c} AS v FROM {db.qtable(r.src_table)} WHERE {c} IS NOT NULL "
        f"LIMIT {int(sample_size)}) s"
    )
    try:
        res = db.execute(sql, limit=1)
    except Exception as exc:  # type mismatch, permissions, ... -> leave unverified
        log.debug("verification failed for %s: %s", r.on_clause(), exc)
        return None
    n, hit = res.rows[0]
    if not n:
        return None
    return float(hit or 0) / float(n)


def discover(catalog: Catalog, db: "Database | None" = None, *, verify: bool = True,
             min_confidence: float = 0.5) -> Catalog:
    """Infer (and optionally verify) relationships; returns a new Catalog carrying them."""
    rels = infer_relationships(catalog)
    if verify and db is not None:
        rels = verify_relationships(db, rels)
    rels = [r for r in rels if r.confidence >= min_confidence]
    return Catalog(catalog.tables.values(), rels, dialect=catalog.dialect)
