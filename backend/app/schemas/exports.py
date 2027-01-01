"""Schemas for the exports API and the exported file (docs/exports-api.md).

The file has only the fields listed here. It is approved content (issues #104 and
#112): adding, removing or renaming a field needs the owner's approval and a new `format_version`.
"""

import uuid
from datetime import UTC, date, datetime
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field

# Written in UTC whatever time zone the database connection uses.
UtcDatetime = Annotated[datetime, AfterValidator(lambda value: value.astimezone(UTC))]


class PersonExportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scope: Literal["person"]
    person_id: uuid.UUID


class ArchiveExportRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scope: Literal["archive"]


ExportRequest = Annotated[PersonExportRequest | ArchiveExportRequest, Field(discriminator="scope")]


class ExportTicketResponse(BaseModel):
    ticket: str
    expires_at: UtcDatetime


class ExportDownload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # The exact shape of `secrets.token_urlsafe(32)`.
    ticket: str = Field(pattern=r"^[A-Za-z0-9_-]{43}$")
    scope: Literal["person", "archive"]


class ExportedNote(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    content: str
    created_at: UtcDatetime
    updated_at: UtcDatetime


class ExportedPerson(BaseModel):
    display_name: str
    birthday: date | None
    timezone: str | None
    interests: list[str]
    preferences: list[str]
    created_at: UtcDatetime
    updated_at: UtcDatetime
    notes: list[ExportedNote]


class ExportFile(BaseModel):
    """The downloaded file. It holds no identifiers: a note belongs to the person it is in."""

    format: Literal["relationship-archive-export"] = "relationship-archive-export"
    format_version: Literal[1] = 1
    scope: Literal["person", "archive"]
    exported_at: UtcDatetime
    people: list[ExportedPerson]
