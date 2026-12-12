from fastapi import Request
from slowapi import Limiter
from slowapi.util import get_remote_address


def get_rate_limit_key(request: Request) -> str:
    """
    Returns the key for rate limiting.
    - If user is authenticated (scope['user'] set by AuthMiddleware, or request.state.user), returns user key.
    - Otherwise, returns the client IP address.
    """
    user = request.scope.get("user") if hasattr(request, "scope") and isinstance(request.scope, dict) else None
    if user is None:
        user = getattr(request.state, "user", None)

    if user and getattr(user, "id", None):
        provider = getattr(user, "provider", None)
        if isinstance(provider, str) and provider:
            return f"{provider}:{user.id}"
        return str(user.id)

    # Fallback to IP
    return get_remote_address(request)


# Initialize the Limiter with our custom key function and global default limits.
# Pass config_filename="" so slowapi never attempts to parse a git-crypt encrypted .env file.
limiter = Limiter(
    key_func=get_rate_limit_key,
    default_limits=["60 per minute"],
    config_filename="",
)
