"""Live agent evaluation suite scored via Gemini 4 Interactions API structured JSON judge.

Run explicitly via:
    make eval
    # or: uv run pytest -m eval src/tests/evals
"""

from __future__ import annotations

import asyncio
import json
import os
from pathlib import Path
from typing import Any, cast

import pytest
import yaml
from google import genai
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types

from rickbot_agent.agent import get_agent

EVAL_CASES_PATH = Path(__file__).parent / "eval_cases.yaml"
JUDGE_MODEL = "gemini-4-hydrogen"
_JUDGE_RESPONSE_FORMAT = {
    "type": "object",
    "properties": {
        "passed": {"type": "boolean"},
        "reason": {"type": "string"},
    },
    "required": ["passed", "reason"],
}


def _load_cases() -> list[dict[str, Any]]:
    data = yaml.safe_load(EVAL_CASES_PATH.read_text(encoding="utf-8"))
    return list(data.get("cases", []))


def _judge_criterion(client: genai.Client, prompt: str, response: str, criterion: str) -> tuple[bool, str]:
    """Evaluate a binary rubric criterion via stateless Interactions API call."""
    eval_prompt = (
        f"User prompt:\n{prompt}\n\n"
        f"Assistant response:\n{response}\n\n"
        f"Criterion: {criterion}\n"
        "Return JSON with passed (true/false) and a concise one-sentence reason."
    )
    interaction = cast(
        Any,
        client.interactions.create(
            model=JUDGE_MODEL,
            input=eval_prompt,
            store=False,
            response_format=_JUDGE_RESPONSE_FORMAT,
            generation_config={"thinking_level": "low", "max_output_tokens": 1024},
        ),
    )
    raw_text = str(getattr(interaction, "output_text", "") or "{}")
    parsed = json.loads(raw_text)
    return bool(parsed.get("passed", False)), str(parsed.get("reason", ""))


@pytest.mark.eval
@pytest.mark.asyncio
@pytest.mark.parametrize("case", _load_cases(), ids=lambda c: c["id"])
async def test_persona_eval_case(case: dict[str, Any]) -> None:
    """Execute a live persona turn and judge every binary criterion."""
    use_vertex = os.getenv("GOOGLE_GENAI_USE_VERTEXAI", "False").lower() == "true"
    api_key = os.getenv("GEMINI_API_KEY") or os.getenv("GOOGLE_API_KEY")
    if not use_vertex and not api_key:
        pytest.skip("Set GOOGLE_GENAI_USE_VERTEXAI=True (ADC) or GEMINI_API_KEY for live evals")

    agent = get_agent(case["personality"])
    session_service = InMemorySessionService()
    session_id = f"eval-{case['id']}"
    await session_service.create_session(app_name="rickbot_eval", user_id="eval_user", session_id=session_id)

    runner = Runner(agent=agent, app_name="rickbot_eval", session_service=session_service)
    user_msg = types.Content(role="user", parts=[types.Part.from_text(text=case["prompt"])])

    final_text = ""
    called_tools: set[str] = set()
    async with asyncio.timeout(90.0):
        async for event in runner.run_async(user_id="eval_user", session_id=session_id, new_message=user_msg):
            for fc in event.get_function_calls() or []:
                if fc.name:
                    called_tools.add(fc.name)
            if event.is_final_response() and event.content and event.content.parts:
                for part in event.content.parts:
                    if getattr(part, "thought", False) is True:
                        continue
                    if part.text:
                        final_text += part.text

    assert final_text.strip(), f"Empty response for eval case {case['id']}"

    for expected_tool in case.get("expected_tools", []):
        assert expected_tool in called_tools, (
            f"Eval {case['id']}: expected tool '{expected_tool}', observed {sorted(called_tools)}"
        )

    if use_vertex:
        judge_client = genai.Client(
            vertexai=True,
            project=os.getenv("GOOGLE_CLOUD_PROJECT"),
            location=os.getenv("GOOGLE_CLOUD_LOCATION", "global"),
        )
    else:
        judge_client = genai.Client(vertexai=False, api_key=api_key)
    for criterion in case.get("criteria", []):
        passed, reason = _judge_criterion(judge_client, case["prompt"], final_text, criterion)
        assert passed, (
            f"Eval {case['id']} failed criterion: {criterion}\n"
            f"Reason: {reason}\nResponse: {final_text[:300]}"
        )
