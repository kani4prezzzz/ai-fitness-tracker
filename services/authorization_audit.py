"""Allowlisted, append-only authorization audit event creation."""

from datetime import datetime, timezone
from types import MappingProxyType
from typing import Any, Mapping

from sqlalchemy import select
from sqlalchemy.orm import Session

import models


class AuditValidationError(ValueError):
    """Raised when an audit event or metadata is outside the approved schema."""


# Metadata is intentionally narrow. Each key is a field name that may appear in
# before_data/after_data for that event; arbitrary dictionaries are not accepted.
AUDIT_EVENT_METADATA_ALLOWLIST: Mapping[str, frozenset[str]] = MappingProxyType(
    {
        "membership.created": frozenset(
            {"status", "effective_start_at", "effective_end_at"}
        ),
        "membership.status_changed": frozenset(
            {"status", "effective_start_at", "effective_end_at"}
        ),
        "role.granted": frozenset(
            {"role", "status", "effective_start_at", "effective_end_at"}
        ),
        "role.revoked": frozenset({"role", "status"}),
        "role.ended": frozenset({"role", "status"}),
        "ownership.transferred": frozenset({"owner_membership_id"}),
        "ownership.bootstrapped": frozenset({"owner_membership_id"}),
        "team_staff_assignment.created": frozenset(
            {
                "status",
                "effective_start_at",
                "effective_end_at",
                "can_view_private_coach_notes",
                "can_verify_performance_records",
            }
        ),
        "team_staff_assignment.updated": frozenset(
            {
                "status",
                "effective_start_at",
                "effective_end_at",
                "can_view_private_coach_notes",
                "can_verify_performance_records",
            }
        ),
        "team_staff_assignment.ended": frozenset({"status"}),
        "team_staff_assignment.private_notes_permission_changed": frozenset(
            {"can_view_private_coach_notes"}
        ),
        "team_staff_assignment.performance_verification_permission_changed": frozenset(
            {"can_verify_performance_records"}
        ),
    }
)

_VALID_MEMBERSHIP_STATUSES = frozenset({"pending", "active", "suspended", "ended"})
_VALID_ROLE_STATUSES = frozenset({"active", "revoked", "ended"})
_VALID_TEAM_ASSIGNMENT_STATUSES = frozenset(
    {"pending", "active", "suspended", "ended"}
)
_VALID_ROLES = frozenset(
    {"owner", "administrator", "coach", "assistant_coach", "athlete", "read_only_staff"}
)
_REQUIRED_TARGETS: Mapping[str, frozenset[str]] = MappingProxyType(
    {
        "membership.created": frozenset({"membership"}),
        "membership.status_changed": frozenset({"membership"}),
        "role.granted": frozenset({"membership", "user"}),
        "role.revoked": frozenset({"membership", "user"}),
        "role.ended": frozenset({"membership", "user"}),
        "ownership.transferred": frozenset({"membership", "user"}),
        "ownership.bootstrapped": frozenset({"membership", "user"}),
        "team_staff_assignment.created": frozenset({"membership", "user", "team"}),
        "team_staff_assignment.updated": frozenset({"membership", "user", "team"}),
        "team_staff_assignment.ended": frozenset({"membership", "user", "team"}),
        "team_staff_assignment.private_notes_permission_changed": frozenset(
            {"membership", "user", "team"}
        ),
        "team_staff_assignment.performance_verification_permission_changed": frozenset(
            {"membership", "user", "team"}
        ),
    }
)


def _positive_id(value: Any, field: str) -> int:
    if type(value) is not int or value < 1:
        raise AuditValidationError(f"{field} must be a positive integer.")
    return value


def _normalize_timestamp(value: Any, field: str) -> str:
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        raise AuditValidationError(f"{field} must be a timezone-aware datetime.")
    return value.astimezone(timezone.utc).isoformat()


def _normalize_metadata(event_type: str, data: Mapping[str, Any] | None) -> dict[str, Any] | None:
    if data is None:
        return None
    if not isinstance(data, Mapping):
        raise AuditValidationError("Audit metadata must be a mapping.")

    allowed_fields = AUDIT_EVENT_METADATA_ALLOWLIST[event_type]
    unknown_fields = set(data) - allowed_fields
    if unknown_fields:
        raise AuditValidationError("Audit metadata contains an unapproved field.")

    normalized: dict[str, Any] = {}
    for field, value in data.items():
        if field in {"effective_start_at", "effective_end_at"}:
            normalized[field] = (
                None if value is None and event_type == "membership.status_changed"
                else _normalize_timestamp(value, field)
            )
        elif field == "owner_membership_id":
            normalized[field] = _positive_id(value, field)
        elif field in {"can_view_private_coach_notes", "can_verify_performance_records"}:
            if type(value) is not bool:
                raise AuditValidationError(f"{field} must be a boolean.")
            normalized[field] = value
        elif field == "role":
            if not isinstance(value, str) or value not in _VALID_ROLES:
                raise AuditValidationError("Audit metadata has an invalid role.")
            normalized[field] = value
        elif field == "status":
            valid_statuses = (
                _VALID_ROLE_STATUSES
                if event_type.startswith("role.")
                else _VALID_TEAM_ASSIGNMENT_STATUSES
                if event_type.startswith("team_staff_assignment.")
                else _VALID_MEMBERSHIP_STATUSES
            )
            if not isinstance(value, str) or value not in valid_statuses:
                raise AuditValidationError("Audit metadata has an invalid status.")
            normalized[field] = value
        else:
            raise AuditValidationError("Audit metadata contains an unsupported value.")
    return normalized


def append_authorization_audit_event(
    session: Session,
    *,
    organization_id: int,
    actor_user_id: int,
    event_type: str,
    target_user_id: int | None = None,
    target_membership_id: int | None = None,
    target_team_id: int | None = None,
    before_data: Mapping[str, Any] | None = None,
    after_data: Mapping[str, Any] | None = None,
    occurred_at: datetime | None = None,
) -> models.AuthorizationAuditEvent:
    """Validate and flush one event without committing the caller's transaction."""
    organization_id = _positive_id(organization_id, "organization_id")
    actor_user_id = _positive_id(actor_user_id, "actor_user_id")
    if not isinstance(event_type, str) or event_type not in AUDIT_EVENT_METADATA_ALLOWLIST:
        raise AuditValidationError("Audit event type is not approved.")

    if target_user_id is not None:
        target_user_id = _positive_id(target_user_id, "target_user_id")
    if target_membership_id is not None:
        target_membership_id = _positive_id(target_membership_id, "target_membership_id")
    if target_team_id is not None:
        target_team_id = _positive_id(target_team_id, "target_team_id")

    targets = {
        "user": target_user_id,
        "membership": target_membership_id,
        "team": target_team_id,
    }
    missing_targets = {
        target
        for target in _REQUIRED_TARGETS[event_type]
        if targets[target] is None
    }
    if missing_targets:
        required = ", ".join(sorted(missing_targets))
        raise AuditValidationError(f"Audit event requires target: {required}.")

    organization_exists = session.scalar(
        select(models.Organization.id).where(models.Organization.id == organization_id)
    )
    if organization_exists is None:
        raise AuditValidationError("Audit organization does not exist.")

    actor_membership_id = session.scalar(
        select(models.OrganizationMembership.id).where(
            models.OrganizationMembership.organization_id == organization_id,
            models.OrganizationMembership.user_id == actor_user_id,
        )
    )
    if actor_membership_id is None:
        raise AuditValidationError("Audit actor is outside the organization.")

    if target_user_id is not None:
        user_membership_id = session.scalar(
            select(models.OrganizationMembership.id).where(
                models.OrganizationMembership.organization_id == organization_id,
                models.OrganizationMembership.user_id == target_user_id,
            )
        )
        if user_membership_id is None:
            raise AuditValidationError("Audit user target is outside the organization.")

    if target_membership_id is not None:
        target_membership = session.scalar(
            select(models.OrganizationMembership).where(
                models.OrganizationMembership.id == target_membership_id,
                models.OrganizationMembership.organization_id == organization_id,
            )
        )
        if target_membership is None:
            raise AuditValidationError("Audit membership target is outside the organization.")
        if target_user_id is not None and target_membership.user_id != target_user_id:
            raise AuditValidationError("Audit user and membership targets do not match.")

    if target_team_id is not None:
        target_team = session.scalar(
            select(models.Team.id).where(
                models.Team.id == target_team_id,
                models.Team.organization_id == organization_id,
            )
        )
        if target_team is None:
            raise AuditValidationError("Audit team target is outside the organization.")

    normalized_before = _normalize_metadata(event_type, before_data)
    normalized_after = _normalize_metadata(event_type, after_data)

    if occurred_at is not None:
        if not isinstance(occurred_at, datetime) or occurred_at.tzinfo is None or occurred_at.utcoffset() is None:
            raise AuditValidationError("Audit time must be a timezone-aware datetime.")
        occurred_at = occurred_at.astimezone(timezone.utc)

    if event_type == "ownership.bootstrapped":
        if normalized_before:
            raise AuditValidationError("Bootstrap cannot have prior ownership metadata.")
        if (normalized_after or {}).get("owner_membership_id") != target_membership_id:
            raise AuditValidationError("Bootstrap owner metadata must match the target membership.")

    # Every owner membership ID in the transfer snapshot must resolve within
    # this organization. The post-transfer owner must match the event target.
    if event_type == "ownership.transferred":
        after_owner_id = (normalized_after or {}).get("owner_membership_id")
        if after_owner_id is None:
            raise AuditValidationError(
                "Ownership transfer metadata must identify the new owner membership."
            )
        if after_owner_id != target_membership_id:
            raise AuditValidationError(
                "Ownership transfer owner metadata and target membership do not match."
            )
        for owner_membership_id in (
            (normalized_before or {}).get("owner_membership_id"),
            after_owner_id,
        ):
            if owner_membership_id is None:
                continue
            owner_membership = session.scalar(
                select(models.OrganizationMembership.id).where(
                    models.OrganizationMembership.id == owner_membership_id,
                    models.OrganizationMembership.organization_id == organization_id,
                )
            )
            if owner_membership is None:
                raise AuditValidationError(
                    "Ownership transfer membership target is outside the organization."
                )

    event = models.AuthorizationAuditEvent(
        organization_id=organization_id,
        actor_user_id=actor_user_id,
        event_type=event_type,
        target_user_id=target_user_id,
        target_membership_id=target_membership_id,
        target_team_id=target_team_id,
        before_data=normalized_before,
        after_data=normalized_after,
    )
    if occurred_at is not None:
        event.occurred_at = occurred_at
    session.add(event)
    session.flush()
    return event
