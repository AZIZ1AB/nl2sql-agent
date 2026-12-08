import sqlite3
import threading

import pytest

from nl2sql.agent.llm import LangChainLLM, ScriptedLLM
from nl2sql.agent.pipeline import NL2SQL
from nl2sql.config import Settings
from nl2sql.db import bigquery as bigquery_module
from nl2sql.retrieval.embeddings import HashingEmbedder
from nl2sql.retrieval.retriever import SchemaRetriever
from nl2sql.retrieval.store import InMemoryStore
from nl2sql.schema.model import Catalog
from nl2sql.web import (
    ActiveWorkspace,
    QueryService,
    _frontend_asset,
    _llm_key_kwargs,
    _local_request_error,
)


def test_web_frontend_serves_vite_build_assets(tmp_path, monkeypatch):
    assets = tmp_path / "assets"
    assets.mkdir()
    (tmp_path / "index.html").write_text('<div id="root"></div>', encoding="utf-8")
    (assets / "app.js").write_text("console.log('ready')", encoding="utf-8")
    monkeypatch.setattr("nl2sql.web.FRONTEND_DIST", tmp_path)

    html, html_type = _frontend_asset("/")
    script, script_type = _frontend_asset("/assets/app.js")

    assert b'<div id="root"></div>' in html
    assert html_type == "text/html"
    assert b"console.log" in script
    assert script_type == "text/javascript"


def test_web_frontend_rejects_asset_path_traversal(tmp_path, monkeypatch):
    monkeypatch.setattr("nl2sql.web.FRONTEND_DIST", tmp_path)

    with pytest.raises(ValueError, match="Invalid asset path"):
        _frontend_asset("/%2e%2e/secret.txt")


def test_web_frontend_reports_missing_build(tmp_path, monkeypatch):
    monkeypatch.setattr("nl2sql.web.FRONTEND_DIST", tmp_path)

    with pytest.raises(FileNotFoundError, match="npm run build"):
        _frontend_asset("/")


def test_web_request_security_requires_matching_local_host_and_origin():
    assert _local_request_error("127.0.0.1:8501", "http://127.0.0.1:8501") is None
    assert _local_request_error("127.0.0.1:8501", "http://localhost:8501") is not None
    assert _local_request_error("example.com", "http://example.com") is not None
    assert _local_request_error("localhost:8501") is None


def test_model_credentials_are_provider_specific_and_never_returned():
    service = QueryService(auto_connect=False)
    state = service.update_model("google_genai:gemini-3.5-flash-lite", "private-key")

    assert _llm_key_kwargs("google_genai:gemini-3.5-flash-lite", "private-key") == {
        "google_api_key": "private-key"
    }
    assert _llm_key_kwargs("openai:gpt-4.1", "private-key") == {
        "api_key": "private-key"
    }
    assert state["api_key_configured"]
    assert "private-key" not in repr(state)


def make_service(db, catalog):
    settings = Settings(dialect=db.dialect)
    retriever = SchemaRetriever(catalog, InMemoryStore(), HashingEmbedder())
    retriever.index()
    service = QueryService(auto_connect=False)
    service.workspace = ActiveWorkspace(
        db, catalog, retriever, settings, "fixture", "test:stub", None
    )
    service.engine = "SQLite"
    return service


def test_web_query_returns_real_rows_and_records_history(db, catalog):
    service = make_service(db, catalog)

    record = service.execute_sql("SELECT rgn_nm FROM rgn_ref ORDER BY rgn_nm")

    assert record["success"]
    assert record["result"]["columns"] == ["rgn_nm"]
    assert record["result"]["rows"] == [["North"], ["South"]]
    assert service.history_snapshot() == [record]


def test_web_query_rejects_writes_without_changing_database(db, catalog):
    service = make_service(db, catalog)

    record = service.execute_sql("DELETE FROM audit_log")

    assert not record["success"]
    assert "only SELECT" in record["message"]
    assert service.history_snapshot() == [record]
    assert db.execute("SELECT COUNT(*) FROM audit_log").rows == [(1,)]


def test_natural_language_web_query_runs_pipeline_against_database(db, catalog):
    service = make_service(db, catalog)
    workspace = service.workspace
    workspace.pipeline = NL2SQL(
        db, catalog, workspace.retriever, ScriptedLLM(
            ["SELECT rgn_nm FROM rgn_ref ORDER BY rgn_nm"]
        ), workspace.settings
    )

    record = service.ask("List the regions")

    assert record["success"]
    assert record["result"]["rows"] == [["North"], ["South"]]
    assert record["attempts"] == ["ok"]


@pytest.mark.parametrize(
    ("mode", "input_text", "answer", "expected_prompt"),
    [
        ("ask", "What columns are in rgn_ref?", "It has rgn_cd and rgn_nm.", "Schema question"),
        ("explain", "SELECT rgn_nm FROM rgn_ref", "This selects region names.", "SQL to explain"),
    ],
)
def test_assistant_modes_return_text_without_running_sql(
    db, catalog, monkeypatch, mode, input_text, answer, expected_prompt
):
    service = make_service(db, catalog)
    llm = ScriptedLLM([answer])
    monkeypatch.setattr(LangChainLLM, "from_name", lambda _name, **_kwargs: llm)
    monkeypatch.setattr(
        service.workspace.db, "execute",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(AssertionError("Must not execute SQL")),
    )

    record = service.run_mode(input_text, mode)

    assert record["success"]
    assert record["mode"] == mode
    assert record["sql"] is None
    assert record["result"] is None
    assert record["message"] == answer
    assert expected_prompt in llm.calls[0][1]


def test_assistant_mode_rejects_unknown_mode(db, catalog):
    service = make_service(db, catalog)

    with pytest.raises(ValueError, match="Agent, Ask, or Explain"):
        service.run_mode("question", "unknown")


def test_web_request_can_be_cancelled_without_waiting_for_query_lock(db, catalog):
    service = make_service(db, catalog)
    request_id, event = service.begin_request("a" * 32)
    cancelled = []

    service._lock.acquire()
    try:
        worker = threading.Thread(target=lambda: cancelled.append(service.cancel_request(request_id)))
        worker.start()
        worker.join(timeout=1)
        assert not worker.is_alive()
    finally:
        service._lock.release()

    assert cancelled == [True]
    assert event.is_set()
    service.finish_request(request_id)
    assert not service.cancel_request(request_id)


def test_web_schema_contains_connected_database_tables(db, catalog):
    service = make_service(db, catalog)

    schema = service.schema()

    assert schema["database"] == "fixture"
    assert {table["name"] for table in schema["tables"]} >= {
        "main.cust_mst", "main.ord_hdr", "main.rgn_ref"
    }


def test_web_schema_marks_sqlite_integer_primary_keys_not_nullable(db):
    schema = db.introspect()
    customer_id = schema.get("cust_mst").column("cust_id")

    assert customer_id.is_pk
    assert not customer_id.nullable


def test_sqlite_web_connection_is_read_only(tmp_path):
    database_path = tmp_path / "readonly.sqlite"
    with sqlite3.connect(database_path) as connection:
        connection.execute("CREATE TABLE sample (id INTEGER PRIMARY KEY)")

    service = QueryService(root=tmp_path)
    service.connect("SQLite", str(database_path), model="openai:gpt-4.1")

    with pytest.raises(sqlite3.OperationalError, match="readonly"):
        service.workspace.db.conn.execute("INSERT INTO sample DEFAULT VALUES")


def test_bigquery_connection_uses_project_datasets_and_location(monkeypatch):
    class FakeBigQueryDatabase:
        dialect = "bigquery"

        def __init__(self, project, datasets, location=None):
            self.project = project
            self.datasets = datasets
            self.location = location

    monkeypatch.setattr(bigquery_module, "BigQueryDatabase", FakeBigQueryDatabase)
    monkeypatch.setattr(
        "nl2sql.web.build_catalog",
        lambda db, **_kwargs: Catalog([], dialect=db.dialect),
    )
    service = QueryService(auto_connect=False)

    state = service.connect(
        "BigQuery",
        "my-gcp-project",
        "sales, analytics",
        region="EU",
    )

    assert state["connected"]
    assert state["engine"] == "BigQuery"
    assert state["database"] == "my-gcp-project"
    assert state["location"] == "my-gcp-project"
    assert state["region"] == "EU"
    assert state["schemas"] == "sales,analytics"
    assert service.workspace.db.datasets == ["sales", "analytics"]
    assert service.workspace.db.location == "EU"


def test_bigquery_connection_requires_at_least_one_dataset():
    service = QueryService(auto_connect=False)

    with pytest.raises(ValueError, match="one or more BigQuery dataset IDs"):
        service.connect("BigQuery", "my-gcp-project")


@pytest.mark.parametrize(
    ("project", "datasets", "location", "message"),
    [
        ("bad project", ["sales"], None, "project ID"),
        ("my-gcp-project", ["sales; SELECT 1"], None, "dataset IDs"),
        ("my-gcp-project", ["sales"], "EU West", "processing location"),
    ],
)
def test_bigquery_identifiers_are_validated_before_client_creation(
    project, datasets, location, message
):
    with pytest.raises(ValueError, match=message):
        bigquery_module.BigQueryDatabase(project, datasets, location=location)


def test_bigquery_environment_defaults_are_exposed_without_credentials(monkeypatch, tmp_path):
    monkeypatch.delenv("NL2SQL_DSN", raising=False)
    monkeypatch.setenv("NL2SQL_BQ_PROJECT", "my-gcp-project")
    monkeypatch.setenv("NL2SQL_BQ_DATASETS", "sales,analytics")
    monkeypatch.setenv("NL2SQL_BQ_LOCATION", "EU")

    state = QueryService(root=tmp_path, auto_connect=False).state()

    assert state["engine"] == "BigQuery"
    assert state["location"] == "my-gcp-project"
    assert state["schemas"] == "sales,analytics"
    assert state["region"] == "EU"
