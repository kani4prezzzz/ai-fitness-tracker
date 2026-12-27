import re
from sqlalchemy import (
    String,
    Integer,
    Float,
    ForeignKey,
    DateTime,
    Date,
    CheckConstraint,
    UniqueConstraint,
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

    user: Mapped["User"] = relationship(
        back_populates="organization_memberships"
    )
    organization: Mapped["Organization"] = relationship(
        back_populates="memberships"
    )

class Team(Base):
    __tablename__ = "teams"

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
