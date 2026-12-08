"""Minimal LLM interface so the pipeline is testable without network access."""
from __future__ import annotations

from typing import Callable, Protocol


class LLM(Protocol):
    def complete(self, system: str, user: str) -> str: ...


class LangChainLLM:
    """Wrap any LangChain chat model (ChatOpenAI, ChatAnthropic, ChatVertexAI, ...)."""

    def __init__(self, model):
        self.model = model

    @classmethod
    def from_name(cls, name: str, **kwargs) -> "LangChainLLM":
        """e.g. LangChainLLM.from_name("openai:gpt-4.1", temperature=0)."""
        from langchain.chat_models import init_chat_model

        return cls(init_chat_model(name, **kwargs))

    def complete(self, system: str, user: str) -> str:
        from langchain_core.messages import HumanMessage, SystemMessage

        msg = self.model.invoke([SystemMessage(content=system), HumanMessage(content=user)])
        content = msg.content
        if isinstance(content, list):   # content blocks (e.g. Anthropic)
            content = "".join(b.get("text", "") if isinstance(b, dict) else str(b) for b in content)
        return content


class ScriptedLLM:
    """Test double: returns canned responses in order (or computes them from the prompt)."""

    def __init__(self, responses: list[str | Callable[[str, str], str]]):
        self.responses, self.calls = list(responses), []

    def complete(self, system: str, user: str) -> str:
        self.calls.append((system, user))
        r = self.responses.pop(0) if len(self.responses) > 1 else self.responses[0]
        return r(system, user) if callable(r) else r
