"""CLI.

  nl2sql index --pg "$DSN" --cache catalog.json
  nl2sql ask   --pg "$DSN" --cache catalog.json --model openai:gpt-4.1 "Top 3 customers per region by 2024 revenue"
  nl2sql ask   --bq-project my-proj --bq-datasets sales,crm --model anthropic:claude-sonnet-5-5 "..."
  nl2sql agent ...   (LangChain tool-calling agent instead of the deterministic pipeline)
  nl2sql chat ...    (interactive question session; default command)
"""
from __future__ import annotations

import argparse
import logging
import os
import sys

from rich import box
from rich.align import Align
from rich.console import Console, Group
from rich.panel import Panel
from rich.syntax import Syntax
from rich.table import Table as RichTable
from rich.text import Text

from .config import Settings


def run_chat(pipeline, catalog, first_question=None, model=None):
    """Run an interactive question loop against an initialized NL2SQL pipeline."""
    history = []
    show_sql = True
    console = Console()
    logo = {
        "N": ("█   █", "██  █", "█ █ █", "█  ██", "█   █"),
        "L": ("█    ", "█    ", "█    ", "█    ", "█████"),
        "T": ("█████", "  █  ", "  █  ", "  █  ", "  █  "),
        "O": (" ███ ", "█   █", "█   █", "█   █", " ███ "),
        "S": (" ████", "█    ", " ███ ", "    █", "████ "),
        "Q": (" ███ ", "█   █", "█   █", "█  ██", " ████"),
    }

    def render_banner():
        content = []
        for row in range(5):
            line = Text()
            for word_index, (word, style) in enumerate((
                ("NL", "bold bright_cyan"),
                ("TO", "bold bright_white"),
                ("SQL", "bold bright_magenta"),
            )):
                if word_index:
                    line.append("   ")
                for letter in word:
                    line.append(logo[letter][row] + "  ", style=style)
            content.append(Align.center(line))

        subtitle = Text("Natural language in. Useful SQL out.", style="dim")
        metadata = Text()
        metadata.append(pipeline.db.dialect.upper(), style="bold cyan")
        metadata.append(f"  ·  {len(catalog)} tables", style="dim")
        if model:
            metadata.append(f"  ·  {model}", style="dim")
        content.extend((Align.center(subtitle), Align.center(metadata)))
        console.print(Panel(
            Group(*content),
            border_style="bright_blue",
            box=box.ROUNDED,
            padding=(1, 2),
            expand=True,
        ))

    def answer(question):
        history.append(question)
        try:
            with console.status("[bold bright_cyan]Working on your question…[/]", spinner="dots"):
                result = pipeline.ask(question)
        except KeyboardInterrupt:
            console.print(Text("Interrupted.", style="yellow"))
            return

        status_style = "bold green" if result.success else "bold red"
        console.print()
        console.print(Text(result.message or ("Query complete" if result.success else "Query failed"),
                           style=status_style))
        if show_sql and result.sql:
            console.print(Panel(
                Syntax(result.sql, "sql", theme="monokai", word_wrap=True),
                title=Text("Generated SQL", style="bold cyan"),
                border_style="cyan",
                box=box.ROUNDED,
            ))
        for warning in result.warnings:
            console.print(Text(f"Warning: {warning}", style="yellow"))
        if result.result:
            table = RichTable(
                box=box.SIMPLE_HEAVY,
                header_style="bold bright_cyan",
                show_lines=False,
                expand=True,
            )
            for column in result.result.columns:
                table.add_column(Text(str(column), style="bold bright_cyan"), overflow="fold")
            for row in result.result.rows[:20]:
                table.add_row(*[
                    Text("NULL" if value is None else str(value))
                    for value in row
                ])
            console.print(Panel(
                table,
                title=Text(f"Results · {len(result.result.rows)} rows", style="bold"),
                border_style="bright_blue",
                box=box.ROUNDED,
            ))
            if len(result.result.rows) > 20 or result.result.truncated:
                console.print(Text("Showing up to 20 rows.", style="dim"))

    def help_text():
        commands = RichTable(box=box.SIMPLE, show_header=False, pad_edge=False)
        commands.add_column("Command", style="bold cyan")
        commands.add_column("What it does")
        for command, description in (
            ("/help", "Show available commands"),
            ("/tables [filter]", "Browse tables in the connected schema"),
            ("/schema <table>", "Show a table's columns and relationships"),
            ("/history", "List questions from this session"),
            ("/sql [on|off]", "Show or hide generated SQL"),
            ("/clear", "Redraw the welcome screen"),
            ("/exit", "Quit the CLI"),
        ):
            commands.add_row(command, description)
        console.print(Panel(
            commands,
            title=Text("Quick commands", style="bold bright_cyan"),
            border_style="blue",
            box=box.ROUNDED,
        ))

    def read_line():
        console.print(Text("nl2sql", style="bold bright_green") + Text(" › ", style="dim"), end="")
        return input().strip()

    def list_tables(filter_text):
        matches = sorted(
            (table for table in catalog.tables.values()
             if not filter_text or filter_text.casefold() in table.fqn.casefold()),
            key=lambda table: table.fqn.casefold(),
        )
        if not matches:
            console.print(Text("No matching tables.", style="yellow"))
            return
        table = RichTable(box=box.SIMPLE, header_style="bold cyan", expand=True)
        table.add_column("Table", style="bold")
        table.add_column("Columns", justify="right", style="dim")
        for item in matches[:50]:
            table.add_row(item.fqn, str(len(item.columns)))
        console.print(table)
        if len(matches) > 50:
            console.print(Text(f"Showing 50 of {len(matches)} tables. Add a filter to narrow the list.",
                               style="dim"))

    render_banner()
    console.print(Text("Ask a question, or use /help to explore.", style="dim"))
    help_text()
    if first_question:
        answer(first_question)

    while True:
        try:
            line = read_line()
        except (EOFError, KeyboardInterrupt):
            console.print(Text("\nGoodbye.", style="dim"))
            return
        if not line:
            continue
        if not line.startswith("/"):
            answer(line)
            continue

        command, _, argument = line[1:].partition(" ")
        command = command.lower()
        argument = argument.strip()
        if command in ("exit", "quit"):
            console.print(Text("Goodbye.", style="dim"))
            return
        if command == "help":
            help_text()
        elif command == "history":
            if not history:
                console.print(Text("No questions asked in this session.", style="dim"))
            else:
                table = RichTable(box=box.SIMPLE, header_style="bold cyan", expand=True)
                table.add_column("#", justify="right", style="dim")
                table.add_column("Question")
                for index, question in enumerate(history, 1):
                    table.add_row(str(index), question)
                console.print(table)
        elif command == "tables":
            list_tables(argument)
        elif command == "schema":
            table = catalog.get(argument) if argument else None
            if table:
                console.print(Panel(
                    catalog.ddl([table.fqn]),
                    title=Text(table.fqn, style="bold cyan"),
                    border_style="cyan",
                    box=box.ROUNDED,
                ))
            else:
                console.print(Text("Usage: /schema <table> (use /tables to browse tables)", style="yellow"))
        elif command == "sql":
            if argument.lower() not in ("", "on", "off"):
                console.print(Text("Usage: /sql [on|off]", style="yellow"))
            else:
                if argument:
                    show_sql = argument.lower() == "on"
                state = "on" if show_sql else "off"
                console.print(Text(f"SQL display {state}.", style="green"))
        elif command == "clear":
            console.clear()
            render_banner()
        else:
            console.print(Text(f"Unknown command: /{command}. Type /help for available commands.",
                               style="yellow"))


def _db(args):
    if args.pg:
        from .db.postgres import PostgresDatabase
        return PostgresDatabase(args.pg)
    if args.bq_project:
        from .db.bigquery import BigQueryDatabase
        return BigQueryDatabase(args.bq_project, args.bq_datasets.split(","))
    if args.sqlite:
        from .db.sqlite import SQLiteDatabase
        return SQLiteDatabase(args.sqlite)
    sys.exit("specify --pg, --bq-project or --sqlite")


def _embedder(args):
    if args.embeddings == "hashing":
        from .retrieval.embeddings import HashingEmbedder
        return HashingEmbedder(512)
    from langchain.embeddings import init_embeddings  # langchain >= 0.3.9
    from .retrieval.embeddings import LangChainEmbedder
    emb = init_embeddings(args.embeddings)
    return LangChainEmbedder(emb, len(emb.embed_query("dimension probe")))


def _store(args, dim):
    dsn = args.vector_dsn or args.pg
    if dsn:
        from .retrieval.store import PgVectorStore
        return PgVectorStore(dsn, dim)
    from .retrieval.store import InMemoryStore
    return InMemoryStore()


def _parse_args(argv=None):
    p = argparse.ArgumentParser(
        "nl2sql",
        description="Ask natural-language questions of your database.",
        epilog="Run without a command to start an interactive session.",
    )
    p.add_argument("command", nargs="?", choices=["index", "ask", "agent", "chat"], default="chat")
    p.add_argument("question", nargs="?")
    p.add_argument("--version", action="version", version="nl2sql 0.1.0")
    p.add_argument("--pg"); p.add_argument("--sqlite")
    p.add_argument("--bq-project"); p.add_argument("--bq-datasets", default="")
    p.add_argument("--schemas", help="comma-separated schemas/datasets to include")
    p.add_argument("--vector-dsn", help="Postgres+pgvector DSN for the schema index (defaults to --pg)")
    p.add_argument("--cache", default="catalog.json")
    p.add_argument("--model", default=os.environ.get("NL2SQL_MODEL", "openai:gpt-4.1"))
    p.add_argument("--embeddings", default=os.environ.get("NL2SQL_EMBEDDINGS", "openai:text-embedding-3-small"))
    p.add_argument("--no-verify-joins", action="store_true")
    p.add_argument("--reindex", action="store_true")
    p.add_argument("-v", "--verbose", action="store_true")
    return p.parse_intermixed_args(argv)


def main(argv=None):
    a = _parse_args(argv)
    logging.basicConfig(level=logging.INFO if a.verbose else logging.WARNING, format="%(levelname)s %(message)s")

    from .builder import build_catalog
    from .retrieval.retriever import SchemaRetriever

    db = _db(a)
    s = Settings(dialect=db.dialect)
    cat = build_catalog(db, schemas=a.schemas.split(",") if a.schemas else None, cache_path=a.cache,
                        verify_joins=not a.no_verify_joins, settings=s)
    emb = _embedder(a)
    store = _store(a, emb.dim)
    retriever = SchemaRetriever(cat, store, emb, top_k_tables=s.top_k_tables, min_join_confidence=s.min_join_confidence)
    if a.command == "index" or a.reindex or not (a.vector_dsn or a.pg):
        print(f"indexed {retriever.index()} schema documents ({len(cat)} tables, {len(cat.relationships)} joins)")
        if a.command == "index":
            return
    if a.command not in ("chat",) and not a.question:
        sys.exit("question required")

    if a.command == "agent":
        from .agent.lc_agent import build_agent
        agent = build_agent(a.model, db, cat, retriever, s)
        out = agent.invoke({"messages": [{"role": "user", "content": a.question}]})
        print(out["messages"][-1].content)
        return

    from .agent.llm import LangChainLLM
    from .agent.pipeline import NL2SQL
    pipeline = NL2SQL(db, cat, retriever, LangChainLLM.from_name(a.model, temperature=0), s)
    if a.command == "chat":
        run_chat(pipeline, cat, a.question, model=a.model)
        return

    ans = pipeline.ask(a.question)
    for i, at in enumerate(ans.attempts, 1):
        print(f"-- attempt {i}: {at.stage}" + (f" | {at.error.splitlines()[0][:120]}" if at.error else ""))
    print(f"\n{ans.sql}\n")
    if ans.optimization:
        print(f"-- optimizer: {ans.optimization}")
    print(ans.result.preview(20) if ans.result else ans.message)


if __name__ == "__main__":
    main()
