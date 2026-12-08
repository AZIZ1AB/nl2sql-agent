from types import SimpleNamespace

from nl2sql.cli import _parse_args, run_chat
from nl2sql.schema.model import Catalog, Table


def test_cli_accepts_question_after_options():
    args = _parse_args([
        "ask",
        "--pg", "postgresql://user:pass@host/db",
        "--cache", "catalog.json",
        "Which region has the highest return rate?",
    ])

    assert args.command == "ask"
    assert args.pg == "postgresql://user:pass@host/db"
    assert args.question == "Which region has the highest return rate?"


class FakePipeline:
    def __init__(self):
        self.questions = []
        self.db = SimpleNamespace(dialect="sqlite")

    def ask(self, question):
        self.questions.append(question)
        return SimpleNamespace(
            success=True,
            message="answered",
            sql="SELECT 1",
            warnings=[],
            result=SimpleNamespace(columns=["value"], rows=[(1,)], truncated=False),
        )


def test_chat_commands_and_questions(monkeypatch, capsys):
    pipeline = FakePipeline()
    catalog = Catalog([
        Table(schema="main", name="orders", columns=[]),
        Table(schema="main", name="customers", columns=[]),
    ])
    lines = iter([
        "/tables orders",
        "/sql off",
        "count orders",
        "/history",
        "/exit",
    ])
    monkeypatch.setattr("builtins.input", lambda: next(lines))

    run_chat(pipeline, catalog)

    output = capsys.readouterr().out
    assert pipeline.questions == ["count orders"]
    assert "main.orders" in output
    assert "count orders" in output
    assert "SQL display off." in output
    assert "SELECT 1" not in output
    assert "value" in output
    assert "1" in output


def test_chat_runs_initial_question(monkeypatch):
    pipeline = FakePipeline()
    catalog = Catalog([])
    monkeypatch.setattr("builtins.input", lambda: "/exit")

    run_chat(pipeline, catalog, "initial question")

    assert pipeline.questions == ["initial question"]
