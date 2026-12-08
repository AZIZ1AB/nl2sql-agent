from nl2sql.schema.model import Catalog
from nl2sql.schema.naming import key_stem, tokens
from nl2sql.schema.relationships import infer_relationships


def _edges(cat):
    return {(r.src_table, r.src_column, r.dst_table, r.dst_column) for r in cat.relationships}


def test_naming_helpers():
    assert tokens("ordHdr_DT") == ["ord", "hdr", "dt"]
    assert key_stem("cust_ref") == "cust"
    assert key_stem("CustomerID") == "customer"
    assert key_stem("id") is None


def test_infers_joins_without_declared_fks(catalog):
    e = _edges(catalog)
    assert ("main.ord_hdr", "cust_ref", "main.cust_mst", "cust_id") in e      # abbreviation stem
    assert ("main.ord_ln", "ord_ref", "main.ord_hdr", "ord_id") in e          # stem -> first token
    assert ("main.ord_ln", "prd_id", "main.prd", "prd_id") in e               # shared key name
    assert ("main.cust_mst", "rgn_cd", "main.rgn_ref", "rgn_cd") in e         # text code key
    assert not any("audit_log" in (s, d) for s, _, d, _ in e)


def test_verification_rejects_false_joins(db):
    raw = db.introspect()
    # Corrupt the data so a name-plausible join has no value overlap.
    db.conn.execute("UPDATE ord_hdr SET cust_ref = cust_ref + 1000")
    from nl2sql.schema.relationships import discover
    cat = discover(raw, db, verify=True)
    assert ("main.ord_hdr", "cust_ref", "main.cust_mst", "cust_id") not in _edges(cat)
    verified = [r for r in cat.relationships if r.verified_ratio is not None]
    assert verified and all(r.verified_ratio >= 0.6 for r in verified)


def test_catalog_roundtrip_and_ddl(catalog):
    again = Catalog.from_json(catalog.to_json())
    assert len(again) == len(catalog) and len(again.relationships) == len(catalog.relationships)
    ddl = again.ddl(["main.ord_hdr"])
    assert "cust_ref INTEGER" in ddl and "-> main.cust_mst.cust_id" in ddl and "e.g." in ddl


def test_inference_scales_linearly():
    import time
    from nl2sql.schema.model import Column, Table
    tables = [Table("s", f"ent{i}", [Column(f"ent{i}_id", "int", is_pk=True)] +
                    [Column(f"ent{(i + k) % 3000}_id", "int") for k in range(1, 6)] +
                    [Column(f"attr{k}", "text") for k in range(20)]) for i in range(3000)]
    t0 = time.time()
    rels = infer_relationships(Catalog(tables))
    assert time.time() - t0 < 10
    assert len(rels) >= 3000 * 5
