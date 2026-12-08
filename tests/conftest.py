import sqlite3

import pytest

from nl2sql.db.sqlite import SQLiteDatabase

# Deliberately "enterprise legacy": cryptic names, NO declared foreign keys, codes instead of labels.
DDL = """
CREATE TABLE cust_mst (cust_id INTEGER PRIMARY KEY, nm TEXT, rgn_cd TEXT, crt_dt TEXT);
CREATE TABLE ord_hdr  (ord_id INTEGER PRIMARY KEY, cust_ref INTEGER, ord_dt TEXT, stat_cd TEXT);
CREATE TABLE ord_ln   (ln_id INTEGER PRIMARY KEY, ord_ref INTEGER, prd_id INTEGER, qty INTEGER, unit_prc REAL);
CREATE TABLE prd      (prd_id INTEGER PRIMARY KEY, prd_nm TEXT, cat TEXT);
CREATE TABLE rgn_ref  (rgn_cd TEXT PRIMARY KEY, rgn_nm TEXT);
CREATE TABLE audit_log(log_id INTEGER PRIMARY KEY, evt TEXT, ts TEXT);
"""

ROWS = {
    "rgn_ref": [("N", "North"), ("S", "South")],
    "cust_mst": [(1, "Acme", "N", "2023-01-01"), (2, "Globex", "S", "2023-02-01"), (3, "Initech", "N", "2023-03-01")],
    "ord_hdr": [(10, 1, "2024-01-05", "SHP"), (11, 1, "2024-02-10", "CNCL"), (12, 2, "2024-02-11", "SHP"),
                (13, 3, "2024-03-01", "SHP")],
    "prd": [(100, "Widget", "HW"), (101, "Gadget", "HW"), (102, "Support", "SVC")],
    "ord_ln": [(1, 10, 100, 2, 5.0), (2, 10, 102, 1, 50.0), (3, 11, 101, 3, 7.5), (4, 12, 100, 10, 5.0),
               (5, 13, 101, 1, 7.5)],
    "audit_log": [(1, "login", "2024-01-01")],
}


@pytest.fixture
def db():
    conn = sqlite3.connect(":memory:", check_same_thread=False)
    conn.executescript(DDL)
    for t, rows in ROWS.items():
        conn.executemany(f"INSERT INTO {t} VALUES ({','.join('?' * len(rows[0]))})", rows)
    conn.commit()
    return SQLiteDatabase(conn=conn)


@pytest.fixture
def catalog(db):
    from nl2sql.schema.relationships import discover
    return discover(db.introspect(), db, verify=True)
