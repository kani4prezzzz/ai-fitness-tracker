"""Add organization and organization membership schema.

Revision ID: m2a1_001
Revises: m1_004
"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "m2a1_001"
down_revision: Union[str, None] = "m1_004"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

ORGANIZATION_MEMBERSHIP_INDEX = "ix_organization_memberships_organization_id"
TEAM_ORGANIZATION_INDEX = "ix_teams_organization_id"


def upgrade() -> None:
    dialect = op.get_bind().dialect.name
    if dialect == "postgresql":
        slug_check = "slug ~ '^[a-z0-9]+(-[a-z0-9]+)*$'"
    elif dialect == "sqlite":
        slug_check = (
            "length(slug) > 0 AND slug NOT GLOB '*[^a-z0-9-]*' "
            "AND slug GLOB '[a-z0-9]*' AND slug GLOB '*[a-z0-9]' "
            "AND instr(slug, '--') = 0"
        )
    else:
        raise RuntimeError(f"Unsupported database dialect for slug validation: {dialect}")

    op.create_table(
        "organizations",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("slug", sa.String(length=80), nullable=False),
        sa.Column(
            "status",
            sa.String(length=20),
            server_default=sa.text("'setup_pending'"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "status IN ('setup_pending', 'active')",
            name="ck_organizations_status",
        ),
        sa.CheckConstraint(
            slug_check,
            name="ck_organizations_slug_format",
        ),
        sa.PrimaryKeyConstraint("id", name="organizations_pkey"),
        sa.UniqueConstraint("slug", name="uq_organizations_slug"),
    )
    op.create_index(
        "ix_organizations_status",
        "organizations",
        ["status"],
    )

    op.create_table(
        "organization_memberships",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("organization_id", sa.Integer(), nullable=False),
        sa.Column(
            "status",
            sa.String(length=20),
            server_default=sa.text("'pending'"),
            nullable=False,
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("effective_start_date", sa.Date(), nullable=True),
        sa.Column("effective_end_date", sa.Date(), nullable=True),
        sa.CheckConstraint(
            "status IN ('pending', 'active', 'suspended', 'ended')",
            name="ck_organization_memberships_status",
        ),
        sa.CheckConstraint(
            "effective_end_date IS NULL OR effective_start_date IS NULL "
            "OR effective_end_date >= effective_start_date",
            name="ck_organization_memberships_effective_dates",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name="organization_memberships_organization_id_fkey",
        ),
        sa.ForeignKeyConstraint(
            ["user_id"],
            ["users.id"],
            name="organization_memberships_user_id_fkey",
        ),
        sa.PrimaryKeyConstraint("id", name="organization_memberships_pkey"),
        sa.UniqueConstraint(
            "user_id",
            "organization_id",
            name="uq_organization_memberships_user_organization",
        ),
    )
    op.create_index(
        ORGANIZATION_MEMBERSHIP_INDEX,
        "organization_memberships",
        ["organization_id"],
    )

    with op.batch_alter_table("teams") as batch_op:
        batch_op.add_column(
            sa.Column("organization_id", sa.Integer(), nullable=True)
        )
        batch_op.create_foreign_key(
            "teams_organization_id_fkey",
            "organizations",
            ["organization_id"],
            ["id"],
        )
    op.create_index(TEAM_ORGANIZATION_INDEX, "teams", ["organization_id"])


def downgrade() -> None:
    bind = op.get_bind()
    organization_count = bind.execute(
        sa.text("SELECT count(*) FROM organizations")
    ).scalar_one()
    membership_count = bind.execute(
        sa.text("SELECT count(*) FROM organization_memberships")
    ).scalar_one()
    assigned_team_count = bind.execute(
        sa.text("SELECT count(*) FROM teams WHERE organization_id IS NOT NULL")
    ).scalar_one()
    if organization_count or membership_count or assigned_team_count:
        raise RuntimeError(
            "Cannot downgrade organization schema while organization, membership, "
            "or team organization data exists. No schema changes were made."
        )

    op.drop_index(TEAM_ORGANIZATION_INDEX, table_name="teams")
    with op.batch_alter_table("teams") as batch_op:
        batch_op.drop_constraint("teams_organization_id_fkey", type_="foreignkey")
        batch_op.drop_column("organization_id")
    op.drop_index(
        ORGANIZATION_MEMBERSHIP_INDEX,
        table_name="organization_memberships",
    )
    op.drop_table("organization_memberships")
    op.drop_index("ix_organizations_status", table_name="organizations")
    op.drop_table("organizations")
