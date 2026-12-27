"""Add organization roles, team staff scope, audit, and UTC membership windows.

Revision ID: m2b1_001
Revises: m2a2_001
"""
from datetime import datetime, time, timezone
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

revision: str = "m2b1_001"
down_revision: Union[str, None] = "m2a2_001"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

ROLE_ACTIVE_INDEX = "uq_organization_membership_roles_active_role"
OWNER_ACTIVE_INDEX = "uq_organization_membership_roles_active_owner"
STAFF_ACTIVE_INDEX = "uq_team_staff_assignments_active_membership_team"
AUDIT_TRIGGER = "authorization_audit_events_reject_mutation"
AUDIT_FUNCTION = "reject_authorization_audit_event_mutation"


def _convert_legacy_membership_dates(bind) -> None:
    membership_table = sa.table(
        "organization_memberships",
        sa.column("id", sa.Integer()),
        sa.column("effective_start_date", sa.Date()),
        sa.column("effective_end_date", sa.Date()),
        sa.column("effective_start_at", sa.DateTime(timezone=True)),
        sa.column("effective_end_at", sa.DateTime(timezone=True)),
    )
    rows = bind.execute(
        sa.select(
            membership_table.c.id,
            membership_table.c.effective_start_date,
            membership_table.c.effective_end_date,
        )
    ).all()
    updates = []
    for row in rows:
        start_at = (
            datetime.combine(row.effective_start_date, time.min, tzinfo=timezone.utc)
            if row.effective_start_date is not None
            else None
        )
        end_at = (
            datetime.combine(row.effective_end_date, time.max, tzinfo=timezone.utc)
            if row.effective_end_date is not None
            else None
        )
        updates.append(
            {
                "row_id": row.id,
                "effective_start_at": start_at,
                "effective_end_at": end_at,
            }
        )
    if updates:
        bind.execute(
            sa.update(membership_table)
            .where(membership_table.c.id == sa.bindparam("row_id"))
            .values(
                effective_start_at=sa.bindparam("effective_start_at"),
                effective_end_at=sa.bindparam("effective_end_at"),
            ),
            updates,
        )


def upgrade() -> None:
    bind = op.get_bind()
    op.add_column(
        "organization_memberships",
        sa.Column("effective_start_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "organization_memberships",
        sa.Column("effective_end_at", sa.DateTime(timezone=True), nullable=True),
    )
    _convert_legacy_membership_dates(bind)

    with op.batch_alter_table("organization_memberships") as batch_op:
        batch_op.create_check_constraint(
            "ck_organization_memberships_effective_timestamps",
            "effective_end_at IS NULL OR effective_start_at IS NULL "
            "OR effective_end_at >= effective_start_at",
        )
        batch_op.create_unique_constraint(
            "uq_organization_memberships_organization_id_id",
            ["organization_id", "id"],
        )

    with op.batch_alter_table("teams") as batch_op:
        batch_op.create_unique_constraint(
            "uq_teams_organization_id_id",
            ["organization_id", "id"],
        )

    op.create_table(
        "organization_membership_roles",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("organization_id", sa.Integer(), nullable=False),
        sa.Column("organization_membership_id", sa.Integer(), nullable=False),
        sa.Column("role", sa.String(length=30), nullable=False),
        sa.Column(
            "status",
            sa.String(length=20),
            server_default=sa.text("'active'"),
            nullable=False,
        ),
        sa.Column("effective_start_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("effective_end_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "granted_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("granted_by_user_id", sa.Integer(), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_by_user_id", sa.Integer(), nullable=True),
        sa.Column("revocation_reason", sa.String(length=500), nullable=True),
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "role IN ('owner', 'administrator', 'coach', 'assistant_coach', "
            "'athlete', 'read_only_staff')",
            name="ck_organization_membership_roles_role",
        ),
        sa.CheckConstraint(
            "status IN ('active', 'revoked', 'ended')",
            name="ck_organization_membership_roles_status",
        ),
        sa.CheckConstraint(
            "effective_end_at IS NULL OR effective_start_at IS NULL "
            "OR effective_end_at >= effective_start_at",
            name="ck_organization_membership_roles_effective_timestamps",
        ),
        sa.CheckConstraint(
            "role <> 'owner' OR status <> 'active' OR effective_end_at IS NULL",
            name="ck_organization_membership_roles_owner_no_expiry",
        ),
        sa.CheckConstraint(
            "(status = 'active' AND revoked_at IS NULL AND ended_at IS NULL) "
            "OR (status = 'revoked' AND revoked_at IS NOT NULL AND ended_at IS NULL) "
            "OR (status = 'ended' AND ended_at IS NOT NULL AND revoked_at IS NULL)",
            name="ck_organization_membership_roles_lifecycle",
        ),
        sa.CheckConstraint(
            "revoked_at IS NULL OR revoked_at >= granted_at",
            name="ck_organization_membership_roles_revoked_after_grant",
        ),
        sa.CheckConstraint(
            "ended_at IS NULL OR ended_at >= granted_at",
            name="ck_organization_membership_roles_ended_after_grant",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "organization_membership_id"],
            ["organization_memberships.organization_id", "organization_memberships.id"],
            name="organization_membership_roles_membership_org_fkey",
        ),
        sa.ForeignKeyConstraint(
            ["granted_by_user_id"],
            ["users.id"],
            name="organization_membership_roles_granted_by_user_id_fkey",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["revoked_by_user_id"],
            ["users.id"],
            name="organization_membership_roles_revoked_by_user_id_fkey",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="organization_membership_roles_pkey"),
        sa.UniqueConstraint(
            "organization_id",
            "id",
            name="uq_organization_membership_roles_organization_id_id",
        ),
    )
    op.create_index(
        ROLE_ACTIVE_INDEX,
        "organization_membership_roles",
        ["organization_membership_id", "role"],
        unique=True,
        postgresql_where=sa.text("status = 'active'"),
        sqlite_where=sa.text("status = 'active'"),
    )
    op.create_index(
        OWNER_ACTIVE_INDEX,
        "organization_membership_roles",
        ["organization_id"],
        unique=True,
        postgresql_where=sa.text("role = 'owner' AND status = 'active'"),
        sqlite_where=sa.text("role = 'owner' AND status = 'active'"),
    )

    op.create_table(
        "team_staff_assignments",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("organization_id", sa.Integer(), nullable=False),
        sa.Column("organization_membership_id", sa.Integer(), nullable=False),
        sa.Column("team_id", sa.Integer(), nullable=False),
        sa.Column(
            "status",
            sa.String(length=20),
            server_default=sa.text("'pending'"),
            nullable=False,
        ),
        sa.Column("effective_start_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("effective_end_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "can_view_private_coach_notes",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        sa.Column(
            "can_verify_performance_records",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
        sa.Column("assigned_by_user_id", sa.Integer(), nullable=True),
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
        sa.Column("ended_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("ended_by_user_id", sa.Integer(), nullable=True),
        sa.CheckConstraint(
            "status IN ('pending', 'active', 'suspended', 'ended')",
            name="ck_team_staff_assignments_status",
        ),
        sa.CheckConstraint(
            "effective_end_at IS NULL OR effective_start_at IS NULL "
            "OR effective_end_at >= effective_start_at",
            name="ck_team_staff_assignments_effective_timestamps",
        ),
        sa.CheckConstraint(
            "updated_at >= created_at",
            name="ck_team_staff_assignments_updated_after_created",
        ),
        sa.CheckConstraint(
            "(status = 'ended' AND ended_at IS NOT NULL) "
            "OR (status <> 'ended' AND ended_at IS NULL)",
            name="ck_team_staff_assignments_ended_lifecycle",
        ),
        sa.CheckConstraint(
            "ended_at IS NULL OR ended_at >= created_at",
            name="ck_team_staff_assignments_ended_after_created",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "organization_membership_id"],
            ["organization_memberships.organization_id", "organization_memberships.id"],
            name="team_staff_assignments_membership_org_fkey",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "team_id"],
            ["teams.organization_id", "teams.id"],
            name="team_staff_assignments_team_org_fkey",
        ),
        sa.ForeignKeyConstraint(
            ["assigned_by_user_id"],
            ["users.id"],
            name="team_staff_assignments_assigned_by_user_id_fkey",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["ended_by_user_id"],
            ["users.id"],
            name="team_staff_assignments_ended_by_user_id_fkey",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="team_staff_assignments_pkey"),
        sa.UniqueConstraint(
            "organization_id",
            "id",
            name="uq_team_staff_assignments_organization_id_id",
        ),
    )
    op.create_index(
        STAFF_ACTIVE_INDEX,
        "team_staff_assignments",
        ["organization_membership_id", "team_id"],
        unique=True,
        postgresql_where=sa.text("status = 'active'"),
        sqlite_where=sa.text("status = 'active'"),
    )
    op.create_index(
        "ix_team_staff_assignments_org_team",
        "team_staff_assignments",
        ["organization_id", "team_id"],
    )
    op.create_index(
        "ix_team_staff_assignments_membership_status",
        "team_staff_assignments",
        ["organization_membership_id", "status"],
    )

    op.create_table(
        "authorization_audit_events",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("organization_id", sa.Integer(), nullable=False),
        sa.Column("actor_user_id", sa.Integer(), nullable=True),
        sa.Column("event_type", sa.String(length=80), nullable=False),
        sa.Column("target_user_id", sa.Integer(), nullable=True),
        sa.Column("target_membership_id", sa.Integer(), nullable=True),
        sa.Column("target_team_id", sa.Integer(), nullable=True),
        sa.Column("resource_type", sa.String(length=80), nullable=True),
        sa.Column("resource_id", sa.String(length=100), nullable=True),
        sa.Column("request_id", sa.String(length=100), nullable=True),
        sa.Column("reason", sa.String(length=500), nullable=True),
        sa.Column("before_data", sa.JSON(), nullable=True),
        sa.Column("after_data", sa.JSON(), nullable=True),
        sa.Column(
            "occurred_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "length(event_type) > 0",
            name="ck_authorization_audit_events_event_type_nonempty",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id"],
            ["organizations.id"],
            name="authorization_audit_events_organization_id_fkey",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["actor_user_id"],
            ["users.id"],
            name="authorization_audit_events_actor_user_id_fkey",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["target_user_id"],
            ["users.id"],
            name="authorization_audit_events_target_user_id_fkey",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "target_membership_id"],
            ["organization_memberships.organization_id", "organization_memberships.id"],
            name="authorization_audit_events_target_membership_org_fkey",
            ondelete="RESTRICT",
        ),
        sa.ForeignKeyConstraint(
            ["organization_id", "target_team_id"],
            ["teams.organization_id", "teams.id"],
            name="authorization_audit_events_target_team_org_fkey",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint("id", name="authorization_audit_events_pkey"),
    )
    op.create_index(
        "ix_authorization_audit_events_org_time",
        "authorization_audit_events",
        ["organization_id", "occurred_at"],
    )
    op.create_index(
        "ix_authorization_audit_events_actor_time",
        "authorization_audit_events",
        ["actor_user_id", "occurred_at"],
    )
    op.create_index(
        "ix_authorization_audit_events_target",
        "authorization_audit_events",
        ["target_membership_id", "target_team_id"],
    )
    _create_audit_immutability_protection(bind.dialect.name)


def _create_audit_immutability_protection(dialect: str) -> None:
    if dialect == "postgresql":
        op.execute(
            f"CREATE FUNCTION {AUDIT_FUNCTION}() RETURNS trigger "
            "LANGUAGE plpgsql AS $$ BEGIN "
            "RAISE EXCEPTION 'authorization_audit_events is append-only' "
            "USING ERRCODE = '55000'; END; $$"
        )
        op.execute(
            f"CREATE TRIGGER {AUDIT_TRIGGER} BEFORE UPDATE OR DELETE "
            "ON authorization_audit_events FOR EACH ROW "
            f"EXECUTE FUNCTION {AUDIT_FUNCTION}()"
        )
        op.execute(
            f"CREATE TRIGGER {AUDIT_TRIGGER}_truncate BEFORE TRUNCATE "
            "ON authorization_audit_events FOR EACH STATEMENT "
            f"EXECUTE FUNCTION {AUDIT_FUNCTION}()"
        )
        op.execute(
            "REVOKE UPDATE, DELETE, TRUNCATE ON TABLE authorization_audit_events "
            "FROM PUBLIC"
        )
    elif dialect == "sqlite":
        op.execute(
            f"CREATE TRIGGER {AUDIT_TRIGGER}_update BEFORE UPDATE "
            "ON authorization_audit_events BEGIN "
            "SELECT RAISE(ABORT, 'authorization_audit_events is append-only'); END"
        )
        op.execute(
            f"CREATE TRIGGER {AUDIT_TRIGGER}_delete BEFORE DELETE "
            "ON authorization_audit_events BEGIN "
            "SELECT RAISE(ABORT, 'authorization_audit_events is append-only'); END"
        )
    else:
        raise RuntimeError(
            f"Unsupported database dialect for audit protection: {dialect}"
        )


def downgrade() -> None:
    bind = op.get_bind()
    protected_row_counts = {
        table: bind.execute(sa.text(f"SELECT count(*) FROM {table}")).scalar_one()
        for table in (
            "organization_membership_roles",
            "team_staff_assignments",
            "authorization_audit_events",
        )
    }
    if any(protected_row_counts.values()):
        raise RuntimeError(
            "Cannot downgrade authorization foundation while role, staff assignment, "
            "or audit data exists. No schema changes were made."
        )

    membership_table = sa.table(
        "organization_memberships",
        sa.column("id", sa.Integer()),
        sa.column("effective_start_date", sa.Date()),
        sa.column("effective_end_date", sa.Date()),
        sa.column("effective_start_at", sa.DateTime(timezone=True)),
        sa.column("effective_end_at", sa.DateTime(timezone=True)),
    )
    rows = bind.execute(sa.select(membership_table)).all()
    for row in rows:
        expected_start = (
            datetime.combine(row.effective_start_date, time.min, tzinfo=timezone.utc)
            if row.effective_start_date is not None
            else None
        )
        expected_end = (
            datetime.combine(row.effective_end_date, time.max, tzinfo=timezone.utc)
            if row.effective_end_date is not None
            else None
        )
        if not _same_utc_instant(row.effective_start_at, expected_start) or not _same_utc_instant(
            row.effective_end_at, expected_end
        ):
            raise RuntimeError(
                "Cannot downgrade authorization foundation after UTC membership "
                "boundaries have been changed. No schema changes were made."
            )

    if bind.dialect.name == "postgresql":
        op.execute(
            "DROP TRIGGER authorization_audit_events_reject_mutation "
            "ON authorization_audit_events"
        )
        op.execute(
            "DROP TRIGGER authorization_audit_events_reject_mutation_truncate "
            "ON authorization_audit_events"
        )
        op.execute("DROP FUNCTION reject_authorization_audit_event_mutation()")
    elif bind.dialect.name == "sqlite":
        op.execute(f"DROP TRIGGER {AUDIT_TRIGGER}_update")
        op.execute(f"DROP TRIGGER {AUDIT_TRIGGER}_delete")

    op.drop_index("ix_authorization_audit_events_target", table_name="authorization_audit_events")
    op.drop_index("ix_authorization_audit_events_actor_time", table_name="authorization_audit_events")
    op.drop_index("ix_authorization_audit_events_org_time", table_name="authorization_audit_events")
    op.drop_table("authorization_audit_events")
    op.drop_index("ix_team_staff_assignments_membership_status", table_name="team_staff_assignments")
    op.drop_index("ix_team_staff_assignments_org_team", table_name="team_staff_assignments")
    op.drop_index(STAFF_ACTIVE_INDEX, table_name="team_staff_assignments")
    op.drop_table("team_staff_assignments")
    op.drop_index(OWNER_ACTIVE_INDEX, table_name="organization_membership_roles")
    op.drop_index(ROLE_ACTIVE_INDEX, table_name="organization_membership_roles")
    op.drop_table("organization_membership_roles")
    with op.batch_alter_table("teams") as batch_op:
        batch_op.drop_constraint("uq_teams_organization_id_id", type_="unique")
    with op.batch_alter_table("organization_memberships") as batch_op:
        batch_op.drop_constraint(
            "uq_organization_memberships_organization_id_id", type_="unique"
        )
        batch_op.drop_constraint(
            "ck_organization_memberships_effective_timestamps", type_="check"
        )
        batch_op.drop_column("effective_end_at")
        batch_op.drop_column("effective_start_at")


def _same_utc_instant(actual, expected) -> bool:
    if actual is None or expected is None:
        return actual is None and expected is None
    if actual.tzinfo is None:
        actual = actual.replace(tzinfo=timezone.utc)
    return actual.astimezone(timezone.utc) == expected
