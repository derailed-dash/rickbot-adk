from unittest.mock import MagicMock

import pytest
from fastapi import HTTPException, Request

from rickbot_agent.auth import verify_credentials, verify_token
from rickbot_agent.auth_models import AuthUser


def test_verify_credentials_valid_mock():
    # Mock token format: "mock:user_id:email:name"
    token = "mock:123:test@example.com:Test User"

    user = verify_credentials(token)

    assert isinstance(user, AuthUser)
    assert user.id == "123"
    assert user.email == "test@example.com"
    assert user.name == "Test User"
    assert user.provider == "mock"


def test_verify_credentials_invalid_prefix():
    token = "invalid:123:test@example.com:Test User"
    user = verify_credentials(token)
    assert user is None


def test_verify_credentials_malformed():
    token = "mock:broken"
    user = verify_credentials(token)
    assert user is None


@pytest.mark.asyncio
async def test_verify_token_dependency_success():
    # Create mock request with user in scope (ASGI style used in our AuthMiddleware)
    request = MagicMock(spec=Request)
    user = AuthUser(id="123", email="test@example.com", name="Test", provider="mock")
    request.scope = {"user": user}

    result = await verify_token(request)
    assert result == user


@pytest.mark.asyncio
async def test_verify_token_dependency_failure():
    # Create mock request WITHOUT user in scope
    request = MagicMock(spec=Request)
    request.scope = {}

    with pytest.raises(HTTPException) as excinfo:
        await verify_token(request)
    assert excinfo.value.status_code == 401


def test_verify_credentials_rejects_unverified_google_email():
    from unittest.mock import patch

    from rickbot_agent import auth as auth_module

    auth_module._token_cache.clear()
    with (
        patch.dict("os.environ", {"GOOGLE_CLIENT_ID": "client-123"}),
        patch(
            "rickbot_agent.auth.id_token.verify_oauth2_token",
            return_value={"sub": "g-1", "email": "unverified@example.com", "email_verified": False},
        ),
    ):
        assert verify_credentials("google-unverified-token") is None


def test_verify_credentials_caches_verified_google_token():
    from unittest.mock import patch

    from rickbot_agent import auth as auth_module

    auth_module._token_cache.clear()
    with (
        patch.dict("os.environ", {"GOOGLE_CLIENT_ID": "client-123"}),
        patch(
            "rickbot_agent.auth.id_token.verify_oauth2_token",
            return_value={"sub": "g-2", "email": "ok@example.com", "name": "OK", "email_verified": True},
        ) as mock_verify,
    ):
        u1 = verify_credentials("google-cached-token")
        u2 = verify_credentials("google-cached-token")

        assert u1 == u2
        assert u1 is not None and u1.provider == "google"
        assert mock_verify.call_count == 1


def test_verify_credentials_prefers_verified_github_email():
    from unittest.mock import patch

    from rickbot_agent import auth as auth_module

    auth_module._token_cache.clear()
    user_resp = MagicMock(status_code=200)
    user_resp.json.return_value = {"id": 99, "login": "octo", "name": "Octo", "email": None}
    emails_resp = MagicMock(status_code=200)
    emails_resp.json.return_value = [
        {"email": "spoof@example.com", "primary": True, "verified": False},
        {"email": "real@example.com", "primary": False, "verified": True},
    ]

    with (
        patch.dict("os.environ", {"GOOGLE_CLIENT_ID": ""}),
        patch("rickbot_agent.auth.requests.get", side_effect=[user_resp, emails_resp]),
    ):
        user = verify_credentials("gho_test_token_123")
        assert user is not None
        assert user.provider == "github"
        assert user.email == "real@example.com"


def test_verify_credentials_does_not_cache_google_token_past_exp():
    import time
    from unittest.mock import patch

    from rickbot_agent import auth as auth_module

    auth_module._token_cache.clear()
    with (
        patch.dict("os.environ", {"GOOGLE_CLIENT_ID": "client-123"}),
        patch(
            "rickbot_agent.auth.id_token.verify_oauth2_token",
            return_value={
                "sub": "g-exp",
                "email": "exp@example.com",
                "name": "Expiring",
                "email_verified": True,
                "exp": time.time() - 1.0,
            },
        ) as mock_verify,
    ):
        u1 = verify_credentials("google-expiring-token")
        u2 = verify_credentials("google-expiring-token")

        assert u1 is not None and u2 is not None
        assert mock_verify.call_count == 2


def test_token_cache_evicts_oldest_entry_instead_of_clearing():
    from rickbot_agent import auth as auth_module

    auth_module._token_cache.clear()
    user = AuthUser(id="1", email="u@example.com", name="User", provider="google")
    for idx in range(auth_module._TOKEN_CACHE_MAX_SIZE):
        auth_module._set_cached_user(f"tok-{idx}", user)

    auth_module._set_cached_user("tok-overflow", user)

    assert len(auth_module._token_cache) == auth_module._TOKEN_CACHE_MAX_SIZE
    assert auth_module._get_cached_user("tok-0") is None
    assert auth_module._get_cached_user("tok-1") == user
    assert auth_module._get_cached_user("tok-overflow") == user
