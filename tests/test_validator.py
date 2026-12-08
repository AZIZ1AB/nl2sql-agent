import pytest

pytest.importorskip("sqlglot")

from nl2sql.sqlcheck.validator import SQLValidator  # noqa: E402


@pytest.fixture
def v(catalog):
    return SQLValidator(catalog, "sqlite", row_limit=100)


def codes(res):
    return {i.code for i in res.issues}


def test_valid_complex_query_passes_and_gets_limit(v):
    sql = """
    WITH rev AS (
      SELECT h.cust_ref, SUM(l.qty * l.unit_prc) AS revenue
      FROM ord_hdr h JOIN ord_ln l ON l.ord_ref = h.ord_id
      WHERE h.stat_cd = 'SHP' GROUP BY h.cust_ref)
    SELECT c.nm, r.rgn_nm, rev.revenue,
           RANK() OVER (PARTITION BY c.rgn_cd ORDER BY rev.revenue DESC) AS rnk
    FROM rev JOIN cust_mst c ON c.cust_id = rev.cust_ref
    JOIN rgn_ref r ON r.rgn_cd = c.rgn_cd
    WHERE EXISTS (SELECT 1 FROM ord_hdr x WHERE x.cust_ref = c.cust_id)
    """
    res = v.validate(sql)
    assert res.ok, res.report()
    assert "LIMIT 100" in res.sql
    assert set(res.tables) == {"main.ord_hdr", "main.ord_ln", "main.cust_mst", "main.rgn_ref"}


@pytest.mark.parametrize("sql", [
    "DELETE FROM ord_hdr",
    "DROP TABLE prd",
    "WITH d AS (DELETE FROM prd RETURNING *) SELECT * FROM d",
    "SELECT 1; DROP TABLE prd",
    "UPDATE prd SET cat = 'x'",
])
def test_writes_blocked(v, sql):
    assert not v.validate(sql).ok


def test_unknown_table_suggestion(v):
    res = v.validate("SELECT * FROM ord_hdrs")
    assert "unknown_table" in codes(res)
    assert "ord_hdr" in res.report()


def test_unknown_column_points_to_owner(v):
    res = v.validate("SELECT c.nm, c.rgn_nm FROM cust_mst c")
    assert not res.ok and "unknown_column" in codes(res)
    assert "main.rgn_ref" in res.report()


def test_semantic_lints(v):
    assert "aggregate_in_where" in codes(v.validate("SELECT cust_ref FROM ord_hdr WHERE COUNT(*) > 1 GROUP BY cust_ref"))
    assert "window_in_where" in codes(v.validate(
        "SELECT ord_id FROM ord_hdr WHERE ROW_NUMBER() OVER (ORDER BY ord_dt) = 1"))
    res = v.validate("SELECT h.ord_id FROM ord_hdr h JOIN cust_mst c")
    assert "cartesian_join" in codes(res) and res.ok   # warning, not error
    assert "not_in_subquery" in codes(v.validate(
        "SELECT nm FROM cust_mst WHERE cust_id NOT IN (SELECT cust_ref FROM ord_hdr)"))


def test_transpiles_other_dialect(catalog):
    v = SQLValidator(catalog, "bigquery", row_limit=10)
    res = v.validate("SELECT ord_id::TEXT AS o FROM ord_hdr WHERE ord_dt ILIKE '2024%'")
    assert res.ok, res.report()
    assert "::" not in res.sql
