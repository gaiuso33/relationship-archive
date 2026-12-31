"""Re-authentication API: exchange a new password sign-in for one permission (issue #109).

The password goes from the app straight to Supabase, never here. The new token arrives in the
body and is handled like the request's own: never stored, logged or returned.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Request, status
from sqlalchemy.orm import Session

from app.api.deps import CurrentSignIn, keys_unavailable, token_verifier
from app.api.people import no_store
from app.core.auth import AuthenticationFailed, KeyUnavailable
from app.core.errors import AppError, ErrorCode, ErrorResponse
from app.db.session import get_session
from app.schemas.reauthentication import ReauthenticationRequest, ReauthenticationResponse
from app.services import reauthentication as reauthentication_service

router = APIRouter(
    prefix="/reauthentication",
    tags=["reauthentication"],
    dependencies=[Depends(no_store)],
    responses={
        401: {"model": ErrorResponse},
        403: {"model": ErrorResponse},
        503: {"model": ErrorResponse},
    },
)


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    summary="Prove a new password sign-in before a sensitive action",
)
def reauthenticate(
    data: ReauthenticationRequest,
    current: CurrentSignIn,
    request: Request,
    session: Annotated[Session, Depends(get_session)],
) -> ReauthenticationResponse:
    try:
        new = token_verifier(request).verify_sign_in(data.access_token.get_secret_value())
    except AuthenticationFailed:
        new = None
    except KeyUnavailable as exc:
        # Not a refusal: nothing is known about the token.
        raise keys_unavailable(exc) from None
    expires_at = reauthentication_service.give_permission(session, current, new, data.purpose)
    if expires_at is None:
        # Not 401: the app would take that as the end of the current session.
        raise AppError(ErrorCode.FORBIDDEN)
    return ReauthenticationResponse(expires_at=expires_at)
