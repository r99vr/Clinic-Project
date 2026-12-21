"""Test doubles for the worker agents."""

from __future__ import annotations

from dataclasses import dataclass, field

from pydantic_ai.messages import ModelMessage, ModelResponse, TextPart, ToolCallPart
from pydantic_ai.models.function import AgentInfo, FunctionModel

from app.bot.sender import Keyboard


@dataclass
class FakeMessenger:
    sent: list[dict] = field(default_factory=list)
    edits: list[dict] = field(default_factory=list)
    fail_for: set[int] = field(default_factory=set)
    _next_id: int = 1000

    async def send(self, chat_id: int, text: str, buttons: Keyboard | None = None) -> int | None:
        if chat_id in self.fail_for:
            return None
        self._next_id += 1
        self.sent.append({"chat_id": chat_id, "text": text, "buttons": buttons, "message_id": self._next_id})
        return self._next_id

    async def edit(self, chat_id: int, message_id: int, text: str) -> None:
        self.edits.append({"chat_id": chat_id, "message_id": message_id, "text": text})

    def to(self, chat_id: int) -> list[dict]:
        return [m for m in self.sent if m["chat_id"] == chat_id]


def model_returning(value) -> FunctionModel:
    """A model that answers every prompt with `value` (text, or args for the output tool)."""

    def fn(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        if info.output_tools:
            args = value if isinstance(value, dict) else {"response": value}
            return ModelResponse(parts=[ToolCallPart(info.output_tools[0].name, args)])
        return ModelResponse(parts=[TextPart(value)])

    return FunctionModel(fn)


def failing_model() -> FunctionModel:
    def fn(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        raise RuntimeError("model down")

    return FunctionModel(fn)
