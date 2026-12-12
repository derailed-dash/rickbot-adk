import json

import pytest
from fastapi.testclient import TestClient

from src.main import app

client = TestClient(app)
MOCK_TOKEN = "mock:123:test@example.com:Tester"
HEADERS = {"Authorization": f"Bearer {MOCK_TOKEN}"}


@pytest.mark.asyncio
async def test_dazbo_portfolio_tool_usage():
    """Integration test verifying that the Dazbo persona uses its Firestore portfolio tools."""
    prompt = "What is your experience with Google Cloud and Agentic AI?"
    personality = "Dazbo"

    with client.stream(
        "POST",
        "/chat_stream",
        data={"prompt": prompt, "personality": personality},
        headers=HEADERS,
    ) as response:
        assert response.status_code == 200

        found_portfolio_usage = False
        events = []

        for line in response.iter_lines():
            if line and line.startswith("data: "):
                data_str = line[len("data: ") :].strip()
                try:
                    event_data = json.loads(data_str)
                    events.append(event_data)
                    tool_name = event_data.get("tool_call", {}).get("name")
                    if tool_name in {"search_dazbo_portfolio", "get_dazbo_portfolio_item"}:
                        found_portfolio_usage = True
                except json.JSONDecodeError:
                    continue

        assert found_portfolio_usage, f"Did not find portfolio tool usage in events: {events}"
