"""Reconcile the two verified differences between PostgreSQL and the ORM.

Revision ID: m1_004
Revises: m1_003
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "m1_004"
down_revision: Union[str, None] = "m1_003"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

WORKOUT_USER_FK = "workouts_user_id_fkey"


def upgrade() -> None:
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    user_columns = {column["name"]: column for column in inspector.get_columns("users")}
    password_column = user_columns["password_hash"]
    if not isinstance(password_column["type"], sa.String):
        raise RuntimeError("users.password_hash is not a character column.")
    if password_column["type"].length == 225:
        op.alter_column(
            "users",
            "password_hash",
            existing_type=sa.String(225),
            type_=sa.String(255),
            existing_nullable=False,
        )
    elif password_column["type"].length != 255:
        raise RuntimeError(
            "users.password_hash must be VARCHAR(225) or VARCHAR(255); "
            "no column change was made."
        )

    inspector = sa.inspect(bind)
    workout_fks = inspector.get_foreign_keys("workouts")
    matching = [
        fk for fk in workout_fks
        if fk["constrained_columns"] == ["user_id"]
    ]
    expected_fk = (
        len(matching) == 1
        and matching[0]["referred_table"] == "users"
        and matching[0]["referred_columns"] == ["id"]
    )
    if matching and not expected_fk:
        raise RuntimeError(
            "workouts.user_id has an unexpected foreign key; no FK changes were made."
        )
    if not expected_fk:
        orphan_count = bind.execute(
            sa.text(
                "SELECT count(*) FROM workouts w "
                "LEFT JOIN users u ON u.id = w.user_id WHERE u.id IS NULL"
            )
        ).scalar_one()
        if orphan_count:
            raise RuntimeError(
                f"Cannot add workouts.user_id foreign key: {orphan_count} orphan rows found. "
                "No records were deleted or reassigned."
            )
        op.execute(
            "ALTER TABLE workouts ADD CONSTRAINT workouts_user_id_fkey "
            "FOREIGN KEY (user_id) REFERENCES users(id) NOT VALID"
        )
        op.execute(
            "ALTER TABLE workouts VALIDATE CONSTRAINT workouts_user_id_fkey"
        )


def downgrade() -> None:
    raise RuntimeError(
        "This migration is irreversible: the matching foreign key may have existed "
        "before adoption, and password_hash may already have been VARCHAR(255). "
        "Automatic downgrade could remove an unrelated constraint or narrow the column."
    )
