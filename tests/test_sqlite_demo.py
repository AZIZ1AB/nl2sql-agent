import sqlite3
from pathlib import Path


def test_sqlite_demo_seed_has_expected_return_rates():
    connection = sqlite3.connect(":memory:")
    seed = Path(__file__).parent.parent / "demo" / "seed_sqlite.sql"
    connection.executescript(seed.read_text(encoding="utf-8"))

    rows = connection.execute("""
        SELECT region.name,
               COUNT(DISTINCT return_line.return_id) * 1.0
                   / COUNT(DISTINCT order_line.line_id) AS return_rate
        FROM region
        JOIN customer ON customer.region_id = region.region_id
        JOIN sales_order ON sales_order.customer_id = customer.customer_id
        JOIN order_line ON order_line.order_id = sales_order.order_id
        LEFT JOIN return_line ON return_line.line_id = order_line.line_id
        GROUP BY region.name
        ORDER BY return_rate DESC
    """).fetchall()

    assert rows == [("South", 0.4), ("North", 0.2), ("West", 0.0)]
