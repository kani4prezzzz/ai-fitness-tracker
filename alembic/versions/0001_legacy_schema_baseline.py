"""Create or validate the six-table legacy schema.

Revision ID: m1_001
Revises:
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "m1_001"
down_revision: Union[str, None] = None
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

TABLES = {
    "users",
    "teams",
    "team_members",
    "workouts",
    "team_workouts",
    "workout_completions",
}


def _column_signature(column, dialect):
    sql_type = column["type"].compile(dialect=dialect).upper()
    return sql_type, column["nullable"]


def _validate_existing_schema(bind):
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names()) - {"alembic_version"}
    if tables != TABLES:
        raise RuntimeError(
            "Existing database tables do not match the verified legacy baseline; "
            f"expected {sorted(TABLES)}, found {sorted(tables)}. No schema changes were made."
        )

    expected_columns = {
        "users": {
            "id": {"INTEGER": False},
            "username": {"VARCHAR(50)": False},
            "password_hash": {
                "VARCHAR(225)": False,
                "VARCHAR(255)": False,
            },
            "weekly_goal": {"INTEGER": False},
            "role": {"VARCHAR(20)": False},
        },
        "teams": {
            "id": {"INTEGER": False},
            "name": {"VARCHAR(100)": False},
            "invite_code": {"VARCHAR(20)": False},
            "coach_id": {"INTEGER": False},
        },
        "team_members": {
            "id": {"INTEGER": False},
            "user_id": {"INTEGER": False},
            "team_id": {"INTEGER": False},
        },
        "workouts": {
            "id": {"INTEGER": False},
            "exercise": {"VARCHAR(100)": False},
            "sets": {"INTEGER": False},
            "reps": {"INTEGER": False},
            "weight": {"DOUBLE PRECISION": False},
            "user_id": {"INTEGER": False},
            "created_at": {"TIMESTAMP WITH TIME ZONE": False},
            "workout_date": {"DATE": False},
        },
        "team_workouts": {
            "id": {"INTEGER": False},
            "team_id": {"INTEGER": False},
            "exercise": {"VARCHAR(100)": False},
            "sets": {"INTEGER": False},
            "reps": {"INTEGER": False},
            "target_weight": {"DOUBLE PRECISION": True},
            "scheduled_date": {"DATE": False},
            "notes": {"VARCHAR(500)": True},
            "created_at": {"TIMESTAMP WITH TIME ZONE": False},
        },
        "workout_completions": {
            "id": {"INTEGER": False},
            "team_workout_id": {"INTEGER": False},
            "user_id": {"INTEGER": False},
            "completed_sets": {"INTEGER": False},
            "completed_reps": {"INTEGER": False},
            "actual_weight": {"DOUBLE PRECISION": True},
            "completed_at": {"TIMESTAMP WITH TIME ZONE": False},
        },
    }

    for table, expected in expected_columns.items():
        actual = {
            column["name"]: _column_signature(column, bind.dialect)
            for column in inspector.get_columns(table)
        }
        expected_names = set(expected)
        if table == "team_workouts" and "assigned_athlete_id" in actual:
            expected_names.add("assigned_athlete_id")
        if set(actual) != expected_names:
            raise RuntimeError(
                f"Unexpected columns in {table}; no schema changes were made."
            )
        for name, signatures in expected.items():
            if actual.get(name) not in signatures.items():
                raise RuntimeError(
                    f"Unexpected definition for {table}.{name}; "
                    "no schema changes were made."
                )
        if table == "team_workouts" and "assigned_athlete_id" in actual:
            if actual["assigned_athlete_id"] != ("INTEGER", True):
                raise RuntimeError(
                    "team_workouts.assigned_athlete_id has an unexpected definition; "
                    "no schema changes were made."
                )

    expected_primary_keys = {
        "users": ["id"],
        "teams": ["id"],
        "team_members": ["id"],
        "workouts": ["id"],
        "team_workouts": ["id"],
        "workout_completions": ["id"],
    }
    for table, columns in expected_primary_keys.items():
        actual = inspector.get_pk_constraint(table).get("constrained_columns")
        if actual != columns:
            raise RuntimeError(
                f"Unexpected primary key on {table}; no schema changes were made."
            )

    expected_foreign_keys = {
        "teams": {("coach_id", "users", "id")},
        "team_members": {
            ("user_id", "users", "id"),
            ("team_id", "teams", "id"),
        },
        "team_workouts": {("team_id", "teams", "id")},
        "workout_completions": {
            ("team_workout_id", "team_workouts", "id"),
            ("user_id", "users", "id"),
        },
        "workouts": set(),
    }
    for table, expected in expected_foreign_keys.items():
        actual = {
            (
                fk["constrained_columns"][0],
                fk["referred_table"],
                fk["referred_columns"][0],
            )
            for fk in inspector.get_foreign_keys(table)
        }
        if table == "workouts" and (
            "user_id",
            "users",
            "id",
        ) in actual:
            expected = {("user_id", "users", "id")}
        if table == "team_workouts" and "assigned_athlete_id" in {
            c["name"] for c in inspector.get_columns(table)
        }:
            expected = expected | {("assigned_athlete_id", "users", "id")}
        if actual != expected:
            raise RuntimeError(
                f"Unexpected foreign keys on {table}; no schema changes were made."
            )

    expected_uniques = {
        "users": {("username",)},
        "teams": {("invite_code",)},
        "team_members": {("user_id", "team_id")},
        "workouts": set(),
        "team_workouts": set(),
        "workout_completions": set(),
    }
    for table, expected in expected_uniques.items():
        actual = {
            tuple(unique["column_names"])
            for unique in inspector.get_unique_constraints(table)
        }
        if table == "workout_completions" and ("team_workout_id", "user_id") in actual:
            expected = {("team_workout_id", "user_id")}
        if actual != expected:
            raise RuntimeError(
                f"Unexpected unique constraints on {table}; no schema changes were made."
            )

    expected_indexes = {
        ("team_members", "ix_team_members_id", ("id",)),
        ("workouts", "ix_workouts_id", ("id",)),
        ("team_workouts", "ix_team_workouts_id", ("id",)),
        ("workout_completions", "ix_workout_completions_id", ("id",)),
    }
    actual_indexes = {
        (table, index["name"], tuple(index["column_names"]))
        for table in TABLES
        for index in inspector.get_indexes(table)
    }
    if not expected_indexes.issubset(actual_indexes):
        raise RuntimeError(
            "One or more legacy indexes are missing; no schema changes were made."
        )


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    tables = set(inspector.get_table_names()) - {"alembic_version"}

    if tables:
        _validate_existing_schema(bind)
        return

    op.create_table(
        "users",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("username", sa.String(50), nullable=False),
        sa.Column("password_hash", sa.String(225), nullable=False),
        sa.Column("weekly_goal", sa.Integer(), server_default="4", nullable=False),
        sa.Column("role", sa.String(20), server_default="athlete", nullable=False),
        sa.PrimaryKeyConstraint("id", name="users_pkey"),
        sa.UniqueConstraint("username", name="users_username_key"),
    )
    op.create_table(
        "teams",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("name", sa.String(100), nullable=False),
        sa.Column("invite_code", sa.String(20), nullable=False),
        sa.Column("coach_id", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["coach_id"], ["users.id"], name="teams_coach_id_fkey"),
        sa.PrimaryKeyConstraint("id", name="teams_pkey"),
        sa.UniqueConstraint("invite_code", name="teams_invite_code_key"),
    )
    op.create_table(
        "team_members",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("team_id", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["team_id"], ["teams.id"], name="team_members_team_id_fkey"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], name="team_members_user_id_fkey"),
        sa.PrimaryKeyConstraint("id", name="team_members_pkey"),
        sa.UniqueConstraint("user_id", "team_id", name="team_members_user_id_team_id_key"),
    )
    op.create_index("ix_team_members_id", "team_members", ["id"])
    op.create_table(
        "workouts",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("exercise", sa.String(100), nullable=False),
        sa.Column("sets", sa.Integer(), nullable=False),
        sa.Column("reps", sa.Integer(), nullable=False),
        sa.Column("weight", sa.Float(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("workout_date", sa.Date(), nullable=False),
        sa.PrimaryKeyConstraint("id", name="workouts_pkey"),
    )
    op.create_index("ix_workouts_id", "workouts", ["id"])
    op.create_table(
        "team_workouts",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("team_id", sa.Integer(), nullable=False),
        sa.Column("exercise", sa.String(100), nullable=False),
        sa.Column("sets", sa.Integer(), nullable=False),
        sa.Column("reps", sa.Integer(), nullable=False),
        sa.Column("target_weight", sa.Float(), nullable=True),
        sa.Column("scheduled_date", sa.Date(), nullable=False),
        sa.Column("notes", sa.String(500), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["team_id"], ["teams.id"], name="team_workouts_team_id_fkey"),
        sa.PrimaryKeyConstraint("id", name="team_workouts_pkey"),
    )
    op.create_index("ix_team_workouts_id", "team_workouts", ["id"])
    op.create_table(
        "workout_completions",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("team_workout_id", sa.Integer(), nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("completed_sets", sa.Integer(), nullable=False),
        sa.Column("completed_reps", sa.Integer(), nullable=False),
        sa.Column("actual_weight", sa.Float(), nullable=True),
        sa.Column("completed_at", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["team_workout_id"], ["team_workouts.id"], name="workout_completions_team_workout_id_fkey"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], name="workout_completions_user_id_fkey"),
        sa.PrimaryKeyConstraint("id", name="workout_completions_pkey"),
    )
    op.create_index("ix_workout_completions_id", "workout_completions", ["id"])


def downgrade() -> None:
    bind = op.get_bind()
    tables = set(sa.inspect(bind).get_table_names()) - {"alembic_version"}
    if tables:
        raise RuntimeError(
            "The legacy baseline owns existing data and cannot be downgraded automatically."
        )
