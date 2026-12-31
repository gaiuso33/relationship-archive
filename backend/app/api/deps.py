"""Shared FastAPI dependencies. `require_user` is the one way a route learns who is calling."""

import logging
from collections.abc import Callable
from typing import Annotated

from fastapi import Depends, Request

from app.core.auth import (
    MAX_TOKEN_LENGTH,
    AuthenticatedUser,
    AuthenticationFailed,
    KeyUnavailable,
    RejectionReason,
    SignIn,
    TokenVerifier,
)
from app.core.errors import AppError, ErrorCode, log_error

logger = logging.getLogger("app.auth")


def _bearer_token(request: Request) -> str:
    """Read the token from the one `Authorization: Bearer <token>` header.

    Nothing else in the request (body, query string, other headers, cookies) is consulted.
    """
    values = request.headers.getlist("authorization")
    if not values:
        raise AuthenticationFailed(RejectionReason.MISSING_CREDENTIALS)
    if len(values) != 1:
        raise AuthenticationFailed(RejectionReason.MALFORMED_AUTHORIZATION)
    scheme, separator, token = values[0].partition(" ")
    if (
        scheme.lower() != "bearer"
        or not separator
        or not token
        or token != token.strip()
        or " " in token
        or len(token) > MAX_TOKEN_LENGTH
    ):
        raise AuthenticationFailed(RejectionReason.MALFORMED_AUTHORIZATION)
    return token


def token_verifier(request: Request) -> TokenVerifier:
    verifier: TokenVerifier | None = getattr(request.app.state, "token_verifier", None)
    if verifier is None:
        logger.error("auth_not_configured", extra={"event": "auth_not_configured"})
        raise AppError(ErrorCode.SERVICE_UNAVAILABLE)
    return verifier


def keys_unavailable(exc: KeyUnavailable) -> AppError:
    """Log that the signing keys cannot be obtained, and return the error to raise."""
    # The category is a fixed word (dns, connect, tls, status, deadline, size, body).
    log_error(f"auth_keys_unavailable_{exc.category.value}", exc, logging.ERROR)
    return AppError(ErrorCode.SERVICE_UNAVAILABLE)


def _authenticate[T](request: Request, verify: Callable[[TokenVerifier, str], T]) -> T:
    verifier = token_verifier(request)
    try:
        return verify(verifier, _bearer_token(request))
    except AuthenticationFailed as exc:
        # The event name comes from a fixed enum, never from request data.
        event = f"auth_rejected_{exc.reason.value}"
        logger.warning(event, extra={"event": event})
        raise AppError(ErrorCode.UNAUTHORIZED) from None
    except KeyUnavailable as exc:
        raise keys_unavailable(exc) from None


def require_user(request: Request) -> AuthenticatedUser:
    """Authenticate the request from its Bearer token and return the verified identity.

    A synchronous dependency on purpose: fetching signing keys blocks, so FastAPI runs it in
    its thread pool. Failures become fixed, privacy-safe errors: 401 for a bad or missing
    token, 503 when verification itself is unavailable (never a pass).
    """
    return _authenticate(request, TokenVerifier.verify)


def require_sign_in(request: Request) -> SignIn:
    """The same as `require_user`, for the one route that also needs to know the session."""
    return _authenticate(request, TokenVerifier.verify_sign_in)


CurrentUser = Annotated[AuthenticatedUser, Depends(require_user)]
CurrentSignIn = Annotated[SignIn, Depends(require_sign_in)]
