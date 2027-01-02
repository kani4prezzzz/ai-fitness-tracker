"""Transactional initial ownership for a deployment-authorized organization.

Callers supply the verification key through a trusted internal channel. The
optional decision time is for trusted tests only. Already-flushed work belongs
to the caller's outer transaction. All ownership writers must lock the
organization first.
"""

from datetime import datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

import models
from services.authorization_audit import append_authorization_audit_event
from services.organization_authorization import (
    AuthorizationDenied,
    capture_authorization_time,
    effective_window_contains,
)
from services.organization_role_management import (
    _lock_organization,
    _operation,
    _require_valid_owner,
)
from services.owner_bootstrap_authorization import verify_owner_bootstrap_authorization


def bootstrap_initial_owner(
    session: Session,
    *,
    organization_id: int,
    actor_user_id: int,
    target_membership_id: int,
    authorization: str,
    verification_key: bytes,
    at: datetime | None = None,
) -> models.OrganizationMembershipRole:
    """Bootstrap once, flushing within a savepoint. The caller owns the commit."""
    bindings = dict(
        organization_id=organization_id, actor_user_id=actor_user_id,
        target_membership_id=target_membership_id, verification_key=verification_key,
    )
    verify_owner_bootstrap_authorization(
        authorization, **bindings, at=capture_authorization_time(at)
    )
    # begin_nested() flushes pending ORM work even with autoflush disabled.
    if session.new or session.dirty or session.deleted:
        raise ValueError("Bootstrap requires a session without pending ORM changes.")

    with _operation(session):
        _lock_organization(session, organization_id)
        now = capture_authorization_time(at)
        verify_owner_bootstrap_authorization(authorization, **bindings, at=now)
        organization = session.scalar(select(models.Organization).where(
            models.Organization.id == organization_id
        ).execution_options(populate_existing=True))
        if organization is None or organization.status != "setup_pending":
            raise AuthorizationDenied("Organization is not eligible for bootstrap.")

        memberships = session.scalars(select(models.OrganizationMembership).where(
            models.OrganizationMembership.organization_id == organization_id,
            (models.OrganizationMembership.id == target_membership_id)
            | (models.OrganizationMembership.user_id == actor_user_id),
        ).order_by(models.OrganizationMembership.id).with_for_update()
            .execution_options(populate_existing=True)).all()
        operator = next((m for m in memberships if m.user_id == actor_user_id), None)
        target = next((m for m in memberships if m.id == target_membership_id), None)
        if operator is None or session.scalar(select(models.User.id).where(
            models.User.id == actor_user_id
        )) is None:
            raise AuthorizationDenied("Bootstrap operator is not available.")
        if target is None or target.status not in {"pending", "active"}:
            raise AuthorizationDenied("Bootstrap target is not eligible.")
        if target.effective_end_at is not None or not effective_window_contains(
            target.effective_start_at, None, now
        ):
            raise AuthorizationDenied("Bootstrap target is not immediately eligible.")

        history = session.scalar(select(models.OrganizationMembershipRole.id).where(
            models.OrganizationMembershipRole.organization_id == organization_id,
            models.OrganizationMembershipRole.role == "owner",
        ).limit(1))
        if history is not None:
            raise AuthorizationDenied("Organization has ownership history.")

        grants = session.scalars(select(models.OrganizationMembershipRole).where(
            models.OrganizationMembershipRole.organization_id == organization_id,
            models.OrganizationMembershipRole.organization_membership_id == target.id,
            models.OrganizationMembershipRole.status == "active",
        ).order_by(models.OrganizationMembershipRole.id).with_for_update()
            .execution_options(populate_existing=True)).all()
        assignments = session.scalars(select(models.TeamStaffAssignment).where(
            models.TeamStaffAssignment.organization_id == organization_id,
            models.TeamStaffAssignment.organization_membership_id == target.id,
            models.TeamStaffAssignment.status == "active",
        ).order_by(models.TeamStaffAssignment.id).with_for_update()
            .execution_options(populate_existing=True)).all()

        def audit(event_type, before=None, after=None, team_id=None):
            append_authorization_audit_event(
                session, organization_id=organization_id, actor_user_id=actor_user_id,
                target_user_id=target.user_id, target_membership_id=target.id,
                target_team_id=team_id, event_type=event_type,
                before_data=before, after_data=after, occurred_at=now,
            )

        for grant in grants:
            grant.status = "ended"
            grant.ended_at = now
            session.flush()
            audit("role.ended", {"role": grant.role, "status": "active"},
                  {"role": grant.role, "status": "ended"})
        for assignment in assignments:
            assignment.status = "ended"
            assignment.ended_at = now
            assignment.ended_by_user_id = actor_user_id
            assignment.updated_at = now
            session.flush()
            audit("team_staff_assignment.ended", {"status": "active"},
                  {"status": "ended"}, assignment.team_id)
        if target.status == "pending":
            target.status = "active"
            target.updated_at = now
            session.flush()
            audit("membership.status_changed", {"status": "pending"}, {"status": "active"})

        owner = models.OrganizationMembershipRole(
            organization_id=organization_id, organization_membership_id=target.id,
            role="owner", status="active", effective_start_at=now, effective_end_at=None,
            granted_at=now, granted_by_user_id=actor_user_id,
        )
        session.add(owner)
        session.flush()
        audit("role.granted", after={"role": "owner", "status": "active", "effective_start_at": now})
        audit("ownership.bootstrapped", after={"owner_membership_id": target.id})
        _require_valid_owner(session, organization_id, now)
        return owner
