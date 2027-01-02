"""Transactional management of non-owner organization role grants."""

from datetime import datetime
from enum import Enum
from contextlib import contextmanager

from sqlalchemy import select
from sqlalchemy.orm import Session

import models
from services.authorization_audit import append_authorization_audit_event
from services.organization_authorization import (
    AuthorizationDenied,
    Capability,
    capture_authorization_time,
    effective_window_contains,
    require_capability,
    resolve_organization_context,
    _stored_utc,
)

STANDARD_ROLES = frozenset({"coach", "assistant_coach", "athlete", "read_only_staff"})


class _Unset(Enum):
    VALUE = "unset"


UNSET = _Unset.VALUE
TRANSITIONS = frozenset({
    ("pending", "active"), ("active", "suspended"), ("active", "ended"),
    ("suspended", "active"), ("suspended", "ended"), ("ended", "active"),
})


@contextmanager
def _operation(session):
    # SQLite's legacy transaction mode may otherwise release a standalone
    # savepoint as a commit. PostgreSQL already starts a real transaction.
    connection = session.connection()
    if connection.dialect.name == "sqlite" and not connection.connection.driver_connection.in_transaction:
        connection.exec_driver_sql("BEGIN")
    with session.begin_nested():
        yield


def _require_valid_owner(session, organization_id, at):
    """Validate the sole stored active owner after locking the organization."""
    owners = session.scalars(
        select(models.OrganizationMembershipRole).where(
            models.OrganizationMembershipRole.organization_id == organization_id,
            models.OrganizationMembershipRole.role == "owner",
            models.OrganizationMembershipRole.status == "active",
        ).execution_options(populate_existing=True)
    ).all()
    if len(owners) != 1:
        raise AuthorizationDenied("A valid organization owner is required.")
    owner = owners[0]
    membership = session.scalar(
        select(models.OrganizationMembership).where(
            models.OrganizationMembership.organization_id == organization_id,
            models.OrganizationMembership.id == owner.organization_membership_id,
        ).execution_options(populate_existing=True)
    )
    if membership is None or membership.status != "active":
        raise AuthorizationDenied("A valid organization owner is required.")
    for record in (owner, membership):
        if (
            record.effective_end_at is not None
            or not effective_window_contains(record.effective_start_at, None, at)
        ):
            raise AuthorizationDenied("A valid organization owner is required.")


def _lock_organization(session, organization_id):
    organization = session.scalar(
        select(models.Organization)
        .where(models.Organization.id == organization_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if organization is None:
        raise AuthorizationDenied("Organization access is not available.")
    session.expire_all()


def _organization_status(session, organization_id):
    return session.scalar(select(models.Organization.status).where(
        models.Organization.id == organization_id
    ))


def _require_setup_owner_management(
    session: Session, *, organization_id: int, actor_user_id: int, at: datetime,
) -> None:
    """Check setup ownership for management operations after the organization lock."""
    if _organization_status(session, organization_id) != "setup_pending":
        raise AuthorizationDenied("Setup management is not available.")
    _require_valid_owner(session, organization_id, at)
    owner_user_id = session.scalar(
        select(models.OrganizationMembership.user_id).join(
            models.OrganizationMembershipRole,
            (models.OrganizationMembershipRole.organization_id == models.OrganizationMembership.organization_id)
            & (models.OrganizationMembershipRole.organization_membership_id == models.OrganizationMembership.id),
        ).where(
            models.OrganizationMembershipRole.organization_id == organization_id,
            models.OrganizationMembershipRole.role == "owner",
            models.OrganizationMembershipRole.status == "active",
            models.OrganizationMembership.status == "active",
        )
    )
    if owner_user_id is None or owner_user_id != actor_user_id:
        raise AuthorizationDenied("Setup owner management is required.")


def _authorize(session, organization_id, actor_user_id, role, at):
    if role == "owner" or role not in STANDARD_ROLES | {"administrator"}:
        raise AuthorizationDenied("This role cannot be managed by this operation.")
    if _organization_status(session, organization_id) == "setup_pending":
        _require_setup_owner_management(
            session, organization_id=organization_id, actor_user_id=actor_user_id, at=at
        )
        return
    _require_valid_owner(session, organization_id, at)
    context = resolve_organization_context(
        session, user_id=actor_user_id, organization_id=organization_id, at=at
    )
    capability = (
        Capability.ORGANIZATION_ROLES_MANAGE_ELEVATED
        if role == "administrator"
        else Capability.ORGANIZATION_ROLES_MANAGE_STANDARD
    )
    require_capability(context, capability)
    return context


def _membership(session, organization_id, membership_id, at):
    membership = session.scalar(
        select(models.OrganizationMembership).where(
            models.OrganizationMembership.organization_id == organization_id,
            models.OrganizationMembership.id == membership_id,
        ).with_for_update().execution_options(populate_existing=True)
    )
    if membership is None or membership.status != "active" or not effective_window_contains(
        membership.effective_start_at, membership.effective_end_at, at
    ):
        raise AuthorizationDenied("An active target membership is required.")
    return membership


def _audit(session, actor_user_id, membership, event_type, before, after):
    append_authorization_audit_event(
        session, organization_id=membership.organization_id, actor_user_id=actor_user_id,
        target_user_id=membership.user_id, target_membership_id=membership.id,
        event_type=event_type, before_data=before, after_data=after,
    )


def grant_organization_role(
    session: Session, *, actor_user_id: int, organization_id: int,
    target_membership_id: int, role: str,
    effective_start_at: datetime | None = None,
    effective_end_at: datetime | None = None, at: datetime | None = None,
) -> models.OrganizationMembershipRole:
    """Grant within a savepoint. The caller owns the transaction.

    The optional decision time is for trusted internal tests only. Never accept
    it from an untrusted API client.
    """
    start = capture_authorization_time(effective_start_at) if effective_start_at is not None else None
    end = capture_authorization_time(effective_end_at) if effective_end_at is not None else None
    if start is not None and end is not None and end < start:
        raise ValueError("Role effective end precedes start.")
    with _operation(session):
        _lock_organization(session, organization_id)
        now = capture_authorization_time(at)
        _authorize(session, organization_id, actor_user_id, role, now)
        membership = _membership(session, organization_id, target_membership_id, now)
        existing = session.scalar(
            select(models.OrganizationMembershipRole).where(
                models.OrganizationMembershipRole.organization_id == organization_id,
                models.OrganizationMembershipRole.organization_membership_id == membership.id,
                models.OrganizationMembershipRole.role == role,
                models.OrganizationMembershipRole.status == "active",
            ).with_for_update().execution_options(populate_existing=True)
        )
        if existing is not None:
            # Inclusive end: only close a grant after its end has passed.
            if existing.effective_end_at is None or effective_window_contains(
                None, existing.effective_end_at, now
            ):
                raise ValueError("An active or scheduled role grant already exists.")
            existing.status = "ended"
            existing.ended_at = now
            session.flush()
            _audit(session, actor_user_id, membership, "role.ended",
                   {"role": role, "status": "active"}, {"role": role, "status": "ended"})
        grant = models.OrganizationMembershipRole(
            organization_id=organization_id, organization_membership_id=membership.id,
            role=role, status="active", effective_start_at=start, effective_end_at=end,
            granted_at=now, granted_by_user_id=actor_user_id,
        )
        session.add(grant)
        session.flush()
        metadata = {"role": role, "status": "active"}
        if start is not None:
            metadata["effective_start_at"] = start
        if end is not None:
            metadata["effective_end_at"] = end
        _audit(session, actor_user_id, membership, "role.granted", None, metadata)
        return grant


def revoke_organization_role(
    session: Session, *, actor_user_id: int, organization_id: int,
    role_grant_id: int, at: datetime | None = None,
) -> models.OrganizationMembershipRole:
    """Revoke without deleting history. The optional time is for trusted tests only.

    Never accept the decision time from an untrusted API client.
    """
    with _operation(session):
        _lock_organization(session, organization_id)
        now = capture_authorization_time(at)
        grant = session.scalar(
            select(models.OrganizationMembershipRole).where(
                models.OrganizationMembershipRole.organization_id == organization_id,
                models.OrganizationMembershipRole.id == role_grant_id,
            ).with_for_update().execution_options(populate_existing=True)
        )
        if grant is None:
            raise AuthorizationDenied("Role grant is outside the organization.")
        _authorize(session, organization_id, actor_user_id, grant.role, now)
        membership = _membership(session, organization_id, grant.organization_membership_id, now)
        if grant.status != "active":
            raise ValueError("Role grant is not active.")
        if now < _stored_utc(grant.granted_at):
            raise ValueError("Revocation cannot precede the grant.")
        grant.status = "revoked"
        grant.revoked_at = now
        grant.revoked_by_user_id = actor_user_id
        session.flush()
        _audit(session, actor_user_id, membership, "role.revoked",
               {"role": grant.role, "status": "active"},
               {"role": grant.role, "status": "revoked"})
        return grant


def change_organization_membership_status(
    session: Session, *, actor_user_id: int, organization_id: int,
    membership_id: int, new_status: str,
    effective_start_at: datetime | None | _Unset = UNSET,
    effective_end_at: datetime | None | _Unset = UNSET,
    at: datetime | None = None,
) -> models.OrganizationMembership:
    """Change membership status and retire prior access in one savepoint.

    The decision time is for trusted tests only. Never accept it from an API client.
    """
    with _operation(session):
        _lock_organization(session, organization_id)
        now = capture_authorization_time(at)
        if _organization_status(session, organization_id) == "setup_pending":
            _require_setup_owner_management(
                session, organization_id=organization_id, actor_user_id=actor_user_id, at=now
            )
            context = None
        else:
            _require_valid_owner(session, organization_id, now)
            context = resolve_organization_context(
                session, user_id=actor_user_id, organization_id=organization_id, at=now
            )
            require_capability(context, Capability.ORGANIZATION_MEMBERSHIPS_MANAGE)
        membership = session.scalar(
            select(models.OrganizationMembership).where(
                models.OrganizationMembership.organization_id == organization_id,
                models.OrganizationMembership.id == membership_id,
            ).with_for_update().execution_options(populate_existing=True)
        )
        if membership is None:
            raise AuthorizationDenied("Membership is outside the organization.")
        if (membership.status, new_status) not in TRANSITIONS:
            raise ValueError("Unsupported membership status transition.")

        # Lock in stable order after the organization and membership.
        grants = session.scalars(
            select(models.OrganizationMembershipRole).where(
                models.OrganizationMembershipRole.organization_id == organization_id,
                models.OrganizationMembershipRole.organization_membership_id == membership.id,
                models.OrganizationMembershipRole.status == "active",
            ).order_by(models.OrganizationMembershipRole.id).with_for_update()
            .execution_options(populate_existing=True)
        ).all()
        if any(grant.role == "owner" for grant in grants):
            raise AuthorizationDenied("The owner's membership cannot be changed.")
        if context is not None and any(grant.role == "administrator" for grant in grants):
            require_capability(context, Capability.ORGANIZATION_ROLES_MANAGE_ELEVATED)
        assignments = session.scalars(
            select(models.TeamStaffAssignment).where(
                models.TeamStaffAssignment.organization_id == organization_id,
                models.TeamStaffAssignment.organization_membership_id == membership.id,
                models.TeamStaffAssignment.status == "active",
            ).order_by(models.TeamStaffAssignment.id).with_for_update()
            .execution_options(populate_existing=True)
        ).all()

        for value in (effective_start_at, effective_end_at):
            if value is not UNSET and value is not None and not isinstance(value, datetime):
                raise ValueError("Membership effective timestamps must be aware datetimes or null.")
        start = membership.effective_start_at if effective_start_at is UNSET else (
            capture_authorization_time(effective_start_at) if effective_start_at is not None else None
        )
        end = membership.effective_end_at if effective_end_at is UNSET else (
            capture_authorization_time(effective_end_at) if effective_end_at is not None else None
        )
        if start is not None and end is not None and _stored_utc(end) < _stored_utc(start):
            raise ValueError("Membership effective end precedes start.")
        if new_status == "active" and not effective_window_contains(start, end, now):
            raise ValueError("An activated membership must be effective now.")

        # Activation also retires inconsistent active rows, preventing dormant
        # privileges from becoming effective when the membership is reactivated.
        for grant in grants:
            grant.status = "ended"
            grant.ended_at = now
            session.flush()
            _audit(session, actor_user_id, membership, "role.ended",
                   {"role": grant.role, "status": "active"},
                   {"role": grant.role, "status": "ended"})
        for assignment in assignments:
            assignment.status = "ended"
            assignment.ended_at = now
            assignment.ended_by_user_id = actor_user_id
            assignment.updated_at = now
            session.flush()
            append_authorization_audit_event(
                session, organization_id=organization_id, actor_user_id=actor_user_id,
                target_user_id=membership.user_id, target_membership_id=membership.id,
                target_team_id=assignment.team_id, event_type="team_staff_assignment.ended",
                before_data={"status": "active"}, after_data={"status": "ended"},
            )
        before = {"status": membership.status}
        after = {"status": new_status}
        if effective_start_at is not UNSET:
            before["effective_start_at"] = _stored_utc(membership.effective_start_at)
            after["effective_start_at"] = _stored_utc(start)
        if effective_end_at is not UNSET:
            before["effective_end_at"] = _stored_utc(membership.effective_end_at)
            after["effective_end_at"] = _stored_utc(end)
        membership.status = new_status
        if effective_start_at is not UNSET:
            membership.effective_start_at = start
        if effective_end_at is not UNSET:
            membership.effective_end_at = end
        membership.updated_at = now
        session.flush()
        _audit(session, actor_user_id, membership, "membership.status_changed", before, after)
        _require_valid_owner(session, organization_id, now)
        return membership
