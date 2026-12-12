import hashlib
import os
import threading
import time

import requests
from fastapi import Depends, HTTPException, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from google.auth.transport import requests as google_requests
from google.oauth2 import id_token

from rickbot_agent.auth_models import AuthUser
from rickbot_utils.config import logger

security = HTTPBearer()

_TOKEN_CACHE_TTL_SECONDS = 60.0
_TOKEN_CACHE_MAX_SIZE = 512
_token_cache_lock = threading.Lock()
_token_cache: dict[str, tuple[AuthUser, float]] = {}


def _cache_key(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _get_cached_user(token: str) -> AuthUser | None:
    key = _cache_key(token)
    with _token_cache_lock:
        entry = _token_cache.get(key)
        if entry is None:
            return None
        user, expires_at = entry
        if time.monotonic() >= expires_at:
            _token_cache.pop(key, None)
            return None
        return user


def _set_cached_user(token: str, user: AuthUser, ttl_seconds: float = _TOKEN_CACHE_TTL_SECONDS) -> None:
    if ttl_seconds <= 0:
        return
    key = _cache_key(token)
    now = time.monotonic()
    with _token_cache_lock:
        if len(_token_cache) >= _TOKEN_CACHE_MAX_SIZE:
            expired = [k for k, (_, exp) in _token_cache.items() if now >= exp]
            for k in expired:
                _token_cache.pop(k, None)
            if len(_token_cache) >= _TOKEN_CACHE_MAX_SIZE:
                _token_cache.pop(next(iter(_token_cache)), None)
        _token_cache[key] = (user, now + ttl_seconds)


def verify_credentials(token: str) -> AuthUser | None:
    """
    Verifies the authentication token and returns an AuthUser object or None if invalid.
    """
    if not token or token == "undefined":
        return None

    # 1. Check for Mock Token (Development Only — never cached so env toggles take effect immediately)
    if token.startswith("mock:"):
        allow_mock = os.getenv("BACKEND_ALLOW_MOCK_AUTH")
        if allow_mock != "true":
            logger.warning(f"Mock auth failed. ALLOW_MOCK={allow_mock}")
            return None

        try:
            # Format: mock:id:email:name
            parts = token.split(":")
            if len(parts) < 4:
                logger.warning(f"Mock token malformed: {token}")
                return None

            return AuthUser(id=parts[1], email=parts[2], name=parts[3], provider="mock")
        except Exception as e:
            logger.error(f"Mock auth exception: {e}")
            return None

    cached = _get_cached_user(token)
    if cached is not None:
        return cached

    user: AuthUser | None = None
    cache_ttl = _TOKEN_CACHE_TTL_SECONDS

    # 2. Try Google ID Token Verification
    try:
        google_client_id = os.getenv("GOOGLE_CLIENT_ID")
        if google_client_id:
            idinfo = id_token.verify_oauth2_token(
                token, google_requests.Request(), google_client_id, clock_skew_in_seconds=10
            )
            if not idinfo.get("email_verified", False):
                logger.warning("Rejected Google ID token with unverified email.")
                return None
            exp = idinfo.get("exp")
            if exp is not None:
                cache_ttl = min(_TOKEN_CACHE_TTL_SECONDS, max(0.0, float(exp) - time.time()))
            user = AuthUser(
                id=idinfo["sub"],
                email=idinfo["email"],
                name=idinfo.get("name", idinfo["email"]),
                provider="google",
            )
    except ValueError:
        pass
    except Exception as e:
        logger.error(f"Error verifying Google token: {e}")

    # 3. Try GitHub Access Token Verification
    if not user:
        try:
            github_response = requests.get("https://api.github.com/user", headers={"Authorization": f"token {token}"}, timeout=5)
            if github_response.status_code == 200:
                user_data = github_response.json()
                email = user_data.get("email")
                if not email:
                    emails_resp = requests.get(
                        "https://api.github.com/user/emails", headers={"Authorization": f"token {token}"}, timeout=5
                    )
                    if emails_resp.status_code == 200:
                        emails = emails_resp.json()
                        verified_emails = [e for e in emails if e.get("verified")]
                        primary_email = next(
                            (e["email"] for e in verified_emails if e.get("primary")),
                            verified_emails[0]["email"] if verified_emails else None,
                        )
                        email = primary_email

                user = AuthUser(
                    id=str(user_data["id"]),
                    email=email or f"{user_data['login']}@github.com",
                    name=user_data.get("name") or user_data["login"],
                    provider="github",
                )
        except Exception as e:
            logger.error(f"Error verifying GitHub token: {e}")

    if user is not None:
        _set_cached_user(token, user, ttl_seconds=cache_ttl)

    return user


async def verify_token(request: Request, creds: HTTPAuthorizationCredentials = Depends(security)) -> AuthUser:
    """
    Dependency that enforces authentication.
    """
    # Check request.scope set by AuthMiddleware (ASGI style)
    user = request.scope.get("user")
    if user:
        return user

    raise HTTPException(status_code=401, detail="Invalid authentication credentials")
