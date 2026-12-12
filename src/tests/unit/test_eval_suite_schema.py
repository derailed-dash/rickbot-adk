"""Offline schema validation for eval_cases.yaml so eval definitions never rot."""

from pathlib import Path

import yaml

from rickbot_agent.personality import get_personalities

EVAL_CASES_PATH = Path(__file__).resolve().parents[1] / "evals" / "eval_cases.yaml"


def test_eval_cases_yaml_schema_and_personalities_are_valid():
    data = yaml.safe_load(EVAL_CASES_PATH.read_text(encoding="utf-8"))
    cases = data.get("cases", [])
    assert len(cases) >= 3

    valid_personalities = set(get_personalities().keys())
    valid_tools = {"SearchAgent", "RagAgent", "search_dazbo_portfolio", "get_dazbo_portfolio_item"}
    seen_ids: set[str] = set()
    for case in cases:
        assert case["id"] not in seen_ids, f"Duplicate eval id: {case['id']}"
        seen_ids.add(case["id"])
        assert case["personality"] in valid_personalities
        assert isinstance(case["prompt"], str) and case["prompt"].strip()
        assert isinstance(case["criteria"], list) and len(case["criteria"]) >= 1
        expected_tools = case.get("expected_tools", [])
        assert isinstance(expected_tools, list)
        for tool_name in expected_tools:
            assert tool_name in valid_tools, f"Unknown expected_tool '{tool_name}' in {case['id']}"
