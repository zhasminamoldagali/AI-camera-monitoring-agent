"""Interactive terminal chat that also prints every model tool call and result.

Usage: ``python scripts/chat.py [generic|entity|basic]`` (default: generic).
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import sys

from pydantic_ai.messages import ModelRequest, ModelResponse, ToolCallPart, ToolReturnPart

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))

from app.agent import TOOLSETS, build_agent, default_dependencies  # noqa: E402


def print_tool_trace(messages: list[object]) -> None:
    """Print function calls and returned values from PydanticAI message history."""
    for message in messages:
        if isinstance(message, ModelResponse):
            for part in message.parts:
                if isinstance(part, ToolCallPart):
                    print(f"  → {part.tool_name}({part.args_as_json_str()})")
        elif isinstance(message, ModelRequest):
            for part in message.parts:
                if isinstance(part, ToolReturnPart):
                    print(f"  ← {part.tool_name}: {json.dumps(part.content, ensure_ascii=False, default=str)}")


def main() -> None:
    """Run a multi-turn PydanticAI chat until the user enters exit or quit."""
    if not os.getenv("OPENAI_API_KEY"):
        raise SystemExit("Set OPENAI_API_KEY before starting the chat.")

    toolset = sys.argv[1] if len(sys.argv) > 1 else os.getenv("AGENT_TOOLSET", "generic")
    if toolset not in TOOLSETS:
        raise SystemExit(f"Unknown toolset {toolset!r}; choose one of: {', '.join(TOOLSETS)}")

    agent = build_agent(os.getenv("OPENAI_MODEL", "openai:gpt-4.1-mini"), toolset=toolset)
    deps = default_dependencies()
    history: list[object] = []
    print(f"Чат мониторинга камер, набор инструментов: {toolset}. Введите 'exit' для выхода.")
    while True:
        question = input("\nВы: ").strip()
        if question.lower() in {"exit", "quit", "выход"}:
            return
        if not question:
            continue
        result = agent.run_sync(question, deps=deps, message_history=history)
        print("Вызовы tools:")
        print_tool_trace(result.new_messages())
        print(f"Ответ: {result.output}")
        history = result.all_messages()


if __name__ == "__main__":
    main()
