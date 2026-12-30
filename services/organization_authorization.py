"""Organization-scoped authorization decisions for service callers."""

from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from types import MappingProxyType
from typing import Mapping

from sqlalchemy import select
from sqlalchemy.orm import Session

import models


class AuthorizationDenied(PermissionError):
    """Raised when a user does not have the requested organization access."""


class Capability(str, Enum):
    ORGANIZATION_SETTINGS_MANAGE = "organization.settings.manage"
    ORGANIZATION_MEMBERSHIPS_MANAGE = "organization.memberships.manage"
    ORGANIZATION_ROLES_MANAGE_STANDARD = "organization.roles.manage_standard"
    ORGANIZATION_ROLES_MANAGE_ELEVATED = "organization.roles.manage_elevated"
    ORGANIZATION_OWNER_TRANSFER = "organization.owner.transfer"
    TEAM_STAFF_MANAGE = "team.staff.manage"
    TEAM_ROSTER_VIEW = "team.roster.view"
    TEAM_ROSTER_APPROVED_VIEW = "team.roster.approved.view"
    ATHLETE_PROFILE_VIEW = "athlete.profile.view"
    ATHLETE_PROFILE_APPROVED_VIEW = "athlete.profile.approved.view"
    ATHLETE_PROFILE_SELF_VIEW = "athlete.profile.self.view"
    WORKOUT_SCHEDULE_VIEW = "workout.schedule.view"
    WORKOUT_SCHEDULE_APPROVED_VIEW = "workout.schedule.approved.view"
    WORKOUT_ASSIGNED_VIEW = "workout.assigned.view"
    WORKOUT_PROGRAM = "workout.program"
    COMPLETION_SUMMARY_VIEW = "completion.summary.view"
    COMPLETION_DETAILS_VIEW = "completion.details.view"
    COMPLETION_SELF_CREATE = "completion.self.create"
    COMPLETION_SELF_VIEW = "completion.self.view"
    PERFORMANCE_VIEW = "performance.view"
    PERFORMANCE_APPROVED_VIEW = "performance.approved.view"
    PERFORMANCE_SELF_VIEW = "performance.self.view"
    PERFORMANCE_RECORD_CREATE = "performance.record.create"
    PERFORMANCE_RECORD_VERIFY = "performance.record.verify"
    COACH_NOTES_PRIVATE_VIEW = "coach_notes.private.view"
    ANALYTICS_VIEW = "analytics.view"
    AUDIT_VIEW = "audit.view"


ROLE_CAPABILITIES: Mapping[str, frozenset[Capability]] = MappingProxyType(
    {
        "owner": frozenset(
            {
                Capability.ORGANIZATION_SETTINGS_MANAGE,
                Capability.ORGANIZATION_MEMBERSHIPS_MANAGE,
                Capability.ORGANIZATION_ROLES_MANAGE_STANDARD,
                Capability.ORGANIZATION_ROLES_MANAGE_ELEVATED,
                Capability.ORGANIZATION_OWNER_TRANSFER,
                Capability.TEAM_STAFF_MANAGE,
                Capability.COMPLETION_SUMMARY_VIEW,
                Capability.ANALYTICS_VIEW,
                Capability.AUDIT_VIEW,
            }
        ),
        "administrator": frozenset(
            {
                Capability.ORGANIZATION_SETTINGS_MANAGE,
                Capability.ORGANIZATION_MEMBERSHIPS_MANAGE,
                Capability.ORGANIZATION_ROLES_MANAGE_STANDARD,
                Capability.TEAM_STAFF_MANAGE,
                Capability.COMPLETION_SUMMARY_VIEW,
                Capability.ANALYTICS_VIEW,
                Capability.AUDIT_VIEW,
            }
        ),
        "coach": frozenset(
            {
                Capability.TEAM_ROSTER_VIEW,
                Capability.ATHLETE_PROFILE_VIEW,
                Capability.WORKOUT_SCHEDULE_VIEW,
                Capability.WORKOUT_PROGRAM,
                Capability.COMPLETION_SUMMARY_VIEW,
                Capability.COMPLETION_DETAILS_VIEW,
                Capability.PERFORMANCE_VIEW,
                Capability.PERFORMANCE_RECORD_CREATE,
                Capability.PERFORMANCE_RECORD_VERIFY,
                Capability.ANALYTICS_VIEW,
            }
        ),
        "assistant_coach": frozenset(
            {
                Capability.TEAM_ROSTER_VIEW,
                Capability.ATHLETE_PROFILE_VIEW,
                Capability.WORKOUT_SCHEDULE_VIEW,
                Capability.WORKOUT_PROGRAM,
                Capability.COMPLETION_SUMMARY_VIEW,
                Capability.COMPLETION_DETAILS_VIEW,
                Capability.PERFORMANCE_VIEW,
                Capability.PERFORMANCE_RECORD_CREATE,
                Capability.ANALYTICS_VIEW,
            }
        ),
        "athlete": frozenset(
            {
                Capability.ATHLETE_PROFILE_SELF_VIEW,
                Capability.WORKOUT_ASSIGNED_VIEW,
                Capability.COMPLETION_SELF_CREATE,
                Capability.COMPLETION_SELF_VIEW,
                Capability.PERFORMANCE_SELF_VIEW,
            }
        ),
        "read_only_staff": frozenset(
            {
                Capability.TEAM_ROSTER_APPROVED_VIEW,
                Capability.ATHLETE_PROFILE_APPROVED_VIEW,
                Capability.WORKOUT_SCHEDULE_APPROVED_VIEW,
                Capability.COMPLETION_SUMMARY_VIEW,
                Capability.PERFORMANCE_APPROVED_VIEW,
                Capability.ANALYTICS_VIEW,
            }
        ),
    }
)


@dataclass(frozen=True, slots=True)
class OrganizationAuthorizationContext:
    user_id: int
    organization_id: int
    membership_id: int
    active_roles: frozenset[str]
    authorized_at: datetime


def capture_authorization_time(value: datetime | None = None) -> datetime:
    """Capture or normalize one aware UTC authorization instant."""
    value = value or datetime.now(timezone.utc)
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError("Authorization timestamps must be timezone-aware.")
    return value.astimezone(timezone.utc)


def _stored_utc(value: datetime | None) -> datetime | None:
    if value is None:
        return None
    # SQLite does not preserve timezone metadata for DateTime(timezone=True).
    # Such values are stored by this application as UTC, so treat naive values
    # read from SQLite as UTC while normalizing PostgreSQL values normally.
    if value.tzinfo is None or value.utcoffset() is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def effective_window_contains(
    effective_start_at: datetime | None,
    effective_end_at: datetime | None,
    at: datetime,
) -> bool:
    """Check an inclusive UTC interval; null boundaries are unbounded."""
    decision_time = capture_authorization_time(at)
    start = _stored_utc(effective_start_at)
    end = _stored_utc(effective_end_at)
    return (start is None or start <= decision_time) and (
        end is None or end >= decision_time
    )


def _capability(value: Capability | str) -> Capability:
    try:
        return value if isinstance(value, Capability) else Capability(value)
    except ValueError as error:
        raise AuthorizationDenied("The requested capability is not defined.") from error


def resolve_organization_context(
    session: Session,
    *,
    user_id: int,
    organization_id: int,
    at: datetime | None = None,
) -> OrganizationAuthorizationContext:
    """Resolve an active user membership and its effective organization roles."""
    authorized_at = capture_authorization_time(at)
    organization = session.scalar(
        select(models.Organization).where(models.Organization.id == organization_id)
    )
    if organization is None or organization.status != "active":
        raise AuthorizationDenied("Organization access is not available.")

    membership = session.scalar(
        select(models.OrganizationMembership).where(
            models.OrganizationMembership.organization_id == organization_id,
            models.OrganizationMembership.user_id == user_id,
        )
    )
    if (
        membership is None
        or membership.status != "active"
        or not effective_window_contains(
            membership.effective_start_at,
            membership.effective_end_at,
            authorized_at,
        )
    ):
        raise AuthorizationDenied("Active organization membership is required.")

    role_rows = session.scalars(
        select(models.OrganizationMembershipRole).where(
            models.OrganizationMembershipRole.organization_id == organization_id,
            models.OrganizationMembershipRole.organization_membership_id == membership.id,
            models.OrganizationMembershipRole.status == "active",
        )
    ).all()
    active_roles = frozenset(
        role.role
        for role in role_rows
        if role.role in ROLE_CAPABILITIES
        and effective_window_contains(
            role.effective_start_at,
            role.effective_end_at,
            authorized_at,
        )
    )
    return OrganizationAuthorizationContext(
        user_id=user_id,
        organization_id=organization_id,
        membership_id=membership.id,
        active_roles=active_roles,
        authorized_at=authorized_at,
    )


def has_capability(
    context: OrganizationAuthorizationContext,
    capability: Capability | str,
) -> bool:
    requested = _capability(capability)
    return any(
        requested in ROLE_CAPABILITIES.get(role, frozenset())
        for role in context.active_roles
    )


def require_capability(
    context: OrganizationAuthorizationContext,
    capability: Capability | str,
) -> None:
    if not has_capability(context, capability):
        raise AuthorizationDenied("The requested organization capability is not granted.")


def _active_team_assignment(
    session: Session,
    *,
    context: OrganizationAuthorizationContext,
    team_id: int,
) -> models.TeamStaffAssignment:
    team = session.scalar(
        select(models.Team.id).where(
            models.Team.id == team_id,
            models.Team.organization_id == context.organization_id,
        )
    )
    if team is None:
        raise AuthorizationDenied("Team access is not available.")

    assignments = session.scalars(
        select(models.TeamStaffAssignment).where(
            models.TeamStaffAssignment.organization_id == context.organization_id,
            models.TeamStaffAssignment.organization_membership_id == context.membership_id,
            models.TeamStaffAssignment.team_id == team_id,
            models.TeamStaffAssignment.status == "active",
        )
    ).all()
    for assignment in assignments:
        if effective_window_contains(
            assignment.effective_start_at,
            assignment.effective_end_at,
            context.authorized_at,
        ):
            return assignment
    raise AuthorizationDenied("Active team staff assignment is required.")


def require_team_capability(
    session: Session,
    *,
    context: OrganizationAuthorizationContext,
    team_id: int,
    capability: Capability | str,
) -> models.TeamStaffAssignment:
    """Require both a mapped staff role and active assignment to the team."""
    requested = _capability(capability)
    staff_roles = context.active_roles.intersection(
        {"coach", "assistant_coach", "read_only_staff"}
    )
    if requested == Capability.COACH_NOTES_PRIVATE_VIEW:
        if not staff_roles.intersection({"coach", "assistant_coach"}):
            raise AuthorizationDenied("Private coach-note access is not granted.")
    elif requested == Capability.PERFORMANCE_RECORD_VERIFY:
        if not staff_roles.intersection({"coach", "assistant_coach"}):
            raise AuthorizationDenied("Performance verification capability is not granted.")
    elif not any(requested in ROLE_CAPABILITIES[role] for role in staff_roles):
        raise AuthorizationDenied("Team staff capability is not granted.")

    assignment = _active_team_assignment(
        session,
        context=context,
        team_id=team_id,
    )
    if (
        requested == Capability.COACH_NOTES_PRIVATE_VIEW
        and not assignment.can_view_private_coach_notes
    ):
        raise AuthorizationDenied("Private coach-note access is not granted.")
    if (
        requested == Capability.PERFORMANCE_RECORD_VERIFY
        and "assistant_coach" in staff_roles
        and "coach" not in staff_roles
        and not assignment.can_verify_performance_records
    ):
        raise AuthorizationDenied("Performance verification permission is not granted.")
    return assignment
