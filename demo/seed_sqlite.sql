CREATE TABLE IF NOT EXISTS region (
    region_id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE
);

CREATE TABLE IF NOT EXISTS customer (
    customer_id INTEGER PRIMARY KEY,
    region_id INTEGER NOT NULL REFERENCES region(region_id)
);

CREATE TABLE IF NOT EXISTS sales_order (
    order_id INTEGER PRIMARY KEY,
    customer_id INTEGER NOT NULL REFERENCES customer(customer_id),
    placed_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS order_line (
    line_id INTEGER PRIMARY KEY,
    order_id INTEGER NOT NULL REFERENCES sales_order(order_id)
);

CREATE TABLE IF NOT EXISTS return_line (
    return_id INTEGER PRIMARY KEY,
    line_id INTEGER NOT NULL UNIQUE REFERENCES order_line(line_id),
    returned_at TEXT NOT NULL
);

INSERT OR IGNORE INTO region VALUES
    (1, 'North'), (2, 'South'), (3, 'West');

INSERT OR IGNORE INTO customer VALUES
    (101, 1), (102, 2), (103, 3);

INSERT OR IGNORE INTO sales_order VALUES
    (1001, 101, '2025-01-01'), (1002, 101, '2025-01-02'),
    (1003, 101, '2025-01-03'), (1004, 101, '2025-01-04'),
    (1005, 101, '2025-01-05'),
    (2001, 102, '2025-01-01'), (2002, 102, '2025-01-02'),
    (2003, 102, '2025-01-03'), (2004, 102, '2025-01-04'),
    (2005, 102, '2025-01-05'),
    (3001, 103, '2025-01-01'), (3002, 103, '2025-01-02'),
    (3003, 103, '2025-01-03'), (3004, 103, '2025-01-04'),
    (3005, 103, '2025-01-05');

INSERT OR IGNORE INTO order_line VALUES
    (10001, 1001), (10002, 1002), (10003, 1003), (10004, 1004), (10005, 1005),
    (20001, 2001), (20002, 2002), (20003, 2003), (20004, 2004), (20005, 2005),
    (30001, 3001), (30002, 3002), (30003, 3003), (30004, 3004), (30005, 3005);

INSERT OR IGNORE INTO return_line VALUES
    (1, 10001, '2025-01-10'),
    (2, 20001, '2025-01-10'),
    (3, 20002, '2025-01-11');
