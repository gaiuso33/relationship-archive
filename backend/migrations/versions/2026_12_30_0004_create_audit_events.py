"""create audit_events

Adds the `audit_events` table for the audit records of exports and deletions (issue #100,
ADR-005 stage 1), and a trigger that refuses changes to an existing record.

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-30
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0004"
down_revision: str | Sequence[str] | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "audit_events",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column(
            "occurred_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.clock_timestamp(),
            nullable=False,
        ),
        sa.Column("event_type", sa.Text(), nullable=False),
        sa.Column("outcome", sa.Text(), nullable=False),
        sa.Column("person_id", sa.Uuid(), nullable=True),
        sa.CheckConstraint(
            "(event_type = 'export.person' AND outcome IN ('issued', 'downloaded', 'refused')) "
            "OR (event_type = 'person.deletion' "
            "AND outcome IN ('started', 'completed', 'failed'))",
            name=op.f("ck_audit_events_event_allowed"),
        ),
        sa.CheckConstraint(
            "person_id IS NOT NULL OR (event_type = 'export.person' AND outcome = 'refused')",
            name=op.f("ck_audit_events_person_id_required"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_audit_events")),
    )
    op.create_index(
        op.f("ix_audit_events_owner_id_occurred_at"),
        "audit_events",
        ["owner_id", "occurred_at"],
        unique=False,
    )
    op.execute(
        """
        CREATE FUNCTION audit_events_refuse_update() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'audit records cannot be changed' USING ERRCODE = 'restrict_violation';
        END;
        $$
        """
    )
    op.execute(
        """
        CREATE TRIGGER trg_audit_events_refuse_update BEFORE UPDATE ON audit_events
        FOR EACH ROW EXECUTE FUNCTION audit_events_refuse_update()
        """
    )


def downgrade() -> None:
    # This deletes every audit record. Dropping the table drops its trigger, not the function.
    op.drop_table("audit_events")
    op.execute("DROP FUNCTION audit_events_refuse_update()")
