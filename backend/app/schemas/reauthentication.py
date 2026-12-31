"""Schemas for the re-authentication API (docs/reauthentication-api.md)."""

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field, SecretStr

from app.core.auth import MAX_TOKEN_LENGTH
from app.schemas.exports import UtcDatetime


class Purpose(StrEnum):
    """The one action a permission is for. A new one also needs a migration."""

    ARCHIVE_EXPORT = "archive_export"


class ReauthenticationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    # The token of the new sign-in. Secret, so that printing the model does not reveal it.
    access_token: SecretStr = Field(min_length=1, max_length=MAX_TOKEN_LENGTH)
    purpose: Purpose


class ReauthenticationResponse(BaseModel):
    expires_at: UtcDatetime
