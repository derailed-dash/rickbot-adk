"""Unit tests for direct read-only Firestore portfolio tools and Dazbo agent wiring."""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from rickbot_agent import agent as agent_module
from rickbot_agent import portfolio_tools
from rickbot_agent.personality import Personality


class _FakeSnap:
    def __init__(self, doc_id: str, data: dict[str, Any] | None) -> None:
        self.id = doc_id
        self._data = data
        self.exists = data is not None

    def to_dict(self) -> dict[str, Any] | None:
        return dict(self._data) if self._data is not None else None


class _FakeCollection:
    def __init__(self, docs: dict[str, dict[str, Any]]) -> None:
        self._docs = docs
        self._selected: tuple[str, ...] | None = None

    def select(self, fields: tuple[str, ...]) -> _FakeCollection:
        projected = _FakeCollection(self._docs)
        projected._selected = fields
        return projected

    async def stream(self):
        for doc_id, data in self._docs.items():
            if self._selected is not None:
                projected_data = {k: v for k, v in data.items() if k in self._selected}
                yield _FakeSnap(doc_id, projected_data)
            else:
                yield _FakeSnap(doc_id, data)

    def document(self, doc_id: str) -> Any:
        doc_ref = MagicMock()
        doc_ref.get = AsyncMock(return_value=_FakeSnap(doc_id, self._docs.get(doc_id)))
        return doc_ref


class _FakeAsyncClient:
    def __init__(self, collections: dict[str, dict[str, dict[str, Any]]]) -> None:
        self._collections = collections
        self.stream_calls = 0

    def collection(self, name: str) -> _FakeCollection:
        self.stream_calls += 1
        return _FakeCollection(self._collections.get(name, {}))


@pytest.fixture(autouse=True)
def _reset_cache() -> None:
    portfolio_tools.clear_portfolio_cache()


@pytest.mark.asyncio
async def test_search_dazbo_portfolio_filters_private_blogs_and_uses_cache() -> None:
    fake_db = _FakeAsyncClient(
        {
            "projects": {
                "rickbot-adk": {
                    "title": "Rickbot ADK",
                    "description": "Multi-personality chatbot on Cloud Run",
                    "tags": ["adk", "gemini"],
                    "repo_url": "https://github.com/derailed-dash/rickbot-adk",
                }
            },
            "blogs": {
                "public-blog": {
                    "title": "Harness Engineering with Google",
                    "summary": "Building reliable agents on Google Cloud",
                    "tags": ["agents", "gemini"],
                    "url": "https://darrenlester.net/blog/harness",
                    "is_private": False,
                },
                "secret-draft": {
                    "title": "Unpublished Gemini Draft",
                    "summary": "Private notes",
                    "tags": ["gemini"],
                    "is_private": True,
                },
            },
            "videos": {
                "vid-1": {
                    "title": "ADK Deep Dive",
                    "description": "Walkthrough of ADK",
                    "video_url": "https://youtube.com/watch?v=123",
                    "publish_date": "2026-01-01",
                }
            },
        }
    )

    with patch("rickbot_agent.portfolio_tools._get_portfolio_client", return_value=fake_db):
        res1 = await portfolio_tools.search_dazbo_portfolio("gemini")
        res2 = await portfolio_tools.search_dazbo_portfolio("adk")

    assert "Rickbot ADK" in res1
    assert "Harness Engineering with Google" in res1
    assert "Unpublished Gemini Draft" not in res1
    assert "Portfolio totals: 1 projects, 1 blogs, 1 videos (3 public items total)" in res1
    assert "ADK Deep Dive" in res2
    # Only 3 collection() calls on cold load; second search hit the RAM cache
    assert fake_db.stream_calls == 3


@pytest.mark.asyncio
async def test_search_dazbo_portfolio_token_fallback_and_not_found() -> None:
    fake_db = _FakeAsyncClient(
        {
            "projects": {},
            "blogs": {
                "b1": {
                    "title": "Migrating Apps to Gemini 4",
                    "summary": "Interactions API and ADK 2.x patterns",
                    "tags": ["adk", "interactions"],
                    "url": "https://example.com/b1",
                }
            },
            "videos": {},
        }
    )

    with patch("rickbot_agent.portfolio_tools._get_portfolio_client", return_value=fake_db):
        fallback = await portfolio_tools.search_dazbo_portfolio("interactions migration patterns")
        missing = await portfolio_tools.search_dazbo_portfolio("quantum teleportation")

    assert "Migrating Apps to Gemini 4" in fallback
    assert missing.startswith("NOT_FOUND:")


@pytest.mark.asyncio
async def test_get_dazbo_portfolio_item_allowlist_privacy_and_truncation() -> None:
    fake_db = _FakeAsyncClient(
        {
            "content": {"about": {"title": "About Dazbo", "bio": "UK-based Google Cloud Chief Technologist."}},
            "blogs": {
                "private-1": {"title": "Secret", "markdown_content": "Top secret", "is_private": True},
                "huge-1": {"title": "Huge Post", "markdown_content": "A" * 20_000, "is_private": False},
            },
        }
    )

    with patch("rickbot_agent.portfolio_tools._get_portfolio_client", return_value=fake_db):
        about = await portfolio_tools.get_dazbo_portfolio_item("content", "about")
        private = await portfolio_tools.get_dazbo_portfolio_item("blogs", "private-1")
        huge = await portfolio_tools.get_dazbo_portfolio_item("blogs", "huge-1")
        bad_col = await portfolio_tools.get_dazbo_portfolio_item("users", "admin")
        bad_id = await portfolio_tools.get_dazbo_portfolio_item("blogs", "../secret")

    assert "About Dazbo" in about
    assert "UK-based Google Cloud Chief Technologist." in about
    # Private doc returns identical NOT_FOUND message as missing doc (no existence oracle)
    assert private == "NOT_FOUND: Document 'blogs/private-1' does not exist."
    assert huge.endswith("... [truncated]")
    assert bad_col.startswith("INVALID_COLLECTION:")
    assert bad_id.startswith("INVALID_DOC_ID:")


@pytest.mark.asyncio
async def test_search_dazbo_portfolio_caps_empty_query_and_handles_two_char_tokens() -> None:
    many_projects = {
        f"proj-{i}": {"title": f"AI Project {i}", "description": "Desc", "tags": ["ai"]}
        for i in range(40)
    }
    fake_db = _FakeAsyncClient({"projects": many_projects, "blogs": {}, "videos": {}})

    with patch("rickbot_agent.portfolio_tools._get_portfolio_client", return_value=fake_db):
        all_res = await portfolio_tools.search_dazbo_portfolio("")
        ai_res = await portfolio_tools.search_dazbo_portfolio("AI")

    assert "Showing first 15 of 40." in all_res
    assert "Portfolio totals: 40 projects, 0 blogs, 0 videos" in all_res
    assert "AI Project 0" in ai_res


@pytest.mark.asyncio
async def test_search_dazbo_portfolio_interleaves_collections_on_broad_queries() -> None:
    fake_db = _FakeAsyncClient(
        {
            "projects": {f"p{i}": {"title": f"Gemini Project {i}", "description": "Desc"} for i in range(15)},
            "blogs": {f"b{i}": {"title": f"Gemini Blog {i}", "summary": "Summary"} for i in range(5)},
            "videos": {f"v{i}": {"title": f"Gemini Video {i}", "description": "Desc"} for i in range(3)},
        }
    )

    with patch("rickbot_agent.portfolio_tools._get_portfolio_client", return_value=fake_db):
        res = await portfolio_tools.search_dazbo_portfolio("gemini")

    assert "Showing first 15 of 23." in res
    assert "[Project] ID: p0" in res
    assert "[Blog] ID: b0" in res
    assert "[Video] ID: v0" in res


@pytest.mark.asyncio
async def test_search_dazbo_portfolio_enforces_max_search_chars_and_ai_summary_truncation() -> None:
    fake_db = _FakeAsyncClient(
        {
            "projects": {},
            "blogs": {
                f"b{i}": {
                    "title": f"Harness Engineering Deep Dive {i} " + ("X" * 120),
                    "summary": "",
                    "ai_summary": "Harness " + ("detail " * 80),
                    "tags": ["harness"],
                    "url": f"https://example.com/b{i}",
                }
                for i in range(10)
            },
            "videos": {},
        }
    )

    with (
        patch("rickbot_agent.portfolio_tools._get_portfolio_client", return_value=fake_db),
        patch.object(portfolio_tools, "_MAX_SEARCH_CHARS", 800),
    ):
        res = await portfolio_tools.search_dazbo_portfolio("harness")

    assert "AI Summary:" in res
    assert res.endswith("\n... [truncated]")


def test_truncate_snippet_breaks_on_word_boundary() -> None:
    snippet = portfolio_tools._truncate_snippet("alpha beta gamma delta epsilon", max_chars=18)
    assert snippet == "alpha beta..."
    assert len(snippet) <= 18


@pytest.mark.asyncio
async def test_search_dazbo_portfolio_truncates_long_descriptions_and_summaries() -> None:
    long_text = "Harness engineering " + ("word " * 120)
    fake_db = _FakeAsyncClient(
        {
            "projects": {
                "p1": {
                    "title": "Harness Demo",
                    "description": long_text,
                    "tags": ["harness"],
                }
            },
            "blogs": {
                "b1": {
                    "title": "Harness Blog",
                    "summary": long_text,
                    "tags": ["harness"],
                    "url": "https://example.com/b1",
                }
            },
            "videos": {
                "v1": {
                    "title": "Harness Video",
                    "description": long_text,
                    "video_url": "https://youtube.com/watch?v=1",
                    "publish_date": "2026-01-01",
                }
            },
        }
    )

    with patch("rickbot_agent.portfolio_tools._get_portfolio_client", return_value=fake_db):
        res = await portfolio_tools.search_dazbo_portfolio("harness")

    assert "Harness Demo" in res
    assert "Harness Blog" in res
    assert "Harness Video" in res
    assert len(res) < 1500
    assert res.count("...") == 3


@pytest.mark.asyncio
async def test_portfolio_tools_degrade_gracefully_on_firestore_errors() -> None:
    broken_db = MagicMock()
    broken_db.collection.side_effect = RuntimeError("Firestore unavailable")

    with patch("rickbot_agent.portfolio_tools._get_portfolio_client", return_value=broken_db):
        search_res = await portfolio_tools.search_dazbo_portfolio("gemini")
        item_res = await portfolio_tools.get_dazbo_portfolio_item("content", "about")

    assert search_res.startswith("PORTFOLIO_UNAVAILABLE:")
    assert item_res.startswith("PORTFOLIO_UNAVAILABLE:")


@pytest.mark.asyncio
async def test_portfolio_tools_reject_dot_and_dunder_doc_ids() -> None:
    assert (await portfolio_tools.get_dazbo_portfolio_item("blogs", ".")).startswith("INVALID_DOC_ID:")
    assert (await portfolio_tools.get_dazbo_portfolio_item("blogs", "__reserved__")).startswith("INVALID_DOC_ID:")


@pytest.mark.asyncio
async def test_short_tokens_match_whole_words_and_multiword_supplements_exact_hits() -> None:
    fake_db = _FakeAsyncClient(
        {
            "projects": {
                "p-exact": {
                    "title": "Gemini Cloud Run Starter",
                    "description": "Verbatim phrase match",
                    "tags": ["gemini"],
                },
                "p-token": {
                    "title": "Building Gemini Agents on Cloud Run",
                    "description": "Token overlap match",
                    "tags": ["agents"],
                },
                "p-container": {
                    "title": "Container Detail Maintenance",
                    "description": "Should not match short token AI",
                    "tags": ["docker"],
                },
            },
            "blogs": {},
            "videos": {},
        }
    )

    with patch("rickbot_agent.portfolio_tools._get_portfolio_client", return_value=fake_db):
        multi = await portfolio_tools.search_dazbo_portfolio("gemini cloud run")
        short_score = portfolio_tools._score_tokens(["ai", "go"], ["container detail google good"])

    assert "Gemini Cloud Run Starter" in multi
    assert "Building Gemini Agents on Cloud Run" in multi
    assert short_score == 0


def test_create_agent_wires_direct_portfolio_tools_without_rag_subagent() -> None:
    with patch("os.path.exists", return_value=True), patch("builtins.open", MagicMock()):
        persona = Personality(
            name="Dazbo",
            menu_name="Dazbo",
            title="Dazbot",
            overview="Architect",
            welcome="Hi",
            prompt_question="Ask?",
            temperature=1.0,
            model="gemini-4-neon",
            portfolio_firestore_enabled=True,
        )
        persona.system_instruction = "Be Dazbo."

    created = agent_module.create_agent(persona)
    tool_names = [getattr(t, "__name__", getattr(getattr(t, "agent", None), "name", "")) for t in created.tools]

    assert "search_dazbo_portfolio" in tool_names
    assert "get_dazbo_portfolio_item" in tool_names
    assert "SearchAgent" in tool_names
    assert "RagAgent" not in tool_names
    assert "search_dazbo_portfolio" in str(created.instruction)
