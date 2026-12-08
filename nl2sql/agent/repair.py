"""Error diagnosis for the self-correction loop.

Raw database errors are poor repair signals ("column x does not exist").
`diagnose` classifies Postgres / BigQuery / SQLite errors and attaches
*schema-grounded* hints — the closest real columns, the tables that actually
own a column, the types of the columns involved — so the LLM repairs with
evidence instead of guessing again.
"""
from __future__ import annotations

import difflib
import re
from dataclasses import dataclass, field

from ..schema.model import Catalog

# (category, regex) — first match wins. Group 1, when present, is the offending identifier.
_PATTERNS: list[tuple[str, str]] = [
    ("timeout", r"statement timeout|canceling statement|timed out|interrupted|exceeded.*(time|bytes)|bytes billed"),
    ("permission", r"permission denied|access denied|not authorized|query_only|read-only|readonly"),
    ("unknown_table", r'relation "([^"]+)" does not exist|no such table: (\S+)|Not found: Table ([\w.\-:]+)|Table "?([\w.]+)"? not found'),
    ("unknown_column", r'column "?([\w.]+)"? does not exist|no such column: ([\w.]+)|Unrecognized name: (\w+)|Name (\w+) not found inside'),
    ("ambiguous_column", r'column reference "([^"]+)" is ambiguous|ambiguous column name: ([\w.]+)|Column name (\w+) is ambiguous'),
    ("group_by", r"must appear in the GROUP BY|neither grouped nor aggregated|not in GROUP BY|aggregate functions are not allowed in GROUP BY"),
    ("aggregate_misuse", r"aggregate functions are not allowed in WHERE|misuse of aggregate|Aggregate function .* not allowed in WHERE"),
    ("window_misuse", r"window functions are not allowed in|misuse of window function|Analytic function not allowed"),
    ("type_mismatch", r"operator does not exist|invalid input syntax for type|No matching signature|cannot be cast|could not convert|datatype mismatch|Cannot coerce"),
    ("division_by_zero", r"division by zero|divide by zero"),
    ("syntax", r"syntax error|Syntax error|parse error|unexpected"),
    ("cardinality", r"more than one row returned by a subquery|Scalar subquery produced more than one element"),
]

_GENERIC_HINTS = {
    "timeout": [
        "The query is too expensive. Filter early on selective/date/partition columns.",
        "Aggregate large fact tables in a CTE BEFORE joining them to dimensions.",
        "Replace correlated subqueries with a JOIN or window function; use EXISTS instead of IN for large sets.",
    ],
    "permission": ["Only read-only SELECT queries are allowed. Do not modify data."],
    "ambiguous_column": ["Qualify every column with its table alias (e.g. o.created_at)."],
    "group_by": [
        "Every non-aggregated column in SELECT must appear in GROUP BY.",
        "Alternatively aggregate in a CTE, then join for descriptive columns, or use a window function.",
    ],
    "aggregate_misuse": ["Filters on aggregates belong in HAVING (or filter an aggregated CTE)."],
    "window_misuse": ["Compute window functions in a CTE/subquery and filter on them in the outer query."],
    "type_mismatch": ["Cast explicitly so both sides of the comparison share a type; check the column types below."],
    "division_by_zero": ["Guard denominators with NULLIF(denominator, 0)."],
    "syntax": ["Fix the syntax for the target dialect; keep identifiers exactly as in the schema."],
    "cardinality": ["A scalar subquery returned several rows: aggregate it, add a LIMIT 1 with ORDER BY, or turn it into a JOIN."],
    "empty_result": ["The query ran but returned no rows; check literal filter values against the real column values below."],
}

_DIALECT_NOTES = {
    "postgres": "Postgres: DATE_TRUNC('month', ts), ts::date, INTERVAL '30 days', ILIKE, FILTER (WHERE ...), DISTINCT ON.",
    "bigquery": "BigQuery: DATE_TRUNC(d, MONTH), TIMESTAMP_TRUNC, DATE_SUB(d, INTERVAL 30 DAY), SAFE_DIVIDE, QUALIFY, backtick `project.dataset.table`.",
    "sqlite": "SQLite: strftime('%Y-%m', d), date(d, '-30 day'), no ILIKE (use LOWER), window functions supported.",
}


@dataclass
class Diagnosis:
    category: str
    identifier: str | None
    hints: list[str] = field(default_factory=list)
    related_tables: list[str] = field(default_factory=list)   # tables to add to the repair context

    def render(self) -> str:
        lines = [f"Error category: {self.category}" + (f" (identifier: {self.identifier})" if self.identifier else "")]
        lines += [f"- {h}" for h in self.hints]
        return "\n".join(lines)


def classify(message: str) -> tuple[str, str | None]:
    for category, pattern in _PATTERNS:
        m = re.search(pattern, message, flags=re.I)
        if m:
            ident = next((g for g in m.groups() if g), None) if m.groups() else None
            return category, ident
    return "other", None


def diagnose(message: str, catalog: Catalog, tables_in_query: list[str], dialect: str) -> Diagnosis:
    category, ident = classify(message)
    d = Diagnosis(category, ident, list(_GENERIC_HINTS.get(category, [])))
    tables = [t for t in (catalog.get(f) for f in tables_in_query) if t]

    if category == "unknown_column" and ident:
        name = ident.split(".")[-1]
        pool = {c.name: t.fqn for t in tables for c in t.columns}
        close = difflib.get_close_matches(name.lower(), [c.lower() for c in pool], n=4, cutoff=0.5)
        lc = {c.lower(): c for c in pool}
        if close:
            d.hints.append("Closest columns in the query's tables: " +
                           ", ".join(f"{pool[lc[c]]}.{lc[c]}" for c in close))
        owners = [t.fqn for t in catalog.tables_with_column(name) if t.fqn not in tables_in_query][:5]
        if owners:
            d.hints.append(f"'{name}' exists in other tables: {', '.join(owners)} — you may need to join one.")
            d.related_tables.extend(owners[:3])
        if not close and not owners:
            d.hints.append(f"No column named like '{name}' exists; derive it from available columns or drop it.")
        if "." in ident or re.search(r"missing FROM-clause entry", message):
            d.hints.append("Check that the table alias used to qualify the column is defined in FROM/JOIN.")

    elif category == "unknown_table" and ident:
        name = ident.strip('"`').split(".")[-1]
        cands = [t.fqn for t in catalog.tables.values()]
        close = difflib.get_close_matches(name.lower(), [c.lower() for c in cands], n=5, cutoff=0.4)
        bare = difflib.get_close_matches(name.lower(), [t.name.lower() for t in catalog.tables.values()], n=5, cutoff=0.5)
        sugg = list(dict.fromkeys(close + [t.fqn.lower() for t in catalog.tables.values() if t.name.lower() in bare]))[:5]
        if sugg:
            d.hints.append(f"Existing tables with similar names: {', '.join(sugg)}")
            d.related_tables.extend(sugg[:3])
        d.hints.append("Use fully-qualified names exactly as listed in the schema.")

    elif category == "ambiguous_column" and ident:
        owners = [t.fqn for t in tables if t.column(ident.split(".")[-1])]
        if owners:
            d.hints.append(f"'{ident}' exists in: {', '.join(owners)}")

    elif category == "type_mismatch":
        typed = [f"{t.fqn}.{c.name}: {c.data_type}" for t in tables for c in t.columns
                 if c.name.lower() in message.lower()]
        if typed:
            d.hints.append("Relevant column types: " + "; ".join(typed[:8]))

    if category in ("syntax", "type_mismatch", "other") and dialect in _DIALECT_NOTES:
        d.hints.append(_DIALECT_NOTES[dialect])
    return d
