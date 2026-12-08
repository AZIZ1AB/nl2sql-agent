-- A small "legacy ERP": cryptic names, two schemas, NO foreign keys, codes instead of labels.
-- Generates ~200k order lines so EXPLAIN costs and the optimizer are meaningful.
CREATE EXTENSION IF NOT EXISTS vector;
CREATE SCHEMA crm;
CREATE SCHEMA sls;

CREATE TABLE crm.rgn_ref  (rgn_cd text PRIMARY KEY, rgn_nm text);
CREATE TABLE crm.cust_mst (cust_id int PRIMARY KEY, nm text, rgn_cd text, seg_cd text, crt_dt date);
CREATE TABLE sls.prd      (prd_id int PRIMARY KEY, prd_nm text, cat text, lst_prc numeric(10,2));
CREATE TABLE sls.ord_hdr  (ord_id int PRIMARY KEY, cust_ref int, ord_dt date, stat_cd text, chnl text);
CREATE TABLE sls.ord_ln   (ln_id bigserial PRIMARY KEY, ord_ref int, prd_id int, qty int, unit_prc numeric(10,2), disc_pct numeric(5,2));
CREATE TABLE sls.rtn      (rtn_id serial PRIMARY KEY, ln_ref bigint, rtn_dt date, rsn_cd text);

INSERT INTO crm.rgn_ref VALUES ('NA','North America'),('EU','Europe'),('AP','Asia Pacific'),('LA','Latin America');
INSERT INTO crm.cust_mst
SELECT g, 'Customer ' || g, (ARRAY['NA','EU','AP','LA'])[1 + g % 4], (ARRAY['ENT','SMB','MM'])[1 + g % 3],
       DATE '2020-01-01' + (g % 1500)
FROM generate_series(1, 5000) g;
INSERT INTO sls.prd
SELECT g, 'Product ' || g, (ARRAY['HW','SW','SVC','ACC'])[1 + g % 4], round((10 + random() * 990)::numeric, 2)
FROM generate_series(1, 400) g;
INSERT INTO sls.ord_hdr
SELECT g, 1 + (g * 7919) % 5000, DATE '2023-01-01' + (g % 700),
       (ARRAY['SHP','SHP','SHP','CNCL','PEND'])[1 + g % 5], (ARRAY['WEB','PARTNER','DIRECT'])[1 + g % 3]
FROM generate_series(1, 60000) g;
INSERT INTO sls.ord_ln (ord_ref, prd_id, qty, unit_prc, disc_pct)
SELECT 1 + (g % 60000), 1 + (g * 31) % 400, 1 + g % 9, round((5 + random() * 500)::numeric, 2), (g % 4) * 5
FROM generate_series(1, 200000) g;
INSERT INTO sls.rtn (ln_ref, rtn_dt, rsn_cd)
SELECT 1 + (g * 13) % 200000, DATE '2023-02-01' + (g % 650), (ARRAY['DMG','WRNG','LATE'])[1 + g % 3]
FROM generate_series(1, 4000) g;

ANALYZE;   -- pg_stats feeds sample values + distinctness to introspection (no table scans needed)

-- Read-only role for the agent.
CREATE ROLE nl2sql_ro LOGIN PASSWORD 'nl2sql_ro';
GRANT USAGE ON SCHEMA crm, sls TO nl2sql_ro;
GRANT SELECT ON ALL TABLES IN SCHEMA crm, sls TO nl2sql_ro;
