from datetime import datetime, timedelta, timezone

from sqlalchemy import create_engine, event, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
import pytest

import models
from database import Base
from services.authorization_audit import (
    AUDIT_EVENT_METADATA_ALLOWLIST,
    AuditValidationError,
    append_authorization_audit_event,
)
from services.organization_authorization import (
    ROLE_CAPABILITIES,
    AuthorizationDenied,
    Capability,
    effective_window_contains,
    has_capability,
    require_capability,
    require_team_capability,
    resolve_organization_context,
)


DECISION_TIME = datetime(2026, 2, 3, 12, 0, tzinfo=timezone.utc)


@pytest.fixture
def db_session():
    engine = create_engine("sqlite://")

    @event.listens_for(engine, "connect")
    def enable_foreign_keys(connection, _record):
        cursor = connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(engine)
    with Session(engine) as session:
        yield session
    Base.metadata.drop_all(engine)
    engine.dispose()


def add_user(session, username: str, role: str = "athlete") -> models.User:
    user = models.User(username=username, role=role, password_hash="test-hash")
    session.add(user)
    session.flush()
    return user


def add_organization(session, slug: str = "semo", status: str = "active") -> models.Organization:
    organization = models.Organization(name=slug, slug=slug, status=status)
    session.add(organization)
    session.flush()
    return organization


def add_membership(
    session,
    user: models.User,
    organization: models.Organization,
    *,
    status: str = "active",
    start: datetime | None = None,
    end: datetime | None = None,
) -> models.OrganizationMembership:
    membership = models.OrganizationMembership(
        user_id=user.id,
        organization_id=organization.id,
        status=status,
        effective_start_at=start,
        effective_end_at=end,
    )
    session.add(membership)
    session.flush()
    return membership


def add_role(
    session,
    membership: models.OrganizationMembership,
    role: str,
    *,
    status: str = "active",
    start: datetime | None = None,
    end: datetime | None = None,
) -> models.OrganizationMembershipRole:
    grant_time = datetime.now(timezone.utc)
    grant = models.OrganizationMembershipRole(
        organization_id=membership.organization_id,
        organization_membership_id=membership.id,
        role=role,
        status=status,
        effective_start_at=start,
        effective_end_at=end,
        granted_at=grant_time,
        revoked_at=grant_time if status == "revoked" else None,
        ended_at=grant_time if status == "ended" else None,
    )
    session.add(grant)
    session.flush()
    return grant


def add_team(
    session,
    organization: models.Organization,
    coach: models.User,
    name: str = "Track & Field",
) -> models.Team:
    team = models.Team(
        name=name,
        invite_code=f"invite-{organization.slug}-{name[:4]}",
        coach_id=coach.id,
        organization_id=organization.id,
    )
    session.add(team)
    session.flush()
    return team


def add_staff_assignment(
    session,
    membership: models.OrganizationMembership,
    team: models.Team,
    *,
    status: str = "active",
    start: datetime | None = None,
    end: datetime | None = None,
    can_view_private_coach_notes: bool = False,
    can_verify_performance_records: bool = False,
) -> models.TeamStaffAssignment:
    created_at = datetime.now(timezone.utc)
    assignment = models.TeamStaffAssignment(
        organization_id=membership.organization_id,
        organization_membership_id=membership.id,
        team_id=team.id,
        status=status,
        effective_start_at=start,
        effective_end_at=end,
        can_view_private_coach_notes=can_view_private_coach_notes,
        can_verify_performance_records=can_verify_performance_records,
        created_at=created_at,
        updated_at=created_at,
        ended_at=created_at if status == "ended" else None,
    )
    session.add(assignment)
    session.flush()
    return assignment


def test_membership_status_and_effective_windows_are_required(db_session):
    user = add_user(db_session, "pending-user")
    organization = add_organization(db_session)
    membership = add_membership(db_session, user, organization, status="pending")
    add_role(db_session, membership, "coach")

    with pytest.raises(AuthorizationDenied):
        resolve_organization_context(
            db_session,
            user_id=user.id,
            organization_id=organization.id,
            at=DECISION_TIME,
        )

    membership.status = "active"
    membership.effective_start_at = DECISION_TIME + timedelta(microseconds=1)
    db_session.flush()
    with pytest.raises(AuthorizationDenied):
        resolve_organization_context(
            db_session,
            user_id=user.id,
            organization_id=organization.id,
            at=DECISION_TIME,
        )

    membership.effective_start_at = None
    membership.effective_end_at = DECISION_TIME - timedelta(microseconds=1)
    db_session.flush()
    with pytest.raises(AuthorizationDenied):
        resolve_organization_context(
            db_session,
            user_id=user.id,
            organization_id=organization.id,
            at=DECISION_TIME,
        )


@pytest.mark.parametrize("status", ["pending", "suspended", "ended"])
def test_non_active_membership_statuses_are_denied(db_session, status):
    user = add_user(db_session, f"membership-{status}")
    organization = add_organization(db_session)
    add_membership(db_session, user, organization, status=status)
    with pytest.raises(AuthorizationDenied):
        resolve_organization_context(
            db_session,
            user_id=user.id,
            organization_id=organization.id,
            at=DECISION_TIME,
        )


def test_active_membership_and_role_windows_include_both_boundaries(db_session):
    user = add_user(db_session, "boundary-user")
    organization = add_organization(db_session)
    membership = add_membership(
        db_session,
        user,
        organization,
        start=DECISION_TIME,
        end=DECISION_TIME,
    )
    add_role(
        db_session,
        membership,
        "coach",
        start=DECISION_TIME,
        end=DECISION_TIME,
    )

    context = resolve_organization_context(
        db_session,
        user_id=user.id,
        organization_id=organization.id,
        at=DECISION_TIME,
    )
    assert context.authorized_at == DECISION_TIME
    assert context.active_roles == frozenset({"coach"})
    assert effective_window_contains(None, None, DECISION_TIME)


def test_organization_status_is_required(db_session):
    user = add_user(db_session, "setup-user")
    organization = add_organization(db_session, status="setup_pending")
    add_membership(db_session, user, organization)
    with pytest.raises(AuthorizationDenied):
        resolve_organization_context(
            db_session,
            user_id=user.id,
            organization_id=organization.id,
            at=DECISION_TIME,
        )


@pytest.mark.parametrize(
    ("status", "start", "end"),
    [
        ("revoked", None, None),
        ("ended", None, None),
        ("active", DECISION_TIME + timedelta(seconds=1), None),
        ("active", None, DECISION_TIME - timedelta(seconds=1)),
    ],
)
def test_role_status_and_effective_windows_are_required(db_session, status, start, end):
    user = add_user(db_session, "role-window-user")
    organization = add_organization(db_session)
    membership = add_membership(db_session, user, organization)
    add_role(db_session, membership, "coach", status=status, start=start, end=end)

    context = resolve_organization_context(
        db_session,
        user_id=user.id,
        organization_id=organization.id,
        at=DECISION_TIME,
    )
    assert context.active_roles == frozenset()
    assert not has_capability(context, Capability.WORKOUT_PROGRAM)


def test_capability_mapping_is_explicit_and_has_no_role_hierarchy():
    assert ROLE_CAPABILITIES == {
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
    assert Capability.WORKOUT_PROGRAM not in ROLE_CAPABILITIES["owner"]
    assert Capability.WORKOUT_PROGRAM not in ROLE_CAPABILITIES["administrator"]
    assert Capability.COMPLETION_DETAILS_VIEW not in ROLE_CAPABILITIES["owner"]
    assert Capability.COMPLETION_DETAILS_VIEW not in ROLE_CAPABILITIES["administrator"]
    assert Capability.COMPLETION_DETAILS_VIEW not in ROLE_CAPABILITIES["read_only_staff"]
    assert Capability.WORKOUT_PROGRAM not in ROLE_CAPABILITIES["read_only_staff"]
    assert Capability.PERFORMANCE_RECORD_CREATE not in ROLE_CAPABILITIES["read_only_staff"]
    assert Capability.COACH_NOTES_PRIVATE_VIEW not in ROLE_CAPABILITIES["coach"]
    assert Capability.COACH_NOTES_PRIVATE_VIEW not in ROLE_CAPABILITIES["assistant_coach"]
    assert not any("export" in capability.value for caps in ROLE_CAPABILITIES.values() for capability in caps)


def test_multiple_roles_union_only_their_explicit_capabilities(db_session):
    user = add_user(db_session, "multi-role-user")
    organization = add_organization(db_session)
    membership = add_membership(db_session, user, organization)
    add_role(db_session, membership, "athlete")
    add_role(db_session, membership, "coach")
    context = resolve_organization_context(
        db_session,
        user_id=user.id,
        organization_id=organization.id,
        at=DECISION_TIME,
    )
    assert has_capability(context, Capability.WORKOUT_PROGRAM)
    assert has_capability(context, Capability.COMPLETION_SELF_CREATE)
    assert not has_capability(context, Capability.ORGANIZATION_OWNER_TRANSFER)


def test_user_role_and_legacy_team_relationships_do_not_create_org_capabilities(db_session):
    user = add_user(db_session, "legacy-coach", role="coach")
    organization = add_organization(db_session)
    membership = add_membership(db_session, user, organization)
    team = add_team(db_session, organization, user)
    add_staff_assignment(db_session, membership, team)

    context = resolve_organization_context(
        db_session,
        user_id=user.id,
        organization_id=organization.id,
        at=DECISION_TIME,
    )
    assert user.role == "coach"
    assert not context.active_roles
    with pytest.raises(AuthorizationDenied):
        require_team_capability(
            db_session,
            context=context,
            team_id=team.id,
            capability=Capability.WORKOUT_PROGRAM,
        )


def test_organization_isolation_does_not_mix_roles_or_teams(db_session):
    user = add_user(db_session, "multi-org-user", role="coach")
    semo = add_organization(db_session, "semo")
    other = add_organization(db_session, "georgia-tech")
    semo_membership = add_membership(db_session, user, semo)
    other_membership = add_membership(db_session, user, other)
    add_role(db_session, semo_membership, "athlete")
    add_role(db_session, other_membership, "coach")
    other_team = add_team(db_session, other, user)
    add_staff_assignment(db_session, other_membership, other_team)

    semo_context = resolve_organization_context(
        db_session,
        user_id=user.id,
        organization_id=semo.id,
        at=DECISION_TIME,
    )
    assert semo_context.active_roles == frozenset({"athlete"})
    with pytest.raises(AuthorizationDenied):
        require_team_capability(
            db_session,
            context=semo_context,
            team_id=other_team.id,
            capability=Capability.WORKOUT_PROGRAM,
        )


@pytest.mark.parametrize("status", ["pending", "suspended", "ended"])
def test_team_assignment_statuses_are_denied(db_session, status):
    user = add_user(db_session, f"staff-{status}")
    organization = add_organization(db_session)
    membership = add_membership(db_session, user, organization)
    add_role(db_session, membership, "coach")
    team = add_team(db_session, organization, user)
    add_staff_assignment(db_session, membership, team, status=status)
    context = resolve_organization_context(
        db_session,
        user_id=user.id,
        organization_id=organization.id,
        at=DECISION_TIME,
    )
    with pytest.raises(AuthorizationDenied):
        require_team_capability(
            db_session,
            context=context,
            team_id=team.id,
            capability=Capability.WORKOUT_PROGRAM,
        )


@pytest.mark.parametrize("boundary", ["future_start", "past_end"])
def test_team_assignment_effective_window_is_enforced(db_session, boundary):
    user = add_user(db_session, f"staff-{boundary}")
    organization = add_organization(db_session)
    membership = add_membership(db_session, user, organization)
    add_role(db_session, membership, "coach")
    team = add_team(db_session, organization, user)
    start = DECISION_TIME + timedelta(microseconds=1) if boundary == "future_start" else None
    end = DECISION_TIME - timedelta(microseconds=1) if boundary == "past_end" else None
    add_staff_assignment(db_session, membership, team, start=start, end=end)
    context = resolve_organization_context(
        db_session,
        user_id=user.id,
        organization_id=organization.id,
        at=DECISION_TIME,
    )
    with pytest.raises(AuthorizationDenied):
        require_team_capability(
            db_session,
            context=context,
            team_id=team.id,
            capability=Capability.WORKOUT_PROGRAM,
        )


def test_team_assignment_boundaries_are_inclusive(db_session):
    user = add_user(db_session, "staff-boundary")
    organization = add_organization(db_session)
    membership = add_membership(db_session, user, organization)
    add_role(db_session, membership, "coach")
    team = add_team(db_session, organization, user)
    assignment = add_staff_assignment(
        db_session,
        membership,
        team,
        start=DECISION_TIME,
        end=DECISION_TIME,
    )
    context = resolve_organization_context(
        db_session,
        user_id=user.id,
        organization_id=organization.id,
        at=DECISION_TIME,
    )
    assert require_team_capability(
        db_session,
        context=context,
        team_id=team.id,
        capability=Capability.WORKOUT_PROGRAM,
    ).id == assignment.id


def test_private_coach_notes_require_assigned_coach_and_explicit_flag(db_session):
    user = add_user(db_session, "notes-coach")
    organization = add_organization(db_session)
    membership = add_membership(db_session, user, organization)
    add_role(db_session, membership, "coach")
    team = add_team(db_session, organization, user)
    assignment = add_staff_assignment(db_session, membership, team)
    context = resolve_organization_context(
        db_session,
        user_id=user.id,
        organization_id=organization.id,
        at=DECISION_TIME,
    )
    assert not has_capability(context, Capability.COACH_NOTES_PRIVATE_VIEW)
    with pytest.raises(AuthorizationDenied):
        require_team_capability(
            db_session,
            context=context,
            team_id=team.id,
            capability=Capability.COACH_NOTES_PRIVATE_VIEW,
        )
    assignment.can_view_private_coach_notes = True
    db_session.flush()
    assert not has_capability(context, Capability.COACH_NOTES_PRIVATE_VIEW)
    assert require_team_capability(
        db_session,
        context=context,
        team_id=team.id,
        capability=Capability.COACH_NOTES_PRIVATE_VIEW,
    ).can_view_private_coach_notes


def test_administrator_never_gets_private_note_contents_from_permission_flag(db_session):
    user = add_user(db_session, "notes-admin")
    organization = add_organization(db_session)
    membership = add_membership(db_session, user, organization)
    add_role(db_session, membership, "administrator")
    team = add_team(db_session, organization, user)
    add_staff_assignment(
        db_session,
        membership,
        team,
        can_view_private_coach_notes=True,
    )
    context = resolve_organization_context(
        db_session,
        user_id=user.id,
        organization_id=organization.id,
        at=DECISION_TIME,
    )
    with pytest.raises(AuthorizationDenied):
        require_team_capability(
            db_session,
            context=context,
            team_id=team.id,
            capability=Capability.COACH_NOTES_PRIVATE_VIEW,
        )


def test_assistant_coach_verification_requires_explicit_assignment_flag(db_session):
    user = add_user(db_session, "verifier")
    organization = add_organization(db_session)
    membership = add_membership(db_session, user, organization)
    add_role(db_session, membership, "assistant_coach")
    team = add_team(db_session, organization, user)
    assignment = add_staff_assignment(db_session, membership, team)
    context = resolve_organization_context(
        db_session,
        user_id=user.id,
        organization_id=organization.id,
        at=DECISION_TIME,
    )
    with pytest.raises(AuthorizationDenied):
        require_team_capability(
            db_session,
            context=context,
            team_id=team.id,
            capability=Capability.PERFORMANCE_RECORD_VERIFY,
        )
    assignment.can_verify_performance_records = True
    db_session.flush()
    assert not has_capability(context, Capability.PERFORMANCE_RECORD_VERIFY)
    assert require_team_capability(
        db_session,
        context=context,
        team_id=team.id,
        capability=Capability.PERFORMANCE_RECORD_VERIFY,
    ).can_verify_performance_records


def test_read_only_staff_can_view_approved_data_but_cannot_edit_or_review(db_session):
    user = add_user(db_session, "read-only")
    organization = add_organization(db_session)
    membership = add_membership(db_session, user, organization)
    add_role(db_session, membership, "read_only_staff")
    team = add_team(db_session, organization, user)
    add_staff_assignment(db_session, membership, team)
    context = resolve_organization_context(
        db_session,
        user_id=user.id,
        organization_id=organization.id,
        at=DECISION_TIME,
    )
    for capability in (
        Capability.TEAM_ROSTER_APPROVED_VIEW,
        Capability.ATHLETE_PROFILE_APPROVED_VIEW,
        Capability.WORKOUT_SCHEDULE_APPROVED_VIEW,
        Capability.COMPLETION_SUMMARY_VIEW,
        Capability.PERFORMANCE_APPROVED_VIEW,
        Capability.ANALYTICS_VIEW,
    ):
        require_team_capability(
            db_session,
            context=context,
            team_id=team.id,
            capability=capability,
        )
    for capability in (
        Capability.TEAM_ROSTER_VIEW,
        Capability.ATHLETE_PROFILE_VIEW,
        Capability.WORKOUT_SCHEDULE_VIEW,
        Capability.PERFORMANCE_VIEW,
        Capability.WORKOUT_PROGRAM,
        Capability.COMPLETION_DETAILS_VIEW,
        Capability.PERFORMANCE_RECORD_CREATE,
        Capability.PERFORMANCE_RECORD_VERIFY,
        Capability.COACH_NOTES_PRIVATE_VIEW,
    ):
        with pytest.raises(AuthorizationDenied):
            require_team_capability(
                db_session,
                context=context,
                team_id=team.id,
                capability=capability,
            )


def test_audit_event_and_event_specific_metadata_allowlists(db_session):
    actor = add_user(db_session, "audit-actor")
    target = add_user(db_session, "audit-target")
    organization = add_organization(db_session)
    add_membership(db_session, actor, organization)
    membership = add_membership(db_session, target, organization)
    team = add_team(db_session, organization, actor)

    assert "ownership.transferred" in AUDIT_EVENT_METADATA_ALLOWLIST
    with pytest.raises(AuditValidationError):
        append_authorization_audit_event(
            db_session,
            organization_id=organization.id,
            actor_user_id=actor.id,
            event_type="unapproved.event",
        )
    with pytest.raises(AuditValidationError):
        append_authorization_audit_event(
            db_session,
            organization_id=organization.id,
            actor_user_id=actor.id,
            event_type="membership.status_changed",
            target_user_id=target.id,
            target_membership_id=membership.id,
            before_data={"status": "active", "password_hash": "not-allowed"},
        )
    for forbidden_field in ("password", "token", "secret", "private_note", "note_contents"):
        with pytest.raises(AuditValidationError):
            append_authorization_audit_event(
                db_session,
                organization_id=organization.id,
                actor_user_id=actor.id,
                event_type="membership.status_changed",
                target_user_id=target.id,
                target_membership_id=membership.id,
                after_data={forbidden_field: "must-not-be-stored"},
            )
    with pytest.raises(AuditValidationError):
        append_authorization_audit_event(
            db_session,
            organization_id=organization.id,
            actor_user_id=actor.id,
            target_user_id=target.id,
            target_membership_id=membership.id,
            target_team_id=team.id,
            event_type="team_staff_assignment.private_notes_permission_changed",
            after_data={"can_view_private_coach_notes": "true"},
        )

    event_row = append_authorization_audit_event(
        db_session,
        organization_id=organization.id,
        actor_user_id=actor.id,
        target_user_id=target.id,
        target_membership_id=membership.id,
        target_team_id=team.id,
        event_type="team_staff_assignment.private_notes_permission_changed",
        before_data={"can_view_private_coach_notes": False},
        after_data={"can_view_private_coach_notes": True},
    )
    assert event_row.id is not None
    assert event_row.before_data == {"can_view_private_coach_notes": False}
    assert event_row.after_data == {"can_view_private_coach_notes": True}


def test_audit_writer_rejects_cross_organization_targets(db_session):
    actor = add_user(db_session, "audit-isolation-actor")
    target = add_user(db_session, "audit-isolation-target")
    semo = add_organization(db_session, "semo")
    other = add_organization(db_session, "georgia-tech")
    add_membership(db_session, actor, semo)
    semo_membership = add_membership(db_session, target, semo)
    other_membership = add_membership(db_session, target, other)
    other_team = add_team(db_session, other, actor)

    with pytest.raises(AuditValidationError):
        append_authorization_audit_event(
            db_session,
            organization_id=semo.id,
            actor_user_id=actor.id,
            target_user_id=target.id,
            target_membership_id=other_membership.id,
            event_type="membership.status_changed",
            after_data={"status": "active"},
        )
    with pytest.raises(AuditValidationError):
        append_authorization_audit_event(
            db_session,
            organization_id=semo.id,
            actor_user_id=actor.id,
            target_user_id=target.id,
            target_membership_id=semo_membership.id,
            target_team_id=other_team.id,
            event_type="team_staff_assignment.ended",
            after_data={"status": "ended"},
        )


def test_audit_writer_flushes_inside_caller_transaction_and_rolls_back(db_session):
    actor = add_user(db_session, "audit-rollback-actor")
    organization = add_organization(db_session)
    membership = add_membership(db_session, actor, organization)
    db_session.commit()

    with pytest.raises(RuntimeError, match="caller rollback"):
        with db_session.begin():
            append_authorization_audit_event(
                db_session,
                organization_id=organization.id,
                actor_user_id=actor.id,
                target_user_id=actor.id,
                target_membership_id=membership.id,
                event_type="membership.status_changed",
                after_data={"status": "active"},
            )
            assert db_session.scalar(
                select(models.AuthorizationAuditEvent.id)
            ) is not None
            raise RuntimeError("caller rollback")

    assert db_session.scalar(select(models.AuthorizationAuditEvent.id)) is None


def test_audit_writer_rejects_actor_outside_organization(db_session):
    actor = add_user(db_session, "audit-foreign-actor")
    target = add_user(db_session, "audit-foreign-actor-target")
    organization = add_organization(db_session)
    membership = add_membership(db_session, target, organization)

    with pytest.raises(AuditValidationError, match="actor is outside"):
        append_authorization_audit_event(
            db_session,
            organization_id=organization.id,
            actor_user_id=actor.id,
            target_user_id=target.id,
            target_membership_id=membership.id,
            event_type="membership.status_changed",
            after_data={"status": "active"},
        )


def test_audit_event_target_requirements_and_valid_role_target(db_session):
    actor = add_user(db_session, "audit-target-actor")
    target = add_user(db_session, "audit-target-user")
    organization = add_organization(db_session)
    add_membership(db_session, actor, organization)
    membership = add_membership(db_session, target, organization)

    with pytest.raises(AuditValidationError, match="requires target: membership"):
        append_authorization_audit_event(
            db_session,
            organization_id=organization.id,
            actor_user_id=actor.id,
            event_type="membership.created",
        )
    with pytest.raises(AuditValidationError, match="requires target: user"):
        append_authorization_audit_event(
            db_session,
            organization_id=organization.id,
            actor_user_id=actor.id,
            target_membership_id=membership.id,
            event_type="role.granted",
        )

    role_event = append_authorization_audit_event(
        db_session,
        organization_id=organization.id,
        actor_user_id=actor.id,
        target_user_id=target.id,
        target_membership_id=membership.id,
        event_type="role.granted",
        after_data={"role": "coach", "status": "active"},
    )
    assert role_event.target_user_id == target.id
    assert role_event.target_membership_id == membership.id


def test_audit_team_event_requires_all_targets_and_consistent_user_membership(db_session):
    actor = add_user(db_session, "audit-team-actor")
    target = add_user(db_session, "audit-team-target")
    other = add_user(db_session, "audit-team-other")
    organization = add_organization(db_session)
    add_membership(db_session, actor, organization)
    membership = add_membership(db_session, target, organization)
    add_membership(db_session, other, organization)
    team = add_team(db_session, organization, actor)

    with pytest.raises(AuditValidationError, match="requires target: team"):
        append_authorization_audit_event(
            db_session,
            organization_id=organization.id,
            actor_user_id=actor.id,
            target_user_id=target.id,
            target_membership_id=membership.id,
            event_type="team_staff_assignment.created",
        )
    with pytest.raises(AuditValidationError, match="do not match"):
        append_authorization_audit_event(
            db_session,
            organization_id=organization.id,
            actor_user_id=actor.id,
            target_user_id=other.id,
            target_membership_id=membership.id,
            target_team_id=team.id,
            event_type="team_staff_assignment.created",
        )


def test_ownership_transfer_validates_new_owner_and_metadata_memberships(db_session):
    actor = add_user(db_session, "audit-owner-actor")
    new_owner = add_user(db_session, "audit-new-owner")
    outside_owner = add_user(db_session, "audit-outside-owner")
    organization = add_organization(db_session)
    other_organization = add_organization(db_session, "georgia-tech")
    add_membership(db_session, actor, organization)
    new_owner_membership = add_membership(db_session, new_owner, organization)
    nonexistent_membership_id = 999999
    outside_membership = add_membership(db_session, outside_owner, other_organization)

    with pytest.raises(AuditValidationError, match="new owner membership"):
        append_authorization_audit_event(
            db_session,
            organization_id=organization.id,
            actor_user_id=actor.id,
            target_user_id=new_owner.id,
            target_membership_id=new_owner_membership.id,
            event_type="ownership.transferred",
        )
    with pytest.raises(AuditValidationError, match="outside the organization"):
        append_authorization_audit_event(
            db_session,
            organization_id=organization.id,
            actor_user_id=actor.id,
            target_user_id=new_owner.id,
            target_membership_id=new_owner_membership.id,
            event_type="ownership.transferred",
            before_data={"owner_membership_id": nonexistent_membership_id},
            after_data={"owner_membership_id": new_owner_membership.id},
        )
    with pytest.raises(AuditValidationError, match="outside the organization"):
        append_authorization_audit_event(
            db_session,
            organization_id=organization.id,
            actor_user_id=actor.id,
            target_user_id=new_owner.id,
            target_membership_id=new_owner_membership.id,
            event_type="ownership.transferred",
            before_data={"owner_membership_id": outside_membership.id},
            after_data={"owner_membership_id": new_owner_membership.id},
        )

    event_row = append_authorization_audit_event(
        db_session,
        organization_id=organization.id,
        actor_user_id=actor.id,
        target_user_id=new_owner.id,
        target_membership_id=new_owner_membership.id,
        event_type="ownership.transferred",
        after_data={"owner_membership_id": new_owner_membership.id},
    )
    assert event_row.target_user_id == new_owner.id
    assert event_row.target_membership_id == new_owner_membership.id


def test_audit_null_timestamp_is_limited_to_membership_status_changes():
    from services.authorization_audit import _normalize_metadata

    assert _normalize_metadata("membership.status_changed", {
        "effective_start_at": None, "effective_end_at": None
    }) == {"effective_start_at": None, "effective_end_at": None}
    for event, data in [
        ("membership.created", {"effective_start_at": None}),
        ("role.granted", {"effective_end_at": None}),
        ("membership.status_changed", {"status": None}),
        ("role.granted", {"role": None}),
        ("membership.status_changed", {"effective_start_at": "invalid"}),
        ("membership.status_changed", {"effective_end_at": datetime(2026, 1, 1)}),
    ]:
        with pytest.raises(AuditValidationError):
            _normalize_metadata(event, data)


def test_bootstrap_audit_requires_matching_owner_and_aware_time(db_session):
    actor = add_user(db_session, "bootstrap-audit-actor")
    target = add_user(db_session, "bootstrap-audit-target")
    org = add_organization(db_session)
    add_membership(db_session, actor, org)
    member = add_membership(db_session, target, org)
    args = dict(organization_id=org.id, actor_user_id=actor.id,
                event_type="ownership.bootstrapped", target_user_id=target.id,
                target_membership_id=member.id, after_data={"owner_membership_id": member.id})
    with pytest.raises(AuditValidationError):
        append_authorization_audit_event(db_session, **args, occurred_at=datetime(2026, 1, 1))
    event = append_authorization_audit_event(db_session, **args, occurred_at=DECISION_TIME)
    assert event.occurred_at == DECISION_TIME
