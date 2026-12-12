"""Rickbot-ADK FastAPI Application

This module defines the main FastAPI application for the Rickbot-ADK project.
It serves as the API layer, providing a `/chat` endpoint for interacting with
the Rickbot agent personalities.

Key functionalities include:
- Initializing ADK services (InMemorySessionService, InMemoryArtifactService).
- Lazily loading agent personalities based on request.
- Handling multimodal input (text prompts and optional file uploads).
- Orchestrating agent interactions using the ADK Runner.
- Managing conversational sessions and artifacts.
- Returning multimodal responses (text and optional attachments).

Notes:
- As described in https://fastapi.tiangolo.com/tutorial/request-forms/ the HTTP protocol defines that:
  - Request data to an API would normally be sent as plain old JSON ("Body") data, encoded as application/json.
  - BUT, data that optionally includes files must be sent as Form data, not Body data.
  - Form data will be encoded with the media type application/x-www-form-urlencoded, if not included files;
    or multipart/form-data, if files are included.
"""

import asyncio
import json
import os
import re
import time
import uuid
from collections.abc import AsyncGenerator
from datetime import datetime
from os import getenv
from typing import Annotated, Any

from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, Response, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel
from slowapi.errors import RateLimitExceeded
from slowapi.middleware import SlowAPIMiddleware

from rickbot_agent.agent import get_agent
from rickbot_agent.auth import verify_token
from rickbot_agent.auth_middleware import AuthMiddleware
from rickbot_agent.auth_models import AuthUser, PersonaAccessDeniedException
from rickbot_agent.personality import get_personalities
from rickbot_agent.services import get_artifact_service, get_session_service, get_required_role, get_user_role

# ADK imports MUST happen after agent patch
from google.adk.agents.run_config import RunConfig, StreamingMode
from google.adk.runners import Runner
from google.genai.types import Content, Part

from rickbot_utils.config import logger
from rickbot_utils.rate_limit import limiter

APP_NAME = getenv("APP_NAME", "rickbot_api")

# Constants for upload hardening & streaming timeouts
CHAT_STREAM_TIMEOUT_SECONDS = 90.0
MAX_UPLOAD_FILES = 10
MAX_UPLOAD_FILE_BYTES = 10 * 1024 * 1024  # 10 MiB per file
MAX_TOTAL_UPLOAD_BYTES = 20 * 1024 * 1024  # 20 MiB total per request
UPLOAD_READ_CHUNK_BYTES = 64 * 1024
ALLOWED_UPLOAD_MIME_TYPES = frozenset(
    {
        "image/png",
        "image/jpeg",
        "image/webp",
        "image/gif",
        "application/pdf",
        "text/plain",
        "text/markdown",
        "text/csv",
        "application/json",
        "audio/mpeg",
        "audio/wav",
        "audio/ogg",
        "audio/mp4",
        "video/mp4",
        "video/webm",
    }
)


def rate_limit_exceeded_handler(request: Request, exc: RateLimitExceeded) -> JSONResponse:
    """Custom handler for rate limit exceeded errors."""
    response = JSONResponse(
        status_code=429,
        content={"detail": f"Rate limit exceeded: {exc.detail}"}
    )
    # Add Retry-After header (defaulting to 60s)
    response.headers["Retry-After"] = "60"
    return response


def persona_access_denied_handler(request: Request, exc: PersonaAccessDeniedException) -> JSONResponse:
    """Custom handler for persona access denial."""
    return JSONResponse(
        status_code=403,
        content={
            "error_code": "UPGRADE_REQUIRED",
            "detail": exc.detail,
            "required_role": exc.required_role,
            "personality": exc.personality,
        },
    )


# Override the default slowapi exception handler so that the middleware uses our custom response
limiter._exception_handler = rate_limit_exceeded_handler


class ChatResponse(BaseModel):
    """Response model for the chat endpoint."""

    response: str
    session_id: str
    attachments: list[Part] | None = None  # Support for multimodal response


class Persona(BaseModel):
    """Model for a chatbot personality."""

    name: str
    description: str
    avatar: str
    title: str
    overview: str
    welcome: str
    prompt_question: str


logger.debug("Initialising FastAPI app...")
app = FastAPI()

# Add Rate Limiting
app.state.limiter = limiter
app.add_exception_handler(RateLimitExceeded, rate_limit_exceeded_handler)  # type: ignore[arg-type]
app.add_exception_handler(PersonaAccessDeniedException, persona_access_denied_handler)
app.add_middleware(SlowAPIMiddleware)
# Note on Middleware Order:
# FastAPI/Starlette middlewares are executed LIFO (Last Added = First Executed).
# AuthMiddleware must execute FIRST to set scope["user"].
# Order of adding (LIFO):
# 1. AuthMiddleware
# Execution Order:
# Request -> AuthMiddleware -> SlowAPIMiddleware -> ...
app.add_middleware(AuthMiddleware)

# Add CORS middleware
app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in getenv("CORS_ALLOWED_ORIGINS", "http://localhost:3000").split(",") if o.strip()],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


_SAFE_FILENAME_RE = re.compile(r"^[A-Za-z0-9._ -]+$")


def _sanitise_filename(raw_filename: str) -> str:
    """Normalise path separators, strip directory components, and reject header-injection characters."""
    normalised = raw_filename.replace("\\", "/")
    safe_name = os.path.basename(normalised).strip()
    if (
        not safe_name
        or safe_name in {".", ".."}
        or any(ord(c) < 32 or ord(c) == 127 for c in safe_name)
        or not _SAFE_FILENAME_RE.match(safe_name)
    ):
        raise HTTPException(status_code=400, detail="Invalid filename.")
    return safe_name


async def check_persona_access(
    personality: Annotated[str, Form()] = "Rick",
    user: AuthUser = Depends(verify_token),
) -> None:
    """Dependency to check if the user has access to the requested persona."""
    personalities = get_personalities()
    if personality not in personalities:
        raise HTTPException(status_code=400, detail=f"Unknown personality: {personality}")

    try:
        required_role = await asyncio.to_thread(get_required_role, personality)
        user_role = await asyncio.to_thread(get_user_role, user.id, user.provider) if user else "standard"
    except Exception as e:
        logger.error(f"RBAC lookup failed for persona '{personality}': {e}")
        raise HTTPException(status_code=503, detail="Authorization service temporarily unavailable") from e

    if user:
        logger.info(
            f"RBAC Check: user_id='{user.id}', provider='{user.provider}', "
            f"role='{user_role}', persona='{personality}', required='{required_role}'"
        )

    if required_role == "supporter" and user_role != "supporter":
        logger.warning(
            f"RBAC DENIED: user_id='{user.id}', provider='{user.provider}', "
            f"role='{user_role}' lacks required role '{required_role}' for '{personality}'"
        )
        raise PersonaAccessDeniedException(personality, required_role)


@app.get("/personas")
async def get_personas(request: Request, user: AuthUser = Depends(verify_token)) -> list[Persona]:
    """Returns a list of available chatbot personalities."""
    # Sync user metadata on persona list load (offloaded so Firestore does not block event loop)
    from rickbot_agent.services import sync_user_metadata

    await asyncio.to_thread(sync_user_metadata, user.id, user.provider, user.email, user.name)

    personalities = get_personalities()
    return [
        Persona(
            name=p.name,
            description=p.menu_name,
            avatar=f"/avatars/{p.name.lower()}.png",
            title=p.title,
            overview=p.overview,
            welcome=p.welcome,
            prompt_question=p.prompt_question,
        )
        for p in personalities.values()
    ]


# Initialize services and runner on startup
logger.debug("Initialising services...")
session_service = get_session_service()
artifact_service = get_artifact_service()


async def _process_files(
    files: list[UploadFile],
    user_id: str,
    session_id: str,
    artifact_service,
) -> list[Part]:
    """Helper function to validate, bound, and process uploaded files."""
    parts: list[Part] = []
    if not files:
        return parts

    if len(files) > MAX_UPLOAD_FILES:
        raise HTTPException(status_code=400, detail=f"Too many files (maximum {MAX_UPLOAD_FILES}).")

    total_bytes = 0
    for f in files:
        if not f.filename:
            continue

        safe_filename = _sanitise_filename(f.filename)

        mime_type = (f.content_type or "application/octet-stream").split(";")[0].strip().lower()
        if mime_type not in ALLOWED_UPLOAD_MIME_TYPES:
            raise HTTPException(status_code=400, detail=f"Unsupported file type: {mime_type}")

        logger.debug(f"Processing uploaded file: {safe_filename} ({mime_type})")
        chunks: list[bytes] = []
        file_bytes = 0
        while True:
            chunk = await f.read(UPLOAD_READ_CHUNK_BYTES)
            if not chunk:
                break
            file_bytes += len(chunk)
            total_bytes += len(chunk)
            if file_bytes > MAX_UPLOAD_FILE_BYTES or total_bytes > MAX_TOTAL_UPLOAD_BYTES:
                raise HTTPException(
                    status_code=413,
                    detail="Uploaded file exceeds maximum allowed size.",
                )
            chunks.append(chunk)

        file_content = b"".join(chunks)

        # Save as Artifact (User-scoped)
        artifact_filename = f"user:{safe_filename}"
        artifact_part = Part.from_bytes(data=file_content, mime_type=mime_type)
        await artifact_service.save_artifact(
            app_name=APP_NAME,
            user_id=user_id,
            session_id=session_id,
            filename=artifact_filename,
            artifact=artifact_part,
        )

        # Create a Part object for the agent to process
        parts.append(artifact_part)

    return parts


_ADK_TRANSIENT_ERROR_MESSAGE = "The AI model encountered a temporary error. Please try again."
_ADK_POLICY_ERROR_MESSAGE = "This request could not be completed due to content policies. Please rephrase your prompt."
_POLICY_ERROR_CODES = frozenset(
    {
        "SAFETY",
        "PROHIBITED_CONTENT",
        "BLOCKLIST",
        "RECITATION",
        "SPII",
        "IMAGE_SAFETY",
        "IMAGE_PROHIBITED_CONTENT",
        "IMAGE_RECITATION",
    }
)


def _get_adk_event_error(event: Any) -> tuple[str | int | None, str | None] | None:
    """Return (error_code, error_message) if an ADK event represents an error, else None."""
    error_code = getattr(event, "error_code", None)
    error_message = getattr(event, "error_message", None)

    has_code = (isinstance(error_code, str) and bool(error_code.strip())) or (
        isinstance(error_code, int) and not isinstance(error_code, bool) and error_code != 0
    )
    has_message = isinstance(error_message, str) and bool(error_message.strip())
    if has_code or has_message:
        return error_code, error_message
    return None


def _classify_adk_error(error_code: str | int | None) -> tuple[int, str, bool]:
    """Return (http_status, user_message, is_max_tokens) for an ADK error_code."""
    code_upper = error_code.strip().upper() if isinstance(error_code, str) else ""
    if code_upper == "MAX_TOKENS":
        return 503, _ADK_TRANSIENT_ERROR_MESSAGE, True
    if code_upper in _POLICY_ERROR_CODES:
        return 422, _ADK_POLICY_ERROR_MESSAGE, False
    return 503, _ADK_TRANSIENT_ERROR_MESSAGE, False


@app.post("/chat", dependencies=[Depends(check_persona_access)])
@limiter.limit("5 per minute")
async def chat(
    request: Request,
    prompt: Annotated[str, Form()],
    session_id: Annotated[str | None, Form()] = None,
    personality: Annotated[str, Form()] = "Rick",
    user: AuthUser = Depends(verify_token),
    files: list[UploadFile] = File(default=[]),
) -> ChatResponse:
    """Chat endpoint to interact with the Rickbot agent."""
    user_id = f"{user.provider}:{user.id}"  # Stable provider-scoped ID for ADK sessions & artifacts
    logger.debug(
        f"Received chat request - "
        f"Personality: {personality}, User: {user_id}, Session ID: {session_id if session_id else 'None'}"
    )

    current_session_id = session_id if session_id else str(uuid.uuid4())

    # Get the session, or create it if it doesn't exist
    session = await session_service.get_session(session_id=current_session_id, user_id=user_id, app_name=APP_NAME)
    if not session:
        logger.debug(f"Creating new session: {current_session_id}")
        session = await session_service.create_session(session_id=current_session_id, user_id=user_id, app_name=APP_NAME)
    else:
        logger.debug(f"Found existing session: {current_session_id}")

    # Get the correct agent personality (lazily loaded and cached)
    logger.debug(f"Loading agent for personality: '{personality}'")
    agent = get_agent(personality)

    # Construct the message parts
    parts = [Part.from_text(text=prompt)]

    # Add any files to the message
    file_parts = await _process_files(files, user_id, current_session_id, artifact_service)
    parts.extend(file_parts)

    # Associate the role with the message
    new_message = Content(role="user", parts=parts)

    # Create the runner
    runner = Runner(
        agent=agent,
        app_name=APP_NAME,
        session_service=session_service,
        artifact_service=artifact_service,
    )

    # Run the agent and extract response and attachments
    logger.debug(f"Running agent for session: {current_session_id}")
    final_msg = ""
    response_attachments: list[Part] = []
    try:
        async with asyncio.timeout(CHAT_STREAM_TIMEOUT_SECONDS):
            async for event in runner.run_async(
                user_id=user_id,
                session_id=current_session_id,
                new_message=new_message,
            ):
                if event_error := _get_adk_event_error(event):
                    error_code, error_message = event_error
                    http_status, user_msg, is_max_tokens = _classify_adk_error(error_code)
                    if is_max_tokens and event.content and event.content.parts:
                        for part in event.content.parts:
                            if getattr(part, "thought", False) is True:
                                continue
                            if part.text:
                                final_msg += part.text
                            elif part.inline_data:
                                response_attachments.append(part)
                    if is_max_tokens and final_msg.strip():
                        logger.warning("ADK unary response truncated at MAX_TOKENS for session %s", current_session_id)
                        break
                    logger.error(
                        "ADK event error for session %s: code=%s message=%s",
                        current_session_id,
                        error_code,
                        error_message,
                    )
                    raise HTTPException(status_code=http_status, detail=user_msg)

                # Log tool calls and transfers
                if function_calls := event.get_function_calls():
                    for fc in function_calls:
                        logger.debug(f"Session {current_session_id} calling tool: {fc.name}")
                if event.actions and event.actions.transfer_to_agent:
                    logger.debug(f"Session {current_session_id} transferring to agent: {event.actions.transfer_to_agent}")

                if event.is_final_response() and event.content and event.content.parts:
                    for part in event.content.parts:
                        if getattr(part, "thought", False) is True:
                            continue
                        if part.text:
                            final_msg += part.text
                        elif part.inline_data:  # Check for other types of parts (e.g., images)
                            response_attachments.append(part)
    except TimeoutError as e:
        logger.error(f"Chat timed out after {CHAT_STREAM_TIMEOUT_SECONDS}s for session: {current_session_id}")
        raise HTTPException(status_code=504, detail="Agent response timed out. Please try again.") from e

    logger.debug(f"Agent for session {current_session_id} finished.")
    logger.debug(f"Final message snippet: {final_msg[:100]}...")

    return ChatResponse(
        response=final_msg,
        session_id=current_session_id,
        attachments=response_attachments if response_attachments else None,
    )


@app.post("/chat_stream", dependencies=[Depends(check_persona_access)])
@limiter.limit("5 per minute")
async def chat_stream(
    request: Request,
    prompt: Annotated[str, Form()],
    session_id: Annotated[str | None, Form()] = None,
    personality: Annotated[str, Form()] = "Rick",
    user: AuthUser = Depends(verify_token),
    files: list[UploadFile] = File(default=[]),
) -> StreamingResponse:
    """Streaming chat endpoint to interact with the Rickbot agent."""
    logger.debug(f"DEBUG: chat_stream ENTERED. user={user.id}, personality={personality}")
    user_id = f"{user.provider}:{user.id}"  # Stable provider-scoped ID for ADK sessions & artifacts
    logger.debug(
        f"Received chat stream request - "
        f"Personality: {personality}, User: {user_id}, Session ID: {session_id if session_id else 'None'}"
    )

    current_session_id = session_id if session_id else str(uuid.uuid4())

    # Get the session, or create it if it doesn't exist
    session = await session_service.get_session(session_id=current_session_id, user_id=user_id, app_name=APP_NAME)
    if not session:
        logger.debug(f"Creating new session: {current_session_id}")
        session = await session_service.create_session(session_id=current_session_id, user_id=user_id, app_name=APP_NAME)
    else:
        logger.debug(f"Found existing session: {current_session_id}")

    # Get the correct agent personality (lazily loaded and cached)
    logger.debug(f"Loading agent for personality: '{personality}'")
    agent = get_agent(personality)

    # Construct the message parts
    parts = [Part.from_text(text=prompt)]

    # Add any files to the message
    file_parts = await _process_files(files, user_id, current_session_id, artifact_service)
    parts.extend(file_parts)

    # Associate the role with the message
    new_message = Content(role="user", parts=parts)

    # Create the runner
    runner = Runner(
        agent=agent,
        app_name=APP_NAME,
        session_service=session_service,
        artifact_service=artifact_service,
    )

    async def event_generator() -> AsyncGenerator[str]:
        stream_start = time.monotonic()
        first_token_s: float | None = None
        tool_names: list[str] = []

        # Yield the session ID first
        yield f"data: {json.dumps({'session_id': current_session_id})}\n\n"

        try:
            # Create a queue for the events and the heartbeat
            queue: asyncio.Queue[Any] = asyncio.Queue()

            async def push_events():
                try:
                    run_config = RunConfig(streaming_mode=StreamingMode.SSE)
                    async with asyncio.timeout(CHAT_STREAM_TIMEOUT_SECONDS):
                        async for event in runner.run_async(
                            user_id=user_id,
                            session_id=current_session_id,
                            new_message=new_message,
                            run_config=run_config,
                        ):
                            await queue.put(event)
                    await queue.put(None)  # Signal completion
                except TimeoutError as e:
                    logger.error(f"Timed out after {CHAT_STREAM_TIMEOUT_SECONDS}s in runner.run_async")
                    await queue.put(e)
                except Exception as e:
                    logger.error(f"Error in runner.run_async: {e}", exc_info=True)
                    await queue.put(e)

            async def heartbeat():
                while True:
                    await asyncio.sleep(15)
                    await queue.put("heartbeat")

            # Start background tasks
            event_task = asyncio.create_task(push_events())
            heartbeat_task = asyncio.create_task(heartbeat())

            yielded_partial = False
            try:
                while True:
                    item = await queue.get()
                    if item is None:  # Done
                        break
                    if isinstance(item, Exception):
                        raise item
                    if item == "heartbeat":
                        # Send a comment as a heartbeat to keep the connection alive
                        logger.debug(f"[{datetime.now().isoformat()}] Sending SSE heartbeat")
                        yield ": heartbeat\n\n"
                        continue

                    event = item
                    logger.debug(f"Received ADK event: {type(event).__name__}")

                    if event_error := _get_adk_event_error(event):
                        error_code, error_message = event_error
                        _, user_msg, is_max_tokens = _classify_adk_error(error_code)
                        if is_max_tokens:
                            if not yielded_partial and event.content and event.content.parts:
                                for part in event.content.parts:
                                    if getattr(part, "thought", False) is not True and part.text:
                                        if first_token_s is None:
                                            first_token_s = time.monotonic() - stream_start
                                        yielded_partial = True
                                        yield f"data: {json.dumps({'chunk': part.text})}\n\n"
                            if yielded_partial:
                                logger.warning(
                                    "ADK stream truncated at MAX_TOKENS after partial output for session %s",
                                    current_session_id,
                                )
                                break
                        logger.error(
                            "ADK event error for session %s: code=%s message=%s",
                            current_session_id,
                            error_code,
                            error_message,
                        )
                        yield f"data: {json.dumps({'error': user_msg})}\n\n"
                        return

                    if hasattr(event, "finish_reason") and event.finish_reason:
                        logger.debug(f"Event finish reason: {event.finish_reason}")

                    # Stream model response chunks first (filtering thought blocks and deduplicating
                    # the final aggregated non-partial ADK event when partials were already streamed)
                    is_partial = getattr(event, "partial", None) is True
                    if event.content and event.content.parts:
                        for part in event.content.parts:
                            if getattr(part, "thought", False) is True:
                                continue
                            if part.text:
                                if is_partial or not yielded_partial:
                                    if first_token_s is None:
                                        first_token_s = time.monotonic() - stream_start
                                    if is_partial:
                                        yielded_partial = True
                                    yield f"data: {json.dumps({'chunk': part.text})}\n\n"
                            elif not (part.function_call or part.function_response):
                                logger.debug("Received part with no text data.")
                    else:
                        logger.debug("Event contained no content parts.")

                    # Check for tool calls (reset partial state for the next model turn)
                    if function_calls := event.get_function_calls():
                        yielded_partial = False
                        elapsed_s = time.monotonic() - stream_start
                        for fc in function_calls:
                            logger.debug(f"Tool Call: {fc.name} Args: {fc.args}")
                            if not is_partial:
                                tool_name = str(fc.name or "unknown")
                                tool_names.append(tool_name)
                                logger.info(
                                    "Chat stream tool call: session=%s persona=%s tool=%s elapsed=%.2fs",
                                    current_session_id,
                                    personality,
                                    tool_name,
                                    elapsed_s,
                                )
                            yield f"data: {json.dumps({'tool_call': {'name': fc.name, 'args': fc.args}})}\n\n"

                    # Check for tool responses
                    if function_responses := event.get_function_responses():
                        yielded_partial = False
                        elapsed_s = time.monotonic() - stream_start
                        for fr in function_responses:
                            logger.debug(f"Tool Response: {fr.name}")
                            logger.info(
                                "Chat stream tool response: session=%s persona=%s tool=%s elapsed=%.2fs",
                                current_session_id,
                                personality,
                                str(fr.name or "unknown"),
                                elapsed_s,
                            )
                            yield f"data: {json.dumps({'tool_response': {'name': fr.name}})}\n\n"

                    # Check for agent transfers
                    if event.actions and event.actions.transfer_to_agent:
                        yielded_partial = False
                        logger.debug(f"Agent Transfer: {event.actions.transfer_to_agent}")
                        yield f"data: {json.dumps({'agent_transfer': event.actions.transfer_to_agent})}\n\n"

            finally:
                heartbeat_task.cancel()
                try:
                    await heartbeat_task
                except asyncio.CancelledError:
                    pass
                if not event_task.done():
                    event_task.cancel()
                    try:
                        await event_task
                    except asyncio.CancelledError:
                        pass

        except asyncio.CancelledError:
            logger.info(f"Client disconnected or request cancelled for session: {current_session_id}")
            raise
        except TimeoutError:
            ttft_str = f"{first_token_s:.2f}s" if first_token_s is not None else "n/a"
            logger.error(
                "Chat stream timed out after %.1fs: session=%s persona=%s ttft=%s tools=%s",
                CHAT_STREAM_TIMEOUT_SECONDS,
                current_session_id,
                personality,
                ttft_str,
                ",".join(tool_names) if tool_names else "none",
            )
            yield f"data: {json.dumps({'error': 'Response timed out. Please try again.'})}\n\n"
            return
        except Exception as e:
            logger.error(f"Error in event generator: {e}", exc_info=True)
            yield f"data: {json.dumps({'error': 'An internal error occurred'})}\n\n"
            return

        total_s = time.monotonic() - stream_start
        ttft_str = f"{first_token_s:.2f}s" if first_token_s is not None else "n/a"
        logger.info(
            "Chat stream completed: session=%s persona=%s ttft=%s total=%.2fs tools=%s",
            current_session_id,
            personality,
            ttft_str,
            total_s,
            ",".join(tool_names) if tool_names else "none",
        )
        yield f"data: {json.dumps({'done': True})}\n\n"

    return StreamingResponse(
        event_generator(),
        media_type="text/event-stream",
        headers={
            # Prevent caching and compression buffering by browsers and proxies
            "Cache-Control": "no-cache, no-transform",
            "Connection": "keep-alive",
            # Explicitly tell Nginx/Cloud Proxies NOT to buffer the stream.
            # Critical fix for "The Silence" problem.
            "X-Accel-Buffering": "no",
        },
    )

@app.get("/")
def read_root(request: Request):
    """Root endpoint for the API."""
    return {"Hello": "World"}


@app.get("/artifacts/{filename}")
async def get_artifact(filename: str, request: Request, user: AuthUser = Depends(verify_token)) -> Response:
    """Retrieves a saved artifact for the user."""
    user_id = f"{user.provider}:{user.id}"
    safe_filename = _sanitise_filename(filename)

    artifact_filename = f"user:{safe_filename}"

    logger.debug(f"Retrieving artifact: {artifact_filename} for user: {user_id}")

    artifact = await artifact_service.load_artifact(
        app_name=APP_NAME,
        user_id=user_id,
        session_id="none",  # Ignored for user: scope
        filename=artifact_filename,
    )

    if not artifact or not artifact.inline_data:
        logger.warning(f"Artifact not found: {artifact_filename}")
        raise HTTPException(status_code=404, detail="Artifact not found")

    return Response(
        content=artifact.inline_data.data,
        media_type=artifact.inline_data.mime_type,
        headers={
            "Content-Disposition": f'attachment; filename="{safe_filename}"',
            "X-Content-Type-Options": "nosniff",
        },
    )
