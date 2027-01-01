"""allow archive exports

Allows export tickets for the whole archive, which have no person, and their audit events
(issue #112, ADR-005 stage 2).

Revision ID: 0007
Revises: 0006
Create Date: 2027-01-01
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = "0007"
down_revision: str | Sequence[str] | None = "0006"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OTHER_EVENTS = (
    "OR (event_type = 'person.deletion' AND outcome IN ('started', 'completed', 'failed')) "
    "OR (event_type = 'reauthentication' AND outcome IN ('accepted', 'refused'))"
)
PERSON_REQUIRED = "person_id IS NOT NULL OR (event_type = 'export.person' AND outcome = 'refused')"


def _replace_check(table: str, name: str, condition: str) -> None:
    full_name = op.f(f"ck_{table}_{name}")
    op.drop_constraint(full_name, table, type_="check")
    op.create_check_constraint(full_name, table, condition)


def upgrade() -> None:
    op.alter_column("export_tickets", "person_id", existing_type=sa.Uuid(), nullable=True)
    _replace_check("export_tickets", "scope_allowed", "scope IN ('person', 'archive')")
    op.create_check_constraint(
        op.f("ck_export_tickets_person_id_matches_scope"),
        "export_tickets",
        "(scope = 'person') = (person_id IS NOT NULL)",
    )
    _replace_check(
        "audit_events",
        "event_allowed",
        "(event_type IN ('export.person', 'export.archive') "
        f"AND outcome IN ('issued', 'downloaded', 'refused')) {OTHER_EVENTS}",
    )
    _replace_check(
        "audit_events",
        "person_id_required",
        f"{PERSON_REQUIRED} OR event_type IN ('export.archive', 'reauthentication')",
    )
    _replace_check(
        "audit_events",
        "person_id_not_allowed",
        "person_id IS NULL OR event_type NOT IN ('export.archive', 'reauthentication')",
    )


def downgrade() -> None:
    # The earlier rules do not allow these rows, so they are deleted. Others are kept.
    op.execute("DELETE FROM audit_events WHERE event_type = 'export.archive'")
    op.execute("DELETE FROM export_tickets WHERE scope = 'archive'")
    _replace_check(
        "audit_events",
        "person_id_not_allowed",
        "person_id IS NULL OR event_type <> 'reauthentication'",
    )
    _replace_check(
        "audit_events",
        "person_id_required",
        f"{PERSON_REQUIRED} OR event_type = 'reauthentication'",
    )
    _replace_check(
        "audit_events",
        "event_allowed",
        "(event_type = 'export.person' AND outcome IN ('issued', 'downloaded', 'refused')) "
        f"{OTHER_EVENTS}",
    )
    op.drop_constraint(
        op.f("ck_export_tickets_person_id_matches_scope"), "export_tickets", type_="check"
    )
    _replace_check("export_tickets", "scope_allowed", "scope = 'person'")
    op.alter_column("export_tickets", "person_id", existing_type=sa.Uuid(), nullable=False)
