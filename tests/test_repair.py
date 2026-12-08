import pytest

from nl2sql.agent.repair import classify, diagnose


@pytest.mark.parametrize("msg,cat,ident", [
    ('column "o.cust_id" does not exist', "unknown_column", "o.cust_id"),
    ("no such column: region", "unknown_column", "region"),
    ("Unrecognized name: revenue at [3:5]", "unknown_column", "revenue"),
    ('relation "orders" does not exist', "unknown_table", "orders"),
    ("Not found: Table proj:sales.orders was not found", "unknown_table", "proj:sales.orders"),
    ('column "o.amt" must appear in the GROUP BY clause or be used in an aggregate function', "group_by", None),
    ("SELECT list expression references column x which is neither grouped nor aggregated", "group_by", None),
    ("window functions are not allowed in WHERE", "window_misuse", None),
    ("operator does not exist: text = integer", "type_mismatch", None),
    ("canceling statement due to statement timeout", "timeout", None),
    ('column reference "cust_id" is ambiguous', "ambiguous_column", "cust_id"),
    ("division by zero", "division_by_zero", None),
])
def test_classify(msg, cat, ident):
    c, i = classify(msg)
    assert c == cat
    if ident:
        assert i == ident


def test_unknown_column_points_to_owning_table(catalog):
    d = diagnose("no such column: rgn_nm", catalog, ["main.cust_mst", "main.ord_hdr"], "sqlite")
    text = d.render()
    assert "main.rgn_ref" in text and "main.rgn_ref" in d.related_tables


def test_unknown_table_suggests(catalog):
    d = diagnose("no such table: order_header", catalog, [], "sqlite")
    assert any("ord_hdr" in h for h in d.hints)
