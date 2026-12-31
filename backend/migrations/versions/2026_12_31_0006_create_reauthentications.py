"""create reauthentications

Adds the `reauthentications` table for the single-use permission that a new password sign-in
gives, and allows its audit events (issue #109, ADR-005 decision 4).

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-31
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0006"
down_revision: str | Sequence[str] | None = "0005"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

EVENTS_BEFORE = (
    "(event_type = 'export.person' AND outcome IN ('issued', 'downloaded', 'refused')) "
    "OR (event_type = 'person.deletion' AND outcome IN ('started', 'completed', 'failed'))"
)
PERSON_REQUIRED_BEFORE = (
    "person_id IS NOT NULL OR (event_type = 'export.person' AND outcome = 'refused')"
)


def _replace_audit_check(name: str, condition: str) -> None:
    op.drop_constraint(op.f(name), "audit_events", type_="check")
    op.create_check_constraint(op.f(name), "audit_events", condition)


def upgrade() -> None:
    op.create_table(
        "reauthentications",
        sa.Column("session_id", sa.Uuid(), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("purpose", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "purpose = 'archive_export'", name=op.f("ck_reauthentications_purpose_allowed")
        ),
        sa.CheckConstraint(
            "expires_at > created_at", name=op.f("ck_reauthentications_expires_after_creation")
        ),
        sa.PrimaryKeyConstraint("session_id", name=op.f("pk_reauthentications")),
    )
    op.create_index(
        op.f("ix_reauthentications_owner_id"), "reauthentications", ["owner_id"], unique=False
    )
    _replace_audit_check(
        "ck_audit_events_event_allowed",
        f"{EVENTS_BEFORE} "
        "OR (event_type = 'reauthentication' AND outcome IN ('accepted', 'refused'))",
    )
    _replace_audit_check(
        "ck_audit_events_person_id_required",
        f"{PERSON_REQUIRED_BEFORE} OR event_type = 'reauthentication'",
    )
    op.create_check_constraint(
        op.f("ck_audit_events_person_id_not_allowed"),
        "audit_events",
        "person_id IS NULL OR event_type <> 'reauthentication'",
    )


def downgrade() -> None:
    # The earlier rules do not allow these records, so they are deleted. Others are kept.
    op.execute("DELETE FROM audit_events WHERE event_type = 'reauthentication'")
    op.drop_constraint(op.f("ck_audit_events_person_id_not_allowed"), "audit_events", type_="check")
    _replace_audit_check("ck_audit_events_person_id_required", PERSON_REQUIRED_BEFORE)
    _replace_audit_check("ck_audit_events_event_allowed", EVENTS_BEFORE)
    op.drop_table("reauthentications")
