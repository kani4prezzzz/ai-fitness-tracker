"""Prevent duplicate completion rows while preserving existing records.

Revision ID: m1_003
Revises: m1_002
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "m1_003"
down_revision: Union[str, None] = "m1_002"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

CONSTRAINT_NAME = "uq_workout_completions_team_workout_user"
CONSTRAINT_COLUMNS = ["team_workout_id", "user_id"]


def upgrade() -> None:
    bind = op.get_bind()
    duplicates = bind.execute(
        sa.text(
            "SELECT team_workout_id, user_id, count(*) AS record_count "
            "FROM workout_completions "
            "GROUP BY team_workout_id, user_id HAVING count(*) > 1 "
            "ORDER BY team_workout_id, user_id"
        )
    ).all()
    if duplicates:
        summary = "; ".join(
            f"(team_workout_id={row.team_workout_id}, user_id={row.user_id}, "
            f"count={row.record_count})"
            for row in duplicates
        )
        raise RuntimeError(
            "Cannot add the completion uniqueness constraint; existing duplicates: "
            f"{summary}. No records were deleted."
        )

    inspector = sa.inspect(bind)
    matching = [
        constraint for constraint in inspector.get_unique_constraints(
            "workout_completions"
        )
        if constraint["column_names"] == CONSTRAINT_COLUMNS
    ]
    if matching:
        if len(matching) != 1 or matching[0]["name"] != CONSTRAINT_NAME:
            raise RuntimeError(
                "A semantically equivalent completion constraint exists under an "
                "unexpected name; inspect it before adopting this migration."
            )
        return

    op.create_unique_constraint(
        CONSTRAINT_NAME,
        "workout_completions",
        CONSTRAINT_COLUMNS,
    )


def downgrade() -> None:
    raise RuntimeError(
        "This migration is irreversible: removing the uniqueness constraint could "
        "allow duplicate workout completion records."
    )
