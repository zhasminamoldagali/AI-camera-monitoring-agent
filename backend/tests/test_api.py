"""HTTP API checks with a scripted model instead of OpenAI (no API key needed)."""

import asyncio
import unittest

from fastapi.testclient import TestClient
from pydantic_ai.messages import ModelMessage, ModelRequest, ModelResponse, TextPart, ToolCallPart, UserPromptPart
from pydantic_ai.models.function import AgentInfo, FunctionModel

from app.agent import build_agent
from app.main import app, get_agent


def scripted_model(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
    """Count records once, then answer; on a follow-up, report how many questions were in context."""
    questions = [
        part.content
        for message in messages
        if isinstance(message, ModelRequest)
        for part in message.parts
        if isinstance(part, UserPromptPart)
    ]
    last = messages[-1]
    if len(questions) == 1 and isinstance(last, ModelRequest) and isinstance(last.parts[-1], UserPromptPart):
        return ModelResponse(parts=[ToolCallPart("get_aggregate", {"table": "monitoring_history"})])
    if len(questions) == 1:
        count = last.parts[0].content["rows"][0]["count"]
        return ModelResponse(parts=[TextPart(f"Всего замеров: {count}")])
    return ModelResponse(parts=[TextPart(f"Вопросов в контексте: {len(questions)}")])


async def slow_model(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
    await asyncio.sleep(5)
    return ModelResponse(parts=[TextPart("поздно")])


class ChatApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.client = TestClient(app)

    def tearDown(self) -> None:
        app.dependency_overrides.clear()

    def use_model(self, model: FunctionModel) -> None:
        app.dependency_overrides[get_agent] = lambda: build_agent(model, toolset="generic")

    def test_answer_tool_calls_and_follow_up_context(self) -> None:
        self.use_model(FunctionModel(scripted_model))
        first = self.client.post("/api/chat", json={"question": "Сколько всего замеров?"})
        self.assertEqual(first.status_code, 200, first.text)
        body = first.json()
        self.assertEqual(body["answer"], "Всего замеров: 108")
        self.assertEqual([call["name"] for call in body["tool_calls"]], ["get_aggregate"])

        second = self.client.post("/api/chat", json={"question": "А вчера?", "history": body["history"]})
        self.assertEqual(second.status_code, 200, second.text)
        self.assertEqual(second.json()["answer"], "Вопросов в контексте: 2")

    def test_rejects_empty_question_and_broken_history(self) -> None:
        self.use_model(FunctionModel(scripted_model))
        self.assertEqual(self.client.post("/api/chat", json={"question": "   "}).status_code, 422)
        broken = self.client.post("/api/chat", json={"question": "Привет", "history": [{"kind": "nonsense"}]})
        self.assertEqual(broken.status_code, 400)

    def test_timeout_returns_504(self) -> None:
        from app import main

        self.use_model(FunctionModel(slow_model))
        original = main.settings
        main.settings = type(original)(**{**original.__dict__, "timeout_seconds": 0.1})
        try:
            response = self.client.post("/api/chat", json={"question": "Сколько камер?"})
        finally:
            main.settings = original
        self.assertEqual(response.status_code, 504)

    def test_health(self) -> None:
        self.assertEqual(self.client.get("/api/health").json()["status"], "ok")


if __name__ == "__main__":
    unittest.main()
