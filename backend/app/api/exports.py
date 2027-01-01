"""Exports API: ask for a ticket, then use it to download the file (issues #104, #112, ADR-005).

Exporting the whole archive also needs a new password sign-in (app/api/reauthentication.py).

The owner is `user.user_id`, taken from the verified token. The ticket travels only in bodies,
never in a URL, so it cannot reach URL logs, browser history or referrers.
"""

from typing import Annotated

from fastapi import APIRouter, Depends, Response, status
from sqlalchemy.orm import Session

from app.api.deps import CurrentUser, require_user
from app.api.people import no_store
from app.core.errors import AppError, ErrorCode, ErrorResponse
from app.db.session import get_session
from app.schemas.exports import (
    ArchiveExportRequest,
    ExportDownload,
    ExportFile,
    ExportRequest,
    ExportTicketResponse,
)
from app.services import exports as exports_service

router = APIRouter(
    prefix="/exports",
    tags=["exports"],
    dependencies=[Depends(require_user), Depends(no_store)],
    responses={
        401: {"model": ErrorResponse},
        404: {"model": ErrorResponse},
        413: {"model": ErrorResponse},
        503: {"model": ErrorResponse},
    },
)

SessionDep = Annotated[Session, Depends(get_session)]


@router.post(
    "",
    status_code=status.HTTP_201_CREATED,
    summary="Ask to export one of my people, or my whole archive",
    responses={403: {"model": ErrorResponse}},
)
def create_export(
    data: ExportRequest, user: CurrentUser, session: SessionDep
) -> ExportTicketResponse:
    if isinstance(data, ArchiveExportRequest):
        issued = exports_service.issue_archive_ticket(session, user.user_id)
    else:
        issued = exports_service.issue_person_ticket(session, user.user_id, data.person_id)
    if issued is None:
        raise AppError(ErrorCode.NOT_FOUND)
    return ExportTicketResponse(ticket=issued.ticket, expires_at=issued.expires_at)


@router.post(
    "/download",
    summary="Download an export with its ticket",
    response_class=Response,
    responses={200: {"model": ExportFile, "description": "The exported file"}},
)
def download_export(data: ExportDownload, user: CurrentUser, session: SessionDep) -> Response:
    if data.scope == "archive":
        download = exports_service.redeem_archive_ticket(session, user.user_id, data.ticket)
    else:
        download = exports_service.redeem_person_ticket(session, user.user_id, data.ticket)
    if download is None:
        raise AppError(ErrorCode.NOT_FOUND)
    return Response(
        download.content,
        media_type="application/json",
        headers={
            # Set here because `no_store` does not reach a response that a route builds itself.
            "Cache-Control": "no-store",
            "Content-Disposition": f'attachment; filename="{download.filename}"',
        },
    )
