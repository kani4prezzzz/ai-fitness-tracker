import re
from sqlalchemy import (
    String,
    Integer,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    DateTime,
    Date,
    JSON,
    CheckConstraint,
    Index,
    UniqueConstraint,
    event as sqlalchemy_event,
    text,
)
from datetime import date, datetime, timezone 
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates

from database import Base

class Workout(Base):
    __tablename__ = "workouts"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)
    exercise: Mapped[str] = mapped_column(String(100))
    sets: Mapped[int] = mapped_column(Integer)
    reps: Mapped[int] = mapped_column(Integer)
    weight: Mapped[float] = mapped_column(Float)

    workout_date: Mapped[date] = mapped_column(
    Date,
    default=lambda: datetime.now(timezone.utc).date(),
    nullable=False
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        server_default=text("now()"),
        nullable=False
    )

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id"), 
        nullable=False
    )
    user: Mapped["User"] = relationship(
        back_populates="workouts"
    )

class User(Base):
    __tablename__ = "users"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    username: Mapped[str] = mapped_column(
        String(50), 
        unique=True, 
        nullable=False
    )

    role: Mapped[str] = mapped_column(
        String(20),
        default="athlete",
        server_default=text("'athlete'"),
        nullable=False
    )

    password_hash: Mapped[str] = mapped_column(
        String(255),
        nullable=False
    )

    weekly_goal: Mapped[int] = mapped_column(
    Integer,
    default=4,
    server_default=text("4"),
    nullable=False
    )

    workouts: Mapped[list["Workout"]] = relationship(
        back_populates="user"
    )

    teams: Mapped[list["Team"]] = relationship(
        back_populates="coach"
    )
    organization_memberships: Mapped[list["OrganizationMembership"]] = relationship(
        back_populates="user"
    )


class Organization(Base):
    __tablename__ = "organizations"

    __table_args__ = (
        UniqueConstraint("slug", name="uq_organizations_slug"),
        CheckConstraint(
            "status IN ('setup_pending', 'active')",
            name="ck_organizations_status",
        ),
        CheckConstraint(
            "slug ~ '^[a-z0-9]+(-[a-z0-9]+)*$'",
            name="ck_organizations_slug_format",
        ).ddl_if(dialect="postgresql"),
        CheckConstraint(
            "length(slug) > 0 "
            "AND slug NOT GLOB '*[^a-z0-9-]*' "
            "AND slug GLOB '[a-z0-9]*' "
            "AND slug GLOB '*[a-z0-9]' "
            "AND instr(slug, '--') = 0",
            name="ck_organizations_slug_format",
        ).ddl_if(dialect="sqlite"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    slug: Mapped[str] = mapped_column(String(80), nullable=False)
    status: Mapped[str] = mapped_column(
        String(20),
        default="setup_pending",
        server_default=text("'setup_pending'"),
        nullable=False,
        index=True,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        server_default=text("now()"),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        server_default=text("now()"),
        onupdate=lambda: datetime.now(timezone.utc),
        nullable=False,
    )

    memberships: Mapped[list["OrganizationMembership"]] = relationship(
        back_populates="organization"
    )
    teams: Mapped[list["Team"]] = relationship(
        back_populates="organization"
    )

    @validates("slug")
    def validate_slug(self, _key: str, value: str) -> str:
        if not isinstance(value, str) or re.fullmatch(
            r"[a-z0-9]+(?:-[a-z0-9]+)*", value
        ) is None:
            raise ValueError(
                "Organization slug must contain lowercase letters, numbers, "
                "and single hyphens between alphanumeric segments."
            )
        return value


class OrganizationMembership(Base):
    __tablename__ = "organization_memberships"

    __table_args__ = (
        UniqueConstraint(
            "user_id",
            "organization_id",
            name="uq_organization_memberships_user_organization",
        ),
        CheckConstraint(
            "status IN ('pending', 'active', 'suspended', 'ended')",
            name="ck_organization_memberships_status",
        ),
        CheckConstraint(
            "effective_end_date IS NULL OR effective_start_date IS NULL "
            "OR effective_end_date >= effective_start_date",
            name="ck_organization_memberships_effective_dates",
        ),
        CheckConstraint(
            "effective_end_at IS NULL OR effective_start_at IS NULL "
            "OR effective_end_at >= effective_start_at",
            name="ck_organization_memberships_effective_timestamps",
        ),
        UniqueConstraint(
            "organization_id",
            "id",
            name="uq_organization_memberships_organization_id_id",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id"),
        nullable=False,
    )
    organization_id: Mapped[int] = mapped_column(
        ForeignKey("organizations.id"),
        nullable=False,
        index=True,
    )
    status: Mapped[str] = mapped_column(
        String(20),
        default="pending",
        server_default=text("'pending'"),
        nullable=False,
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        server_default=text("now()"),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        server_default=text("now()"),
        onupdate=lambda: datetime.now(timezone.utc),
        nullable=False,
    )
    effective_start_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    effective_end_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    effective_start_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    effective_end_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    user: Mapped["User"] = relationship(
        back_populates="organization_memberships"
    )
    organization: Mapped["Organization"] = relationship(
        back_populates="memberships"
    )
    role_grants: Mapped[list["OrganizationMembershipRole"]] = relationship(
        back_populates="membership"
    )
    staff_assignments: Mapped[list["TeamStaffAssignment"]] = relationship(
        back_populates="membership",
        foreign_keys="[TeamStaffAssignment.organization_id, "
        "TeamStaffAssignment.organization_membership_id]",
        viewonly=True,
    )

class Team(Base):
    __tablename__ = "teams"

    __table_args__ = (
        UniqueConstraint(
            "organization_id",
            "id",
            name="uq_teams_organization_id_id",
        ),
    )

    # The PostgreSQL primary-key index already serves id lookups.
    id: Mapped[int] = mapped_column(primary_key=True)

    name: Mapped[str] = mapped_column(String(100), nullable=False)

    invite_code: Mapped[str] = mapped_column(
        String(20),
        unique=True,
        nullable=False
    )
    coach_id: Mapped[int] = mapped_column(
        ForeignKey("users.id"),
        nullable=False
    )
    organization_id: Mapped[int | None] = mapped_column(
        ForeignKey("organizations.id"),
        nullable=True,
        index=True,
    )
    coach: Mapped["User"] = relationship(
        back_populates="teams"
    )
    organization: Mapped["Organization | None"] = relationship(
        back_populates="teams"
    )
    staff_assignments: Mapped[list["TeamStaffAssignment"]] = relationship(
        back_populates="team",
        foreign_keys="[TeamStaffAssignment.organization_id, "
        "TeamStaffAssignment.team_id]",
        viewonly=True,
    )


class OrganizationMembershipRole(Base):
    __tablename__ = "organization_membership_roles"

    __table_args__ = (
        CheckConstraint(
            "role IN ('owner', 'administrator', 'coach', 'assistant_coach', "
            "'athlete', 'read_only_staff')",
            name="ck_organization_membership_roles_role",
        ),
        CheckConstraint(
            "status IN ('active', 'revoked', 'ended')",
            name="ck_organization_membership_roles_status",
        ),
        CheckConstraint(
            "effective_end_at IS NULL OR effective_start_at IS NULL "
            "OR effective_end_at >= effective_start_at",
            name="ck_organization_membership_roles_effective_timestamps",
        ),
        CheckConstraint(
            "role <> 'owner' OR status <> 'active' OR effective_end_at IS NULL",
            name="ck_organization_membership_roles_owner_no_expiry",
        ),
        CheckConstraint(
            "(status = 'active' AND revoked_at IS NULL AND ended_at IS NULL) "
            "OR (status = 'revoked' AND revoked_at IS NOT NULL AND ended_at IS NULL) "
            "OR (status = 'ended' AND ended_at IS NOT NULL AND revoked_at IS NULL)",
            name="ck_organization_membership_roles_lifecycle",
        ),
        CheckConstraint(
            "revoked_at IS NULL OR revoked_at >= granted_at",
            name="ck_organization_membership_roles_revoked_after_grant",
        ),
        CheckConstraint(
            "ended_at IS NULL OR ended_at >= granted_at",
            name="ck_organization_membership_roles_ended_after_grant",
        ),
        ForeignKeyConstraint(
            ["organization_id", "organization_membership_id"],
            ["organization_memberships.organization_id", "organization_memberships.id"],
            name="organization_membership_roles_membership_org_fkey",
        ),
        UniqueConstraint(
            "organization_id",
            "id",
            name="uq_organization_membership_roles_organization_id_id",
        ),
        Index(
            "uq_organization_membership_roles_active_role",
            "organization_membership_id",
            "role",
            unique=True,
            sqlite_where=text("status = 'active'"),
            postgresql_where=text("status = 'active'"),
        ),
        Index(
            "uq_organization_membership_roles_active_owner",
            "organization_id",
            unique=True,
            sqlite_where=text("role = 'owner' AND status = 'active'"),
            postgresql_where=text("role = 'owner' AND status = 'active'"),
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    organization_id: Mapped[int] = mapped_column(Integer, nullable=False)
    organization_membership_id: Mapped[int] = mapped_column(Integer, nullable=False)
    role: Mapped[str] = mapped_column(String(30), nullable=False)
    status: Mapped[str] = mapped_column(
        String(20), default="active", server_default=text("'active'"), nullable=False
    )
    effective_start_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    effective_end_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    granted_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        server_default=text("now()"),
        nullable=False,
    )
    granted_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=True
    )
    revoked_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    revoked_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=True
    )
    revocation_reason: Mapped[str | None] = mapped_column(String(500), nullable=True)
    ended_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )

    membership: Mapped["OrganizationMembership"] = relationship(
        back_populates="role_grants"
    )


class TeamStaffAssignment(Base):
    __tablename__ = "team_staff_assignments"

    __table_args__ = (
        CheckConstraint(
            "status IN ('pending', 'active', 'suspended', 'ended')",
            name="ck_team_staff_assignments_status",
        ),
        CheckConstraint(
            "effective_end_at IS NULL OR effective_start_at IS NULL "
            "OR effective_end_at >= effective_start_at",
            name="ck_team_staff_assignments_effective_timestamps",
        ),
        CheckConstraint(
            "updated_at >= created_at",
            name="ck_team_staff_assignments_updated_after_created",
        ),
        CheckConstraint(
            "(status = 'ended' AND ended_at IS NOT NULL) "
            "OR (status <> 'ended' AND ended_at IS NULL)",
            name="ck_team_staff_assignments_ended_lifecycle",
        ),
        CheckConstraint(
            "ended_at IS NULL OR ended_at >= created_at",
            name="ck_team_staff_assignments_ended_after_created",
        ),
        ForeignKeyConstraint(
            ["organization_id", "organization_membership_id"],
            ["organization_memberships.organization_id", "organization_memberships.id"],
            name="team_staff_assignments_membership_org_fkey",
        ),
        ForeignKeyConstraint(
            ["organization_id", "team_id"],
            ["teams.organization_id", "teams.id"],
            name="team_staff_assignments_team_org_fkey",
        ),
        UniqueConstraint(
            "organization_id",
            "id",
            name="uq_team_staff_assignments_organization_id_id",
        ),
        Index(
            "uq_team_staff_assignments_active_membership_team",
            "organization_membership_id",
            "team_id",
            unique=True,
            sqlite_where=text("status = 'active'"),
            postgresql_where=text("status = 'active'"),
        ),
        Index("ix_team_staff_assignments_org_team", "organization_id", "team_id"),
        Index(
            "ix_team_staff_assignments_membership_status",
            "organization_membership_id",
            "status",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    organization_id: Mapped[int] = mapped_column(Integer, nullable=False)
    organization_membership_id: Mapped[int] = mapped_column(Integer, nullable=False)
    team_id: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(
        String(20), default="pending", server_default=text("'pending'"), nullable=False
    )
    effective_start_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    effective_end_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True
    )
    can_view_private_coach_notes: Mapped[bool] = mapped_column(
        default=False, server_default=text("false"), nullable=False
    )
    can_verify_performance_records: Mapped[bool] = mapped_column(
        default=False, server_default=text("false"), nullable=False
    )
    assigned_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        server_default=text("now()"),
        nullable=False,
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        server_default=text("now()"),
        onupdate=lambda: datetime.now(timezone.utc),
        nullable=False,
    )
    ended_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    ended_by_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=True
    )

    membership: Mapped["OrganizationMembership"] = relationship(
        back_populates="staff_assignments",
        foreign_keys=[organization_id, organization_membership_id],
        viewonly=True,
    )
    team: Mapped["Team"] = relationship(
        back_populates="staff_assignments",
        foreign_keys=[organization_id, team_id],
        viewonly=True,
    )


class AuthorizationAuditEvent(Base):
    __tablename__ = "authorization_audit_events"

    __table_args__ = (
        CheckConstraint(
            "length(event_type) > 0",
            name="ck_authorization_audit_events_event_type_nonempty",
        ),
        ForeignKeyConstraint(
            ["organization_id", "target_membership_id"],
            ["organization_memberships.organization_id", "organization_memberships.id"],
            name="authorization_audit_events_target_membership_org_fkey",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["organization_id", "target_team_id"],
            ["teams.organization_id", "teams.id"],
            name="authorization_audit_events_target_team_org_fkey",
            ondelete="RESTRICT",
        ),
        Index(
            "ix_authorization_audit_events_org_time",
            "organization_id",
            "occurred_at",
        ),
        Index(
            "ix_authorization_audit_events_actor_time",
            "actor_user_id",
            "occurred_at",
        ),
        Index(
            "ix_authorization_audit_events_target",
            "target_membership_id",
            "target_team_id",
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    organization_id: Mapped[int] = mapped_column(
        ForeignKey("organizations.id", ondelete="RESTRICT"), nullable=False
    )
    actor_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=True
    )
    event_type: Mapped[str] = mapped_column(String(80), nullable=False)
    target_user_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="RESTRICT"), nullable=True
    )
    target_membership_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    target_team_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    resource_type: Mapped[str | None] = mapped_column(String(80), nullable=True)
    resource_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    request_id: Mapped[str | None] = mapped_column(String(100), nullable=True)
    reason: Mapped[str | None] = mapped_column(String(500), nullable=True)
    before_data: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    after_data: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        server_default=text("now()"),
        nullable=False,
    )

    organization: Mapped["Organization"] = relationship()


@sqlalchemy_event.listens_for(AuthorizationAuditEvent, "before_update")
def _reject_authorization_audit_event_update(_mapper, _connection, _target):
    raise ValueError("Authorization audit events are append-only.")


@sqlalchemy_event.listens_for(AuthorizationAuditEvent, "before_delete")
def _reject_authorization_audit_event_delete(_mapper, _connection, _target):
    raise ValueError("Authorization audit events are append-only.")

class TeamMember(Base):
    __tablename__ = "team_members"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id"),
        nullable=False
    )

    team_id: Mapped[int] = mapped_column(
        ForeignKey("teams.id"),
        nullable=False
    )

    __table_args__ = (
        UniqueConstraint("user_id", "team_id"),
    )

class TeamWorkout(Base):
    __tablename__ = "team_workouts"

    id: Mapped[int] = mapped_column(primary_key=True, index=True)

    team_id: Mapped[int] = mapped_column(
        ForeignKey("teams.id"),
        nullable=False
    )

    assigned_athlete_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id"),
        nullable=True,
        index=True
    )

    exercise: Mapped[str] = mapped_column(
        String(100),
        nullable=False
    )

    sets: Mapped[int] = mapped_column(
        Integer,
        nullable=False
    )

    reps: Mapped[int] = mapped_column(
        Integer,
        nullable=False
    )

    target_weight: Mapped[float | None] = mapped_column(
        Float,
        nullable=True
    )

    scheduled_date: Mapped[date] = mapped_column(
        Date,
        nullable=False
    )   

    notes: Mapped[str | None] = mapped_column(
        String(500),
        nullable=True
    )

    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        server_default=text("now()"),
        nullable=False
    )

class WorkoutCompletion(Base):
    __tablename__ = "workout_completions"

    __table_args__ = (
        UniqueConstraint(
            "team_workout_id",
            "user_id",
            name="uq_workout_completions_team_workout_user"
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True, index=True)

    team_workout_id: Mapped[int] = mapped_column(
        ForeignKey("team_workouts.id"),
        nullable=False
    )

    user_id: Mapped[int] = mapped_column(
        ForeignKey("users.id"),
        nullable=False
    )

    completed_sets: Mapped[int] = mapped_column(
        Integer,
        nullable=False
    )

    completed_reps: Mapped[int] = mapped_column(
        Integer,
        nullable=False
    )

    actual_weight: Mapped[float | None] = mapped_column(
        Float,
        nullable=True
    )

    completed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=lambda: datetime.now(timezone.utc),
        server_default=text("now()"),
        nullable=False
    )
