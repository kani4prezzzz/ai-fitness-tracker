"""Add the existing optional individual athlete assignment.

Revision ID: m1_002
Revises: m1_001
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "m1_002"
down_revision: Union[str, None] = "m1_001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

CONSTRAINT_NAME = "team_workouts_assigned_athlete_id_fkey"
INDEX_NAME = "ix_team_workouts_assigned_athlete_id"


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    columns = {column["name"]: column for column in inspector.get_columns("team_workouts")}

    if "assigned_athlete_id" not in columns:
        op.add_column(
            "team_workouts",
            sa.Column("assigned_athlete_id", sa.Integer(), nullable=True),
        )
        op.create_foreign_key(
            CONSTRAINT_NAME,
            "team_workouts",
            "users",
            ["assigned_athlete_id"],
            ["id"],
        )
    else:
        column = columns["assigned_athlete_id"]
        if not isinstance(column["type"], sa.Integer) or not column["nullable"]:
            raise RuntimeError(
                "team_workouts.assigned_athlete_id must be nullable INTEGER."
            )
        foreign_keys = inspector.get_foreign_keys("team_workouts")
        matches = [
            fk for fk in foreign_keys
            if fk["constrained_columns"] == ["assigned_athlete_id"]
        ]
        if len(matches) != 1 or (
            matches[0]["referred_table"] != "users"
            or matches[0]["referred_columns"] != ["id"]
        ):
            raise RuntimeError(
                "Existing assigned_athlete_id foreign key does not match users.id."
            )

    inspector = sa.inspect(bind)
    indexes = inspector.get_indexes("team_workouts")
    matching_indexes = [
        index for index in indexes
        if index["name"] == INDEX_NAME
        and index["column_names"] == ["assigned_athlete_id"]
        and not index.get("unique", False)
    ]
    if not matching_indexes:
        conflicting = [index for index in indexes if index["name"] == INDEX_NAME]
        if conflicting:
            raise RuntimeError(
                f"Index {INDEX_NAME} exists with an unexpected definition."
            )
        op.create_index(INDEX_NAME, "team_workouts", ["assigned_athlete_id"])


def downgrade() -> None:
    raise RuntimeError(
        "The assigned_athlete_id column may contain historical assignment data; "
        "automatic downgrade is disabled to prevent data loss."
    )
