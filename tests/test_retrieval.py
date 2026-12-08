from nl2sql.retrieval.embeddings import HashingEmbedder
from nl2sql.retrieval.join_graph import JoinGraph
from nl2sql.retrieval.retriever import SchemaRetriever
from nl2sql.retrieval.store import InMemoryStore


def _retriever(catalog, k=3):
    r = SchemaRetriever(catalog, InMemoryStore(), HashingEmbedder(), top_k_tables=k)
    r.index()
    return r


def test_question_maps_to_cryptic_tables(catalog):
    ctx = _retriever(catalog).retrieve("total order quantity per customer region")
    assert "main.ord_hdr" in ctx.tables or "main.ord_ln" in ctx.tables
    assert "main.audit_log" not in ctx.tables[:3]


def test_bridge_tables_connect_question_tables(catalog):
    g = JoinGraph(catalog.relationships)
    plan = g.connect(["main.prd", "main.cust_mst"])        # product <-> customer needs 2 bridges
    assert set(plan.bridges) == {"main.ord_ln", "main.ord_hdr"}
    assert not plan.disconnected
    assert {r.on_clause() for r in plan.edges} >= {
        "main.ord_ln.prd_id = main.prd.prd_id", "main.ord_hdr.cust_ref = main.cust_mst.cust_id"}


def test_disconnected_table_reported(catalog):
    plan = JoinGraph(catalog.relationships).connect(["main.prd", "main.audit_log"])
    assert plan.disconnected == ["main.audit_log"]


def test_examples_are_learned(catalog):
    r = _retriever(catalog)
    r.add_example("revenue by product category", "SELECT p.cat, SUM(l.qty*l.unit_prc) FROM ...")
    ctx = r.retrieve("what is revenue per category?")
    assert ctx.examples and ctx.examples[0][0] == "revenue by product category"
