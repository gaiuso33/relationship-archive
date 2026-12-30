"""create export_tickets

Adds the `export_tickets` table for the single-use download tickets of the export of one person
(issue #104, ADR-005 stage 1).

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-30
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0005"
down_revision: str | Sequence[str] | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "export_tickets",
        sa.Column("token_hash", sa.LargeBinary(), nullable=False),
        sa.Column("owner_id", sa.Uuid(), nullable=False),
        sa.Column("scope", sa.Text(), nullable=False),
        sa.Column("person_id", sa.Uuid(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "octet_length(token_hash) = 32",
            name=op.f("ck_export_tickets_token_hash_is_sha256"),
        ),
        sa.CheckConstraint("scope = 'person'", name=op.f("ck_export_tickets_scope_allowed")),
        sa.CheckConstraint(
            "expires_at > created_at", name=op.f("ck_export_tickets_expires_after_creation")
        ),
        sa.ForeignKeyConstraint(
            ["person_id", "owner_id"],
            ["people.id", "people.owner_id"],
            name="fk_export_tickets_person_id_owner_id_people",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("token_hash", name=op.f("pk_export_tickets")),
    )
    op.create_index(
        op.f("ix_export_tickets_owner_id_person_id"),
        "export_tickets",
        ["owner_id", "person_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_table("export_tickets")
