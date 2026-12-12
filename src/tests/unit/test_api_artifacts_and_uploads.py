"""Unit tests for file upload hardening and artifact response security headers."""

from io import BytesIO
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from fastapi import HTTPException, UploadFile
from fastapi.testclient import TestClient
from google.genai.types import Blob, Part
from starlette.datastructures import Headers

from main import _process_files, app
from rickbot_agent.auth import verify_token
from rickbot_agent.auth_models import AuthUser


def _make_upload(filename: str, content: bytes, content_type: str) -> UploadFile:
    return UploadFile(
        file=BytesIO(content),
        filename=filename,
        headers=Headers({"content-type": content_type}),
    )


@pytest.mark.asyncio
async def test_process_files_rejects_oversized_upload():
    artifact_service = MagicMock()
    artifact_service.save_artifact = AsyncMock()
    oversized = _make_upload("big.png", b"x" * (11 * 1024 * 1024), "image/png")

    with pytest.raises(HTTPException) as excinfo:
        await _process_files([oversized], "mock:u1", "sess1", artifact_service)

    assert excinfo.value.status_code == 413
    artifact_service.save_artifact.assert_not_called()


@pytest.mark.asyncio
async def test_process_files_rejects_disallowed_mime_type():
    artifact_service = MagicMock()
    artifact_service.save_artifact = AsyncMock()
    html_upload = _make_upload("xss.html", b"<script>alert(1)</script>", "text/html")

    with pytest.raises(HTTPException) as excinfo:
        await _process_files([html_upload], "mock:u1", "sess1", artifact_service)

    assert excinfo.value.status_code == 400
    artifact_service.save_artifact.assert_not_called()


@pytest.mark.asyncio
async def test_process_files_sanitises_filename():
    artifact_service = MagicMock()
    artifact_service.save_artifact = AsyncMock()
    upload = _make_upload("../../secret.png", b"\x89PNG\r\n", "image/png")

    parts = await _process_files([upload], "mock:u1", "sess1", artifact_service)

    assert len(parts) == 1
    call_kwargs = artifact_service.save_artifact.call_args.kwargs
    assert call_kwargs["filename"] == "user:secret.png"


def test_get_artifact_sets_security_headers():
    mock_user = AuthUser(id="u1", email="u1@example.com", name="User 1", provider="mock")
    fake_artifact = Part(inline_data=Blob(data=b"hello", mime_type="text/plain"))

    app.dependency_overrides[verify_token] = lambda: mock_user
    try:
        with patch("main.artifact_service") as mock_svc:
            mock_svc.load_artifact = AsyncMock(return_value=fake_artifact)
            client = TestClient(app)
            resp = client.get("/artifacts/notes.txt")
    finally:
        app.dependency_overrides.pop(verify_token, None)

    assert resp.status_code == 200
    assert resp.headers.get("x-content-type-options") == "nosniff"
    assert "attachment" in resp.headers.get("content-disposition", "")
    assert 'filename="notes.txt"' in resp.headers.get("content-disposition", "")


@pytest.mark.asyncio
async def test_process_files_sanitises_windows_backslash_and_rejects_header_injection():
    artifact_service = MagicMock()
    artifact_service.save_artifact = AsyncMock()

    win_upload = _make_upload(r"..\..\win_file.png", b"\x89PNG\r\n", "image/png")
    parts = await _process_files([win_upload], "mock:u1", "sess1", artifact_service)
    assert len(parts) == 1
    assert artifact_service.save_artifact.call_args.kwargs["filename"] == "user:win_file.png"

    bad_upload = _make_upload('evil";filename="x.png', b"\x89PNG\r\n", "image/png")
    with pytest.raises(HTTPException) as excinfo:
        await _process_files([bad_upload], "mock:u1", "sess1", artifact_service)
    assert excinfo.value.status_code == 400
