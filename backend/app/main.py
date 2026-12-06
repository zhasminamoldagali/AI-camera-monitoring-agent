"""HTTP API for the camera-monitoring agent.

The server is stateless: the browser keeps the conversation context and sends
it with every question; the response returns the updated context.
"""

from __future__ import annotations

import asyncio
from functools import lru_cache
import logging
import os
from typing import Any

from fastapi import Depends, FastAPI, HTTPException
from pydantic import BaseModel, Field, ValidationError
from pydantic_ai import Agent
from pydantic_ai.messages import ModelMessage, ModelMessagesTypeAdapter, ModelResponse, ToolCallPart

from .agent import AgentDependencies, build_agent, default_dependencies
from .config import settings

logger = logging.getLogger("camera_agent")


class ChatRequest(BaseModel):
    question: str = Field(min_length=1, max_length=settings.max_question_length)
    history: list[dict[str, Any]] = Field(default_factory=list, description="Context returned by the previous answer")


class ToolCall(BaseModel):
    name: str
    args: str


class ChatResponse(BaseModel):
    answer: str
    history: list[dict[str, Any]]
    tool_calls: list[ToolCall]


@lru_cache
def get_agent() -> Agent[AgentDependencies, str]:
    if settings.model.startswith("openai:") and not os.getenv("OPENAI_API_KEY"):
        raise HTTPException(status_code=500, detail="На сервере не задан OPENAI_API_KEY.")
    return build_agent(settings.model, settings.database_path, settings.toolset)


@lru_cache
def get_dependencies() -> AgentDependencies:
    return default_dependencies(settings.database_path)


def _tool_calls(messages: list[ModelMessage]) -> list[ToolCall]:
    return [
        ToolCall(name=part.tool_name, args=part.args_as_json_str())
        for message in messages
        if isinstance(message, ModelResponse)
        for part in message.parts
        if isinstance(part, ToolCallPart)
    ]


app = FastAPI(title="Camera monitoring agent API")


@app.get("/api/health")
def health() -> dict[str, str]:
    return {"status": "ok", "toolset": settings.toolset}


@app.post("/api/chat", response_model=ChatResponse)
async def chat(
    request: ChatRequest,
    agent: Agent[AgentDependencies, str] = Depends(get_agent),
    deps: AgentDependencies = Depends(get_dependencies),
) -> ChatResponse:
    question = request.question.strip()
    if not question:
        raise HTTPException(status_code=422, detail="Вопрос не должен быть пустым.")
    try:
        history = ModelMessagesTypeAdapter.validate_python(request.history)
    except ValidationError as error:
        raise HTTPException(status_code=400, detail="Контекст чата повреждён. Начните новый чат.") from error

    try:
        result = await asyncio.wait_for(
            agent.run(question, deps=deps, message_history=history),
            timeout=settings.timeout_seconds,
        )
    except asyncio.TimeoutError as error:
        raise HTTPException(
            status_code=504, detail=f"Агент не ответил за {settings.timeout_seconds:g} секунд. Попробуйте ещё раз."
        ) from error
    except Exception as error:  # model/provider errors must reach the user as a readable message
        logger.exception("Agent run failed")
        raise HTTPException(status_code=502, detail=f"Ошибка агента: {error}") from error

    return ChatResponse(
        answer=result.output,
        history=ModelMessagesTypeAdapter.dump_python(result.all_messages(), mode="json"),
        tool_calls=_tool_calls(result.new_messages()),
    )
