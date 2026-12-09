# nl2sql-agent

Natural-language → **complex, validated, cost-checked SQL** over large, *undocumented* schemas,
with a bounded self-correction loop. PostgreSQL and BigQuery (SQLite for tests).

```
                 ┌───────────── offline (once per schema change) ─────────────┐
  database ──►   introspect ──► infer + verify joins ──► auto-document ──► embed ──► pgvector
                 (catalogs,      (naming heuristics +     (heuristic or       (table + column
                  pg_stats)       value-inclusion test)    batched LLM)         docs, hybrid)
                 └────────────────────────────────────────────────────────────┘

  question ─► hybrid retrieval ─► join-graph bridging ─► LLM generate ─► SQLGlot validate ─► EXPLAIN/dry-run
                (dense + lexical,   (Steiner approx:        (plan, then      (parse/transpile,    (semantic errors
                 RRF fusion)         adds bridge tables      SQL)             read-only, tables,   for free; cost
                                     + explicit ON paths)                     columns, lints)      budget)
                                                                                    │
     answer ◄── learn example ◄── empty-result value probe ◄── execute ◄── cost-verified SQLGlot rewrite
                                                    ▲                │ any failure
                                                    └─── repair ◄────┘  (classified error + schema-grounded
                                                                         hints + expanded context; no repeats)
```

## What makes it work on a messy enterprise DB

| Problem | Mechanism | Where |
|---|---|---|
| No FKs, cryptic names (`ord_hdr.cust_ref`) | Candidate joins from naming (abbreviation dictionary, prefix stripping, singularisation, first/last-token matching) and shared key names, then **verified against data**: sampled child values must appear in the parent key (≥60%). O(columns) indexing, so 3k tables × 26 cols infers in well under a second. | `schema/relationships.py` |
| Thousands of tables don't fit in a prompt | Table **and column** documents in pgvector (HNSW) + Postgres full-text, fused with Reciprocal Rank Fusion. Column docs carry sample values, so "cancelled orders" can find `stat_cd`. | `retrieval/store.py`, `retriever.py` |
| Multi-join questions pick wrong / missing tables | Join graph over verified relationships; the question's tables are connected via shortest confident paths, **bridge tables are added automatically** and the LLM gets explicit ON-conditions. | `retrieval/join_graph.py` |
| Hallucinated tables/columns | SQLGlot parse + catalog check of *every* table and `alias.column` (SQLGlot alone doesn't check that a qualified column exists), with "did you mean" and "column `x` lives in table `y` — join it". | `sqlcheck/validator.py` |
| Wrong dialect | Parse in the target dialect; if that fails, parse as postgres/bigquery/mysql/… and **transpile**. | `validator._parse` |
| Dangerous SQL | Single statement, query root only, AST walk rejects DML/DDL anywhere (incl. data-modifying CTEs), denylisted functions (`pg_sleep`, `dblink`…). Plus read-only transactions / `query_only` / IAM at the engine. | `validator`, `db/*` |
| Classic semantic bugs | Errors: aggregate in WHERE, window in WHERE. Warnings: cartesian joins, `NOT IN (subquery)` NULL trap, non-sargable predicates, `SELECT *`. | `validator._lint` |
| Expensive queries | `EXPLAIN (FORMAT JSON)` / BigQuery dry run before execution; over-budget plans go back to repair with full-scan details. SQLGlot optimizer rewrite (predicate pushdown, subquery unnesting, join/CTE elimination) is **kept only if the planner says it's ≥10% cheaper**. | `sqlcheck/optimizer.py` |
| Raw DB errors are poor repair signals | 12 error classes across Postgres/BigQuery/SQLite messages → targeted hints (nearest columns, owning tables, column types, dialect idioms); related tables are pulled into the repair context; identical SQL is never retried. | `agent/repair.py` |
| "Runs fine, returns nothing" | Empty results trigger a value probe on string filters ('cancelled' → actual `'CNCL'`). | `agent/probe.py` |
| Repeat questions | Verified question→SQL pairs are stored and retrieved as few-shots. | `retriever.add_example` |

## Two ways to run it

- **`NL2SQL` pipeline** (`agent/pipeline.py`): deterministic state machine, bounded attempts, full trace. Select **NL2SQL pipeline** in the web composer or use the CLI's `ask` / `chat` commands.
- **LangChain agent** (`agent/lc_agent.py`): follows a tool-calling SQL-agent loop (find tables → get schema → check query → run → rewrite on error) with `search_schema`, `describe_tables`, `check_sql`, and `run_sql` tools. Select **LangChain agent** in the web composer or use the CLI's `agent` command. Requires a model that supports tool calling. Uses `langchain.agents.create_agent` (≥1.0), falling back to `langgraph.prebuilt.create_react_agent`.

## Quick start

```bash
pip install -e ".[all]"
docker compose up -d                      # Postgres 16 + pgvector, seeded "legacy ERP" (no FKs)
export OPENAI_API_KEY=...                 # or use --model anthropic:claude-sonnet-5-5 etc.
DSN=postgresql://nl2sql:nl2sql@localhost:5432/erp

nl2sql index --pg $DSN --cache catalog.json -v
nl2sql ask   --pg $DSN --cache catalog.json \
  "Top 3 product categories by units sold in each sales channel"
nl2sql agent --pg $DSN --cache catalog.json "Which region has the highest return rate?"
nl2sql chat  --pg $DSN --cache catalog.json
# Or pass an initial question: nl2sql chat --pg $DSN "Which region has the highest return rate?"

python eval/run_eval.py --pg $DSN eval/questions.jsonl   # execution accuracy + self-correction gain
```

The interactive session has a colored welcome screen, syntax-highlighted SQL,
formatted result tables, and a thinking indicator. Commands include `/help`,
`/tables [text]`, `/schema <table>`, `/history`, `/sql [on|off]`, `/clear`, and
`/exit`. SQL is shown by default. Existing `ask`, `agent`, and `index` commands
remain available.

### Local web workspace

The web UI is a React + TypeScript app. Install its Node dependencies once:

```powershell
npm install
```

For development, use two terminals from the project root:

```powershell
# Terminal 1: Python API and database connection
python app.py

# Terminal 2: React development server
npm run dev
```

Open http://127.0.0.1:5173. For a built app served by the Python server:

```powershell
npm run build
python app.py
```

Then open http://127.0.0.1:8501. The app shows live schema metadata, query
results, and process-local history from the connected database (not sample UI
data). Use **Settings** to connect a SQLite file, PostgreSQL URI, or BigQuery project
and choose the AI provider/model. Database access is read-only; manual SQL is
validated before execution.

The composer mode menu lets you choose how a question is handled:

- **NL2SQL pipeline** — the deterministic pipeline generates SQL, validates
  and plans it, then executes read-only with a bounded repair loop.
- **LangChain agent** — a tool-calling agent chooses when to search and inspect
  schema, validate SQL, and run a query. It requires a model that supports tool
  calling; its database tools independently enforce read-only validation,
  planning, cost limits, timeouts, and row limits.
- **Ask** — answers questions from the retrieved schema without running SQL.
- **Explain** — explains pasted SQL in plain English without running it. Use
  Ctrl+Enter to submit multi-line SQL.
- The chat composer stays docked at the bottom while the conversation scrolls.
  **Stop** prevents either agent mode from starting later tool/query steps once
  the current model call returns; an in-progress model-provider call cannot be
  interrupted mid-generation.

SQL validation checks syntax, schema references, read-only safety, and whether
the database can plan the query; it cannot guarantee that a query matches the
intended business definition. State metric definitions explicitly. When the
available schema cannot support a reliable answer, Agent now reports what
information is missing instead of guessing a substitute query.

The app uses the configured demo database by default when `demo.sqlite` exists.
To start it against your own database, set one of these before launching:

```powershell
# SQLite
$env:NL2SQL_SQLITE = "C:\data\your-database.sqlite"

# Or PostgreSQL / Supabase
$env:NL2SQL_DSN = "postgresql://user:password@host:5432/database"
$env:NL2SQL_SCHEMAS = "public"

# Or BigQuery (uses Google Application Default Credentials)
$env:NL2SQL_BQ_PROJECT = "your-gcp-project"
$env:NL2SQL_BQ_DATASETS = "sales,analytics"
# Optional; set this when your datasets are outside the default US location.
$env:NL2SQL_BQ_LOCATION = "EU"

# Set the model and its provider key for natural-language queries
$env:NL2SQL_MODEL = "google_genai:gemini-3.5-flash-lite"
$env:GOOGLE_API_KEY = "your-key"
python app.py
```

For BigQuery, install the BigQuery dependency with `pip install -e ".[bigquery]"`,
then configure Google Application Default Credentials on the machine running
the app (for local development, `gcloud auth application-default login`). In
Settings, choose **Google BigQuery**, enter the GCP project ID and comma-separated
dataset IDs, and optionally set the processing location. The app does not accept
or store service-account key files. Grant the ADC identity BigQuery Data Viewer
on the selected datasets and BigQuery Job User on the project. Queries run
read-only and are subject to the 50 GiB bytes-processed cap.

The server binds to `127.0.0.1` only. PostgreSQL credentials and provider API
keys entered in Settings are kept in process memory, not returned to the
browser or written into query history. Query history is held in server memory
and is cleared when the app restarts or the database connection changes. The
default web port is 8501; override it with `NL2SQL_WEB_PORT`.

The BigQuery CLI is also available:
`nl2sql ask --bq-project my-proj --bq-datasets sales,crm "your question"`.
The web app keeps its schema index in memory; the CLI can optionally use
`--vector-dsn` for a persistent pgvector index.

### SQLite demo (no Docker)

From PowerShell, create and query a small local database with region and return data:

```powershell
python -c "import sqlite3; db=sqlite3.connect('demo.sqlite'); db.executescript(open(r'demo\seed_sqlite.sql', encoding='utf-8').read()); db.close()"
nl2sql ask --sqlite .\demo.sqlite --cache .\sqlite-demo-catalog.json `
  --model google_genai:gemini-3.5-flash-lite --embeddings hashing `
  "Which region has the highest return rate based on returned order lines divided by all order lines?"
```

Set `GOOGLE_API_KEY` before running if using the Gemini model. The SQLite database is local; this command does not use Supabase or pgvector.

Python:

```python
from nl2sql.builder import build_pipeline
from nl2sql.db.postgres import PostgresDatabase
from nl2sql.agent.llm import LangChainLLM
from nl2sql.retrieval.embeddings import LangChainEmbedder
from nl2sql.retrieval.store import PgVectorStore
from langchain_openai import OpenAIEmbeddings

db = PostgresDatabase(DSN)
emb = LangChainEmbedder(OpenAIEmbeddings(model="text-embedding-3-small"), dim=1536)
nl2sql = build_pipeline(db, LangChainLLM.from_name("openai:gpt-4.1", temperature=0), emb,
                        PgVectorStore(DSN, 1536), cache_path="catalog.json")
ans = nl2sql.ask("Month-over-month change in shipped orders in 2024")
print(ans.sql, ans.result.preview(), [a.stage for a in ans.attempts])
```

## Layout

```
nl2sql/
  schema/     model.py (catalog), relationships.py (join inference+verification), describe.py, naming.py
  db/         base.py, postgres.py, bigquery.py, sqlite.py      — read-only adapters, EXPLAIN/dry-run
  retrieval/  embeddings.py, store.py (pgvector + in-memory), join_graph.py, retriever.py
  sqlcheck/   validator.py (SQLGlot), optimizer.py (planner-verified rewrites)
  agent/      pipeline.py (self-correcting loop), repair.py, probe.py, prompts.py, llm.py, lc_agent.py
  builder.py, cli.py, config.py, web.py
QueryAI · SQL workspace.html   nl2sql-ui.js   app.py
demo/seed_postgres.sql   eval/run_eval.py   tests/
```

## Production notes

- **Use a read-only role** (the seed creates `nl2sql_ro`). The validator is defence in depth, not the only guard.
- Introspection reads `pg_stats` for sample values and distinctness, so no table scans are needed. Run `ANALYZE` first. On BigQuery, samples come from the free `tabledata.list` API.
- Join verification runs ≤500 bounded sample queries at indexing time. Disable it with `--no-verify-joins` on very locked-down systems.
- Re-index when the schema changes. Few-shot learning stores only queries that executed successfully, but "executed" doesn't mean "correct": in regulated settings, set `learn_from_success=False` and curate examples.
- All knobs live in `config.Settings`: attempts, row limit, timeouts, cost/bytes budgets, top-k, join confidence, optimizer, probing.
