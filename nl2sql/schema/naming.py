"""Identifier tokenisation helpers for undocumented, abbreviated schemas."""
from __future__ import annotations

import re

_CAMEL = re.compile(r"(?<=[a-z0-9])(?=[A-Z])")
_SPLIT = re.compile(r"[^A-Za-z0-9]+")

TABLE_PREFIXES = ("tbl_", "tb_", "t_", "dim_", "fact_", "fct_", "stg_", "vw_", "v_", "d_", "f_", "mst_", "ref_")
KEY_SUFFIXES = ("_id", "_key", "_fk", "_ref", "_code", "_cd", "_no", "_num", "_nbr", "id", "key")

# Common abbreviations seen in legacy enterprise schemas -> expansions.
ABBREVIATIONS = {
    "cust": "customer", "ord": "order", "prd": "product", "prod": "product", "qty": "quantity",
    "amt": "amount", "dt": "date", "ts": "timestamp", "nm": "name", "desc": "description",
    "cd": "code", "stat": "status", "addr": "address", "emp": "employee", "dept": "department",
    "inv": "invoice", "txn": "transaction", "trx": "transaction", "acct": "account", "bal": "balance",
    "prc": "price", "cat": "category", "rgn": "region", "hdr": "header", "ln": "line", "dtl": "detail",
    "mst": "master", "loc": "location", "sup": "supplier", "supp": "supplier", "vnd": "vendor",
    "whs": "warehouse", "shp": "shipment", "pmt": "payment", "curr": "currency", "cnt": "count",
}


def tokens(identifier: str) -> list[str]:
    """`ordHdr_DT` -> ['ord', 'hdr', 'dt']."""
    parts = _SPLIT.split(_CAMEL.sub("_", identifier))
    return [p.lower() for p in parts if p]


def expanded_tokens(identifier: str) -> list[str]:
    """Tokens plus abbreviation expansions, used for lexical retrieval."""
    out: list[str] = []
    for tok in tokens(identifier):
        out.append(tok)
        if tok in ABBREVIATIONS:
            out.append(ABBREVIATIONS[tok])
    return out


def strip_table_prefix(name: str) -> str:
    low = name.lower()
    for p in TABLE_PREFIXES:
        if low.startswith(p) and len(low) > len(p) + 1:
            return low[len(p):]
    return low


def singular_forms(word: str) -> set[str]:
    w = word.lower()
    forms = {w}
    if w.endswith("ies") and len(w) > 4:
        forms.add(w[:-3] + "y")
    if w.endswith("ses") or w.endswith("xes"):
        forms.add(w[:-2])
    if w.endswith("s") and not w.endswith("ss"):
        forms.add(w[:-1])
    return forms


def key_stem(column: str) -> str | None:
    """`cust_ref` -> 'cust', `CustomerID` -> 'customer', `id` -> None."""
    low = "_".join(tokens(column))
    for suf in KEY_SUFFIXES:
        if low.endswith(suf) and len(low) > len(suf):
            stem = low[: -len(suf)].rstrip("_")
            return stem or None
    return None


def canonical(word: str) -> str:
    return ABBREVIATIONS.get(word, word)
