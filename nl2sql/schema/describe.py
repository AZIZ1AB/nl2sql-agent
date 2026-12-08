"""Auto-documentation for undocumented tables.

Heuristic descriptions are free and always produced. If an LLM is supplied,
tables are described in batches (one call per ~20 tables) and the result is
cached in the catalog, so this cost is paid once at indexing time, never per query.
"""
from __future__ import annotations

import json
import logging
import re
from typing import TYPE_CHECKING

from .model import Catalog, Table
from .naming import ABBREVIATIONS, strip_table_prefix, tokens

if TYPE_CHECKING:
    from ..agent.llm import LLM

log = logging.getLogger(__name__)


def heuristic_description(t: Table) -> str:
    words = [ABBREVIATIONS.get(w, w) for w in tokens(strip_table_prefix(t.name))]
    subject = " ".join(words)
    kinds = []
    names = [c.name.lower() for c in t.columns]
    if any(re.search(r"(_dt|_date|_ts|time|created|updated)", n) for n in names):
        kinds.append("time-stamped")
    if any(re.search(r"(amt|amount|price|prc|cost|total|qty|quantity)", n) for n in names):
        kinds.append("has measures")
    fk_like = [c.name for c in t.columns if not c.is_pk and re.search(r"(_id|_ref|_key|_cd)$", c.name.lower())]
    desc = f"{subject} records"
    if kinds:
        desc += f" ({', '.join(kinds)})"
    if fk_like:
        desc += f"; references via {', '.join(fk_like[:5])}"
    return desc


_PROMPT = """You are documenting an undocumented database. For each table below, write a
one-sentence business description (what one row represents) and guess what cryptic columns mean.
Return JSON: {{"<table fqn>": {{"description": "...", "columns": {{"<col>": "<meaning>"}}}}}}.
Only include columns whose meaning is non-obvious. Do not invent tables.

{ddl}
"""


def document_catalog(catalog: Catalog, llm: "LLM | None" = None, batch_size: int = 20) -> Catalog:
    for t in catalog.tables.values():
        if not t.description:
            t.description = heuristic_description(t)
    if llm is None:
        return catalog
    fqns = list(catalog.tables)
    for i in range(0, len(fqns), batch_size):
        batch = fqns[i:i + batch_size]
        raw = llm.complete("You write concise data documentation. Output JSON only.",
                           _PROMPT.format(ddl=catalog.ddl(batch)))
        try:
            data = json.loads(raw[raw.find("{"): raw.rfind("}") + 1])
        except ValueError:
            log.warning("could not parse LLM documentation for batch %d", i // batch_size)
            continue
        for fqn, info in data.items():
            t = catalog.tables.get(fqn.lower())
            if not t or not isinstance(info, dict):
                continue
            t.description = info.get("description") or t.description
            for col, meaning in (info.get("columns") or {}).items():
                c = t.column(col)
                if c and not c.comment:
                    c.comment = f"(inferred) {meaning}"
    return catalog
