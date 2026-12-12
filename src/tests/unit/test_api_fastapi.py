from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel


# Create a dummy Part class for Pydantic
class MockPart(BaseModel):
    text: str | None = None
    inline_data: dict | None = None

    @classmethod
    def from_text(cls, text):
        return cls(text=text)


@pytest.fixture
def client():
    # Helper to mock Runner
    mock_runner = MagicMock()

    # Patch the GLOBAL session_service in src.main which is already initialized
    # We must patch the OBJECT, not the module factory function, because the module is already loaded.
    # However, since we just need it to work during the test, patching the symbol in src.main is enough?
    # No, src.main.session_service is assigned at import time.
    # To mock it, we should patch "src.main.session_service" directly.

    # Mock session service
    mock_session_service = AsyncMock()
    mock_session = MagicMock()
    mock_session_service.get_session.return_value = mock_session
    mock_session_service.create_session.return_value = mock_session

    # Use patch context managers for specific targets in src.main where they are imported
    with (
        patch("src.main.get_agent", return_value=MagicMock()),
        patch("src.main.Runner", return_value=mock_runner),
        patch("src.main.session_service", new=mock_session_service),
        patch("src.main.artifact_service"),
        patch("src.main.get_required_role", return_value="standard"),
        patch("src.main.get_user_role", return_value="standard"),
    ):
        # Mock Auth User
        from rickbot_agent.auth_models import AuthUser

        mock_user = AuthUser(id="test_id", email="test@example.com", name="Test User", provider="mock")
        # We can't override dependency_overrides easily inside valid importing context if app is top-level
        # But we can patch the verify_token function to return our user
        # Note: Depends(verify_token) calls verify_token(creds)
        # However, FastAPI dependencies are simpler to override via app.dependency_overrides if verify_token is the dependency

        # But wait, verify_token takes creds.
        # For unit testing the endpoint logic (bypassing auth), dependency_overrides is best.
        # But here we are patched.

        # Use the REAL verify_token function as the key for dependency overrides
        # We need to import it from where it's defined or where src.main imported it from UNPATCHED
        from rickbot_agent.auth import verify_token
        from src.main import app

        # Override the dependency
        app.dependency_overrides[verify_token] = lambda: mock_user

        # Disable rate limiting for these tests to prevent interference
        app.state.limiter.enabled = False

        try:
            with TestClient(app) as c:
                yield c, mock_runner
        finally:
            app.dependency_overrides.pop(verify_token, None)
            app.state.limiter.enabled = True


def test_read_root(client):
    c, _ = client
    response = c.get("/")
    assert response.status_code == 200
    assert response.json() == {"Hello": "World"}


def test_chat_endpoint(client):
    c, mock_runner = client

    # Mock runner.run_async to yield events
    async def mock_run_async(*args, **kwargs):
        event = MagicMock()
        event.is_final_response.return_value = True
        event.content.parts = [MockPart(text="Hello from Rick")]
        yield event

    mock_runner.run_async = mock_run_async

    response = c.post("/chat", data={"prompt": "Hello", "personality": "Rick", "user_id": "test_user"})
    assert response.status_code == 200
    data = response.json()
    assert data["response"] == "Hello from Rick"
    assert "session_id" in data


def test_chat_stream_endpoint(client):
    c, mock_runner = client

    # Mock runner.run_async to yield events
    async def mock_run_async(*args, **kwargs):
        # We need to mimic the event structure src/main.py expects
        # event.content.parts -> part.text

        # Chunk 1
        event1 = MagicMock()
        event1.actions = None  # Prevent MagicMock serialization error in json.dumps
        event1.get_function_calls.return_value = []
        # The code checks: if event.content and event.content.parts:
        event1.content.parts = [MockPart(text="Chunk 1")]
        yield event1

        # Chunk 2
        event2 = MagicMock()
        event2.actions = None  # Prevent MagicMock serialization error in json.dumps
        event2.get_function_calls.return_value = []
        event2.content.parts = [MockPart(text="Chunk 2")]
        yield event2

    mock_runner.run_async = mock_run_async

    response = c.post("/chat_stream", data={"prompt": "Hello", "personality": "Rick", "user_id": "test_user"})
    assert response.status_code == 200

    # Check streaming content by parsing SSE
    import json

    content = response.content.decode("utf-8")
    lines = content.strip().split("\n\n")

    # We expect:
    # 1. session_id
    # 2. Chunk 1
    # 3. Chunk 2
    # 4. done

    events = []
    for line in lines:
        if line.startswith("data: "):
            payload = line[6:]
            try:
                events.append(json.loads(payload))
            except json.JSONDecodeError:
                pytest.fail(f"Failed to decode JSON from SSE line: {line!r}")

    assert len(events) >= 3
    assert "session_id" in events[0]

    # Look for chunks
    chunks = [e["chunk"] for e in events if "chunk" in e]
    assert "Chunk 1" in chunks
    assert "Chunk 2" in chunks

    # Verify done event
    assert events[-1] == {"done": True}


def test_chat_stream_tool_events(client):
    c, mock_runner = client

    # Mock runner.run_async to yield tool events
    async def mock_run_async(*args, **kwargs):
        # Tool Call Event
        event1 = MagicMock()
        event1.actions = None
        fc = MagicMock()
        fc.name = "SearchAgent"
        fc.args = {"query": "rick and morty"}
        event1.get_function_calls.return_value = [fc]
        event1.get_function_responses.return_value = []
        event1.content = None
        yield event1

        # Tool Response Event
        event2 = MagicMock()
        event2.actions = None
        fr = MagicMock()
        fr.name = "SearchAgent"
        event2.get_function_calls.return_value = []
        event2.get_function_responses.return_value = [fr]
        event2.content = None
        yield event2

        # Content Event
        event3 = MagicMock()
        event3.actions = None
        event3.get_function_calls.return_value = []
        event3.get_function_responses.return_value = []
        event3.content.parts = [MockPart(text="I found something.")]
        yield event3

    mock_runner.run_async = mock_run_async

    response = c.post("/chat_stream", data={"prompt": "Search for something", "personality": "Rick"})
    assert response.status_code == 200

    import json
    content = response.content.decode("utf-8")
    lines = content.strip().split("\n\n")

    events = []
    for line in lines:
        if line.startswith("data: "):
            payload = line[6:]
            events.append(json.loads(payload))

    # Verify tool call
    tool_calls = [e["tool_call"] for e in events if "tool_call" in e]
    assert len(tool_calls) == 1
    assert tool_calls[0]["name"] == "SearchAgent"

    # Verify tool response
    tool_responses = [e["tool_response"] for e in events if "tool_response" in e]
    assert len(tool_responses) == 1
    assert tool_responses[0]["name"] == "SearchAgent"

    # Verify chunk
    chunks = [e["chunk"] for e in events if "chunk" in e]
    assert "I found something." in chunks


def test_chat_stream_enables_sse_and_deduplicates_partial_chunks(client):
    import json

    from google.adk.agents.run_config import StreamingMode

    c, mock_runner = client
    captured_kwargs = {}

    async def mock_run_async(*args, **kwargs):
        captured_kwargs.update(kwargs)

        def _ev(parts, *, partial: bool):
            ev = MagicMock()
            ev.actions = None
            ev.partial = partial
            ev.get_function_calls.return_value = []
            ev.get_function_responses.return_value = []
            ev.content.parts = parts
            return ev

        thought_part = MagicMock(text="internal reasoning", thought=True)
        yield _ev([thought_part], partial=True)
        yield _ev([MockPart(text="Hello ")], partial=True)
        yield _ev([MockPart(text="world!")], partial=True)
        # ADK emits a final aggregated non-partial event after streaming partials
        yield _ev([MockPart(text="Hello world!")], partial=False)

    mock_runner.run_async = mock_run_async

    response = c.post("/chat_stream", data={"prompt": "Yo", "personality": "Dazbo"})
    assert response.status_code == 200
    assert captured_kwargs["run_config"].streaming_mode == StreamingMode.SSE

    events = [
        json.loads(line[6:])
        for line in response.content.decode("utf-8").strip().split("\n\n")
        if line.startswith("data: ")
    ]
    chunks = [e["chunk"] for e in events if "chunk" in e]
    assert chunks == ["Hello ", "world!"]
    assert events[-1] == {"done": True}


def test_chat_stream_deduplicates_preamble_across_tool_calls(client):
    import json

    c, mock_runner = client

    async def mock_run_async(*args, **kwargs):
        def _ev(parts, *, partial: bool, fc=None, fr=None):
            ev = MagicMock()
            ev.actions = None
            ev.partial = partial
            ev.get_function_calls.return_value = [fc] if fc else []
            ev.get_function_responses.return_value = [fr] if fr else []
            ev.content = MagicMock(parts=parts) if parts is not None else None
            return ev

        # Turn 1: streamed preamble text, then aggregated partial=False with BOTH text and function_call
        yield _ev([MockPart(text="Checking ")], partial=True)
        yield _ev([MockPart(text="portfolio...")], partial=True)
        fc = MagicMock()
        fc.name = "search_dazbo_portfolio"
        fc.args = {"query": "gemini"}
        yield _ev([MockPart(text="Checking portfolio...")], partial=False, fc=fc)

        # Tool response
        fr = MagicMock()
        fr.name = "search_dazbo_portfolio"
        yield _ev(None, partial=False, fr=fr)

        # Turn 2: streamed answer + aggregated final event
        yield _ev([MockPart(text="Found ")], partial=True)
        yield _ev([MockPart(text="3 blogs.")], partial=True)
        yield _ev([MockPart(text="Found 3 blogs.")], partial=False)

    mock_runner.run_async = mock_run_async

    response = c.post("/chat_stream", data={"prompt": "Gemini blogs?", "personality": "Dazbo"})
    assert response.status_code == 200

    events = [
        json.loads(line[6:])
        for line in response.content.decode("utf-8").strip().split("\n\n")
        if line.startswith("data: ")
    ]
    chunks = [e["chunk"] for e in events if "chunk" in e]
    assert chunks == ["Checking ", "portfolio...", "Found ", "3 blogs."]
    assert events[-1] == {"done": True}


def test_chat_stream_surfaces_adk_error_event_and_stops_stream(client):
    import json

    c, mock_runner = client

    async def mock_run_async(*args, **kwargs):
        ev = MagicMock()
        ev.actions = None
        ev.partial = False
        ev.error_code = 503
        ev.error_message = "Service temporarily unavailable"
        ev.get_function_calls.return_value = []
        ev.get_function_responses.return_value = []
        ev.content = None
        yield ev

        trailing = MagicMock()
        trailing.actions = None
        trailing.partial = True
        trailing.error_code = None
        trailing.error_message = None
        trailing.get_function_calls.return_value = []
        trailing.get_function_responses.return_value = []
        trailing.content.parts = [MockPart(text="should not appear")]
        yield trailing

    mock_runner.run_async = mock_run_async

    response = c.post("/chat_stream", data={"prompt": "Yo", "personality": "Dazbo"})
    assert response.status_code == 200

    events = [
        json.loads(line[6:])
        for line in response.content.decode("utf-8").strip().split("\n\n")
        if line.startswith("data: ")
    ]
    errors = [e["error"] for e in events if "error" in e]
    assert len(errors) == 1
    assert "temporary error" in errors[0]
    assert not any("chunk" in e for e in events)
    assert not any(e.get("done") for e in events)


def test_chat_stream_finishes_cleanly_on_max_tokens_after_partials(client):
    import json

    c, mock_runner = client

    async def mock_run_async(*args, **kwargs):
        ev1 = MagicMock()
        ev1.actions = None
        ev1.partial = True
        ev1.error_code = None
        ev1.error_message = None
        ev1.get_function_calls.return_value = []
        ev1.get_function_responses.return_value = []
        ev1.content.parts = [MockPart(text="Partial answer")]
        yield ev1

        ev2 = MagicMock()
        ev2.actions = None
        ev2.partial = False
        ev2.error_code = "MAX_TOKENS"
        ev2.error_message = "Truncated"
        ev2.get_function_calls.return_value = []
        ev2.get_function_responses.return_value = []
        ev2.content = None
        yield ev2

    mock_runner.run_async = mock_run_async

    response = c.post("/chat_stream", data={"prompt": "Write a novel", "personality": "Dazbo"})
    assert response.status_code == 200

    events = [
        json.loads(line[6:])
        for line in response.content.decode("utf-8").strip().split("\n\n")
        if line.startswith("data: ")
    ]
    assert [e["chunk"] for e in events if "chunk" in e] == ["Partial answer"]
    assert not any("error" in e for e in events)
    assert events[-1] == {"done": True}


def test_chat_unary_classifies_policy_and_transient_errors(client):
    c, mock_runner = client

    async def mock_safety(*args, **kwargs):
        ev = MagicMock()
        ev.error_code = "SAFETY"
        ev.error_message = None
        ev.content = None
        yield ev

    mock_runner.run_async = mock_safety
    resp_policy = c.post("/chat", data={"prompt": "Hello", "personality": "Rick"})
    assert resp_policy.status_code == 422
    assert "content policies" in resp_policy.json()["detail"]

    async def mock_transient(*args, **kwargs):
        ev = MagicMock()
        ev.error_code = 503
        ev.error_message = "Unavailable"
        ev.content = None
        yield ev

    mock_runner.run_async = mock_transient
    resp_transient = c.post("/chat", data={"prompt": "Hello", "personality": "Rick"})
    assert resp_transient.status_code == 503
    assert "temporary error" in resp_transient.json()["detail"]

    async def mock_max_tokens(*args, **kwargs):
        ev = MagicMock()
        ev.error_code = "MAX_TOKENS"
        ev.error_message = "Truncated"
        ev.content.parts = [MockPart(text="Truncated unary answer")]
        yield ev

    mock_runner.run_async = mock_max_tokens
    resp_truncated = c.post("/chat", data={"prompt": "Hello", "personality": "Rick"})
    assert resp_truncated.status_code == 200
    assert resp_truncated.json()["response"] == "Truncated unary answer"


def test_get_adk_event_error_ignores_bool_and_whitespace():
    from src.main import _get_adk_event_error

    ev_bool = MagicMock(error_code=True, error_message="   ")
    assert _get_adk_event_error(ev_bool) is None

    ev_zero = MagicMock(error_code=0, error_message=None)
    assert _get_adk_event_error(ev_zero) is None

    ev_msg_only = MagicMock(error_code=None, error_message="Upstream failure")
    assert _get_adk_event_error(ev_msg_only) == (None, "Upstream failure")


def test_chat_stream_logs_info_tool_and_completion_timings(client):
    c, mock_runner = client

    async def mock_run_async(*args, **kwargs):
        # Partial tool call (should not duplicate INFO tool log)
        ev_partial_fc = MagicMock()
        ev_partial_fc.actions = None
        ev_partial_fc.partial = True
        ev_partial_fc.error_code = None
        ev_partial_fc.error_message = None
        fc_partial = MagicMock()
        fc_partial.name = "search_dazbo_portfolio"
        fc_partial.args = None
        ev_partial_fc.get_function_calls.return_value = [fc_partial]
        ev_partial_fc.get_function_responses.return_value = []
        ev_partial_fc.content = None
        yield ev_partial_fc

        # Final tool call
        ev_fc = MagicMock()
        ev_fc.actions = None
        ev_fc.partial = False
        ev_fc.error_code = None
        ev_fc.error_message = None
        fc = MagicMock()
        fc.name = "search_dazbo_portfolio"
        fc.args = {"query": "secret-user-query"}
        ev_fc.get_function_calls.return_value = [fc]
        ev_fc.get_function_responses.return_value = []
        ev_fc.content = None
        yield ev_fc

        # Tool response
        ev_fr = MagicMock()
        ev_fr.actions = None
        ev_fr.partial = False
        ev_fr.error_code = None
        ev_fr.error_message = None
        fr = MagicMock()
        fr.name = "search_dazbo_portfolio"
        ev_fr.get_function_calls.return_value = []
        ev_fr.get_function_responses.return_value = [fr]
        ev_fr.content = None
        yield ev_fr

        # Final text chunk
        ev_text = MagicMock()
        ev_text.actions = None
        ev_text.partial = True
        ev_text.error_code = None
        ev_text.error_message = None
        ev_text.get_function_calls.return_value = []
        ev_text.get_function_responses.return_value = []
        ev_text.content.parts = [MockPart(text="Done!")]
        yield ev_text

    mock_runner.run_async = mock_run_async

    with patch("src.main.logger") as mock_logger:
        response = c.post("/chat_stream", data={"prompt": "secret-user-query", "personality": "Dazbo"})

    assert response.status_code == 200
    info_messages = [
        call.args[0] % call.args[1:] if len(call.args) > 1 else str(call.args[0])
        for call in mock_logger.info.call_args_list
    ]
    tool_call_logs = [m for m in info_messages if "Chat stream tool call:" in m]
    tool_resp_logs = [m for m in info_messages if "Chat stream tool response:" in m]
    done_logs = [m for m in info_messages if "Chat stream completed:" in m]

    assert len(tool_call_logs) == 1
    assert "tool=search_dazbo_portfolio" in tool_call_logs[0]
    assert "secret-user-query" not in tool_call_logs[0]
    assert len(tool_resp_logs) == 1
    assert "tool=search_dazbo_portfolio" in tool_resp_logs[0]
    assert len(done_logs) == 1
    assert "persona=Dazbo" in done_logs[0]
    assert "ttft=" in done_logs[0]
    assert "total=" in done_logs[0]
    assert "tools=search_dazbo_portfolio" in done_logs[0]


def test_chat_stream_timeout_logs_persona_ttft_and_tools(client):
    c, mock_runner = client

    class _TimeoutStream:
        def __aiter__(self):
            return self

        async def __anext__(self):
            raise TimeoutError("upstream stalled")

    mock_runner.run_async = lambda *args, **kwargs: _TimeoutStream()

    with patch("src.main.logger") as mock_logger:
        response = c.post("/chat_stream", data={"prompt": "Hello", "personality": "Dazbo"})

    assert response.status_code == 200
    assert "Response timed out" in response.text
    error_messages = [
        call.args[0] % call.args[1:] if len(call.args) > 1 else str(call.args[0])
        for call in mock_logger.error.call_args_list
    ]
    timeout_logs = [m for m in error_messages if "Chat stream timed out after" in m]
    assert len(timeout_logs) == 1
    assert "persona=Dazbo" in timeout_logs[0]
    assert "ttft=n/a" in timeout_logs[0]
    assert "tools=none" in timeout_logs[0]
