from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import Session

import models
from database import Base
from services.organization_authorization import AuthorizationDenied, resolve_organization_context
from services.organization_role_management import grant_organization_role, revoke_organization_role

NOW = datetime(2026, 5, 1, tzinfo=timezone.utc)


@pytest.fixture
def fixture():
    engine = create_engine("sqlite://")

    @event.listens_for(engine, "connect")
    def foreign_keys(connection, _):
        connection.execute("PRAGMA foreign_keys=ON")

    Base.metadata.create_all(engine)
    with Session(engine) as s:
        org = models.Organization(name="SEMO", slug="semo", status="active")
        other = models.Organization(name="Other", slug="other", status="active")
        users = [models.User(username=f"user{i}", password_hash="test", role="coach") for i in range(4)]
        s.add_all([org, other, *users])
        s.flush()
        members = [models.OrganizationMembership(organization_id=org.id, user_id=u.id, status="active") for u in users[:3]]
        outsider = models.OrganizationMembership(organization_id=other.id, user_id=users[3].id, status="active")
        s.add_all([*members, outsider])
        s.flush()
        s.add_all(models.OrganizationMembershipRole(
            organization_id=org.id, organization_membership_id=m.id, role=role, granted_at=NOW
        ) for m, role in zip(members[:2], ["owner", "administrator"]))
        s.flush()
        yield s, org, users, members, outsider
    engine.dispose()


def grant(f, actor=0, target=2, role="coach", **kwargs):
    s, org, users, members, _ = f
    return grant_organization_role(s, actor_user_id=users[actor].id, organization_id=org.id,
                                   target_membership_id=members[target].id, role=role, at=NOW, **kwargs)


@pytest.mark.parametrize("role", ["coach", "assistant_coach", "athlete", "read_only_staff"])
def test_standard_grants(fixture, role):
    assert grant(fixture, actor=1, role=role).role == role


def test_elevated_and_legacy_authority(fixture):
    with pytest.raises(AuthorizationDenied):
        grant(fixture, actor=1, role="administrator")
    with pytest.raises(AuthorizationDenied):
        grant(fixture, actor=2, role="coach")
    assert grant(fixture, role="administrator").role == "administrator"
    with pytest.raises(AuthorizationDenied):
        grant(fixture, role="owner")


@pytest.mark.parametrize("status", ["pending", "suspended", "ended"])
def test_inactive_target(fixture, status):
    fixture[3][2].status = status
    with pytest.raises(AuthorizationDenied):
        grant(fixture)


def test_cross_org(fixture):
    s, org, users, _, outsider = fixture
    with pytest.raises(AuthorizationDenied):
        grant_organization_role(s, actor_user_id=users[0].id, organization_id=org.id,
                                target_membership_id=outsider.id, role="coach", at=NOW)
    with pytest.raises(AuthorizationDenied):
        grant_organization_role(s, actor_user_id=users[3].id, organization_id=org.id,
                                target_membership_id=fixture[3][2].id, role="coach", at=NOW)


def test_revoke_regrant_and_audit(fixture):
    s, org, users, _, _ = fixture
    first = grant(fixture)
    first_id = first.id
    with pytest.raises(ValueError):
        grant(fixture)
    revoke_organization_role(s, actor_user_id=users[1].id, organization_id=org.id,
                             role_grant_id=first_id, at=NOW)
    second = grant(fixture)
    assert second.id != first_id and first.status == "revoked"
    assert len(s.scalars(select(models.AuthorizationAuditEvent)).all()) == 3
    with pytest.raises(AuthorizationDenied):
        revoke_organization_role(s, actor_user_id=users[1].id, organization_id=org.id,
                                 role_grant_id=s.scalar(select(models.OrganizationMembershipRole.id).where(
                                     models.OrganizationMembershipRole.role == "owner")), at=NOW)


def test_windows_and_scheduled_grants(fixture):
    s, org, users, _, _ = fixture
    future = NOW + timedelta(days=1)
    grant(fixture, effective_start_at=future, effective_end_at=future)
    with pytest.raises(ValueError):
        grant(fixture)
    assert "coach" not in resolve_organization_context(
        s, user_id=users[2].id, organization_id=org.id, at=NOW
    ).active_roles
    assert "coach" in resolve_organization_context(s, user_id=users[2].id, organization_id=org.id, at=future).active_roles
    assert "coach" not in resolve_organization_context(s, user_id=users[2].id, organization_id=org.id, at=future + timedelta(microseconds=1)).active_roles
    with pytest.raises(ValueError):
        grant(fixture, effective_start_at=NOW.replace(tzinfo=None))
    with pytest.raises(ValueError):
        grant(fixture, effective_start_at=future, effective_end_at=NOW)
    old = s.scalar(select(models.OrganizationMembershipRole).where(models.OrganizationMembershipRole.role == "coach"))
    new = grant_organization_role(s, actor_user_id=users[0].id, organization_id=org.id,
                                  target_membership_id=fixture[3][2].id, role="coach",
                                  at=future + timedelta(microseconds=1))
    assert old.status == "ended" and new.id != old.id


def test_audit_failure_rolls_back_operation(fixture, monkeypatch):
    import services.organization_role_management as management

    def fail(*args, **kwargs):
        raise RuntimeError("audit failure")

    monkeypatch.setattr(management, "append_authorization_audit_event", fail)
    with pytest.raises(RuntimeError):
        grant(fixture)
    s = fixture[0]
    assert s.is_active
    assert s.scalar(select(models.OrganizationMembershipRole.id).where(models.OrganizationMembershipRole.role == "coach")) is None


def test_administrator_cannot_revoke_administrator(fixture):
    s, org, users, _, _ = fixture
    elevated = grant(fixture, role="administrator")
    with pytest.raises(AuthorizationDenied):
        revoke_organization_role(s, actor_user_id=users[1].id, organization_id=org.id,
                                 role_grant_id=elevated.id, at=NOW)
    assert elevated.status == "active"


def test_outer_rollback_removes_grant_and_audit(fixture):
    s, org, _, _, _ = fixture
    s.commit()
    grant(fixture)
    s.rollback()
    assert s.scalar(select(models.OrganizationMembershipRole.id).where(
        models.OrganizationMembershipRole.role == "coach")) is None
    assert s.scalar(select(models.AuthorizationAuditEvent.id)) is None


@pytest.mark.parametrize("invalid", [
    "missing", "suspended", "ended", "future_member", "expired_member",
    "scheduled_member_end", "future_grant",
])
def test_invalid_owner_blocks_grants_and_revocations(fixture, invalid):
    s, org, users, members, _ = fixture
    existing = grant(fixture)
    owner = s.scalar(select(models.OrganizationMembershipRole).where(
        models.OrganizationMembershipRole.organization_id == org.id,
        models.OrganizationMembershipRole.role == "owner"))
    if invalid == "missing":
        owner.status = "ended"
        owner.ended_at = NOW
    elif invalid in {"suspended", "ended"}:
        members[0].status = invalid
    elif invalid == "future_member":
        members[0].effective_start_at = NOW + timedelta(days=1)
    elif invalid == "expired_member":
        members[0].effective_end_at = NOW - timedelta(microseconds=1)
    elif invalid == "scheduled_member_end":
        members[0].effective_end_at = NOW + timedelta(days=1)
    else:
        owner.effective_start_at = NOW + timedelta(days=1)
    s.flush()
    before_roles = [(r.id, r.status) for r in s.scalars(select(models.OrganizationMembershipRole))]
    before_events = len(s.scalars(select(models.AuthorizationAuditEvent)).all())
    with pytest.raises(AuthorizationDenied, match="owner"):
        grant(fixture, actor=1, role="athlete")
    with pytest.raises(AuthorizationDenied, match="owner"):
        revoke_organization_role(s, actor_user_id=users[1].id, organization_id=org.id,
                                 role_grant_id=existing.id, at=NOW)
    assert [(r.id, r.status) for r in s.scalars(select(models.OrganizationMembershipRole))] == before_roles
    assert len(s.scalars(select(models.AuthorizationAuditEvent)).all()) == before_events


def test_owner_start_at_decision_time_is_valid(fixture):
    s, org, _, members, _ = fixture
    members[0].effective_start_at = NOW
    owner = s.scalar(select(models.OrganizationMembershipRole).where(
        models.OrganizationMembershipRole.role == "owner"))
    owner.effective_start_at = NOW
    assert grant(fixture, actor=1).role == "coach"


@pytest.mark.parametrize("operation", ["grant", "revoke"])
@pytest.mark.parametrize("expires", ["actor", "actor_role", "target"])
def test_post_lock_expiration_denies_without_mutation(fixture, monkeypatch, operation, expires):
    import services.organization_role_management as management

    s, org, users, members, _ = fixture
    existing = grant(fixture)
    if expires == "actor":
        members[1].effective_end_at = NOW
    elif expires == "actor_role":
        administrator = s.scalar(select(models.OrganizationMembershipRole).where(
            models.OrganizationMembershipRole.organization_membership_id == members[1].id,
            models.OrganizationMembershipRole.role == "administrator"))
        administrator.effective_end_at = NOW
    else:
        members[2].effective_end_at = NOW
    s.flush()
    clock = [NOW]
    original_lock = management._lock_organization
    original_capture = management.capture_authorization_time
    calls = []

    def lock_then_advance(session, organization_id):
        original_lock(session, organization_id)
        calls.append("lock")
        clock[0] = NOW + timedelta(microseconds=1)

    def capture(at=None):
        calls.append("capture")
        return original_capture(clock[0] if at is None else at)

    monkeypatch.setattr(management, "_lock_organization", lock_then_advance)
    monkeypatch.setattr(management, "capture_authorization_time", capture)
    with pytest.raises(AuthorizationDenied):
        if operation == "grant":
            management.grant_organization_role(s, actor_user_id=users[1].id,
                organization_id=org.id, target_membership_id=members[2].id, role="athlete")
        else:
            management.revoke_organization_role(s, actor_user_id=users[1].id,
                organization_id=org.id, role_grant_id=existing.id)
    assert calls == ["lock", "capture"]
    assert existing.status == "active"
    assert len(s.scalars(select(models.AuthorizationAuditEvent)).all()) == 1
    assert len(s.scalars(select(models.OrganizationMembershipRole)).all()) == 3


def test_post_lock_lifecycle_time_and_explicit_override(fixture, monkeypatch):
    import services.organization_role_management as management

    s, org, users, members, _ = fixture
    later = NOW + timedelta(days=1)
    original_capture = management.capture_authorization_time
    monkeypatch.setattr(management, "capture_authorization_time",
                        lambda at=None: original_capture(later if at is None else at))
    first = management.grant_organization_role(s, actor_user_id=users[0].id,
        organization_id=org.id, target_membership_id=members[2].id, role="coach")
    assert first.granted_at.replace(tzinfo=timezone.utc) == later
    management.revoke_organization_role(s, actor_user_id=users[0].id,
        organization_id=org.id, role_grant_id=first.id, at=later + timedelta(seconds=1))
    assert first.revoked_at.replace(tzinfo=timezone.utc) == later + timedelta(seconds=1)
    explicit = management.grant_organization_role(s, actor_user_id=users[0].id,
        organization_id=org.id, target_membership_id=members[2].id, role="athlete", at=NOW)
    assert explicit.granted_at.replace(tzinfo=timezone.utc) == NOW


def change(f, target=2, status="suspended", actor=0, **kwargs):
    from services.organization_role_management import change_organization_membership_status
    s, org, users, members, _ = f
    return change_organization_membership_status(
        s, actor_user_id=users[actor].id, organization_id=org.id,
        membership_id=members[target].id, new_status=status, at=NOW, **kwargs
    )


@pytest.mark.parametrize("before,after", [
    ("pending", "active"), ("active", "suspended"), ("active", "ended"),
    ("suspended", "active"), ("suspended", "ended"), ("ended", "active"),
])
def test_membership_transitions(fixture, before, after):
    s, _, _, members, _ = fixture
    members[2].status = before
    s.flush()
    assert change(fixture, status=after).status == after
    assert s.scalar(select(models.AuthorizationAuditEvent.event_type)) == "membership.status_changed"
    assert s.scalar(select(models.OrganizationMembershipRole.id).where(
        models.OrganizationMembershipRole.organization_membership_id == members[2].id
    )) is None


@pytest.mark.parametrize("before,after", [
    ("active", "active"), ("pending", "ended"), ("ended", "suspended"),
    ("suspended", "pending"),
])
def test_invalid_transition(fixture, before, after):
    fixture[3][2].status = before
    with pytest.raises(ValueError):
        change(fixture, status=after)
    assert fixture[3][2].status == before


def test_membership_authorization_and_owner_protection(fixture):
    s, org, users, members, outsider = fixture
    with pytest.raises(AuthorizationDenied):
        change(fixture, actor=2)
    with pytest.raises(AuthorizationDenied):
        change(fixture, target=1, actor=1)
    for status in ("suspended", "ended"):
        with pytest.raises(AuthorizationDenied):
            change(fixture, target=0, status=status)
    with pytest.raises(AuthorizationDenied):
        change(fixture, target=0, effective_end_at=NOW + timedelta(days=1))
    with pytest.raises(AuthorizationDenied):
        from services.organization_role_management import change_organization_membership_status
        change_organization_membership_status(s, actor_user_id=users[0].id,
            organization_id=org.id, membership_id=outsider.id, new_status="ended", at=NOW)
    assert s.scalar(select(models.AuthorizationAuditEvent.id)) is None


def test_missing_owner_and_invalid_windows(fixture):
    with pytest.raises(ValueError):
        change(fixture, effective_start_at=NOW.replace(tzinfo=None))
    with pytest.raises(ValueError):
        change(fixture, effective_start_at=NOW, effective_end_at=NOW - timedelta(seconds=1))
    fixture[3][0].status = "suspended"
    with pytest.raises(AuthorizationDenied):
        change(fixture)


@pytest.mark.parametrize("status", ["suspended", "ended"])
def test_transition_retires_staff_and_roles_without_restoration(fixture, status):
    from services.organization_authorization import Capability, require_team_capability
    s, org, users, members, outsider = fixture
    grant(fixture, role="coach")
    grant(fixture, role="assistant_coach", effective_start_at=NOW + timedelta(days=1))
    team = models.Team(name="Track", invite_code="track", coach_id=users[0].id, organization_id=org.id)
    other = models.Team(name="Other", invite_code="other", coach_id=users[3].id,
                        organization_id=outsider.organization_id)
    s.add_all([team, other])
    s.flush()
    staff = models.TeamStaffAssignment(organization_id=org.id, organization_membership_id=members[2].id,
        team_id=team.id, status="active", effective_start_at=NOW + timedelta(days=1),
        can_view_private_coach_notes=True, can_verify_performance_records=True,
        created_at=NOW, updated_at=NOW)
    outside = models.TeamStaffAssignment(organization_id=outsider.organization_id,
        organization_membership_id=outsider.id, team_id=other.id, status="active",
        created_at=NOW, updated_at=NOW)
    s.add_all([staff, outside])
    s.flush()
    change(fixture, status=status)
    assert staff.status == "ended" and outside.status == "active"
    assert staff.can_view_private_coach_notes and staff.can_verify_performance_records
    assert staff.ended_at.replace(tzinfo=timezone.utc) == NOW
    assert s.scalar(select(models.AuthorizationAuditEvent.id).where(
        models.AuthorizationAuditEvent.event_type == "team_staff_assignment.ended")) is not None
    change(fixture, status="active")
    grant(fixture, role="coach")
    context = resolve_organization_context(s, user_id=users[2].id, organization_id=org.id, at=NOW)
    for capability in (Capability.WORKOUT_PROGRAM, Capability.COACH_NOTES_PRIVATE_VIEW,
                       Capability.PERFORMANCE_RECORD_VERIFY):
        with pytest.raises(AuthorizationDenied):
            require_team_capability(s, context=context, team_id=team.id, capability=capability)


def test_reactivation_retires_stale_active_grants(fixture):
    s, org, users, members, _ = fixture
    grant(fixture)
    members[2].status = "ended"
    change(fixture, status="active", effective_start_at=NOW, effective_end_at=NOW)
    context = resolve_organization_context(s, user_id=users[2].id, organization_id=org.id, at=NOW)
    assert not context.active_roles


def test_membership_audit_failure_and_outer_rollback(fixture, monkeypatch):
    import services.organization_role_management as management
    s, org, users, members, _ = fixture
    grant(fixture)
    s.commit()
    original = management.append_authorization_audit_event

    def fail(session, **kwargs):
        if kwargs["event_type"] == "membership.status_changed":
            raise RuntimeError("audit failed")
        return original(session, **kwargs)

    monkeypatch.setattr(management, "append_authorization_audit_event", fail)
    with pytest.raises(RuntimeError):
        change(fixture)
    assert members[2].status == "active"
    monkeypatch.setattr(management, "append_authorization_audit_event", original)
    change(fixture)
    s.rollback()
    assert members[2].status == "active"
    assert s.scalar(select(models.OrganizationMembershipRole.status).where(
        models.OrganizationMembershipRole.role == "coach")) == "active"


def test_staff_audit_failure_rolls_back_all_changes(fixture, monkeypatch):
    import services.organization_role_management as management
    s, org, users, members, _ = fixture
    role = grant(fixture)
    team = models.Team(name="Track", invite_code="track", coach_id=users[0].id, organization_id=org.id)
    s.add(team)
    s.flush()
    staff = models.TeamStaffAssignment(organization_id=org.id, organization_membership_id=members[2].id,
        team_id=team.id, status="active", effective_end_at=NOW - timedelta(days=1),
        created_at=NOW - timedelta(days=2), updated_at=NOW - timedelta(days=2))
    s.add(staff)
    s.flush()
    original = management.append_authorization_audit_event

    def fail(session, **kwargs):
        if kwargs["event_type"] == "team_staff_assignment.ended":
            raise RuntimeError("staff audit failed")
        return original(session, **kwargs)

    monkeypatch.setattr(management, "append_authorization_audit_event", fail)
    with pytest.raises(RuntimeError):
        change(fixture)
    assert members[2].status == role.status == staff.status == "active"
    assert len(s.scalars(select(models.AuthorizationAuditEvent)).all()) == 1


def test_membership_authorization_uses_post_lock_time(fixture, monkeypatch):
    import services.organization_role_management as management
    s, org, users, members, _ = fixture
    members[1].effective_end_at = NOW
    original_lock = management._lock_organization
    original_capture = management.capture_authorization_time
    locked = []

    def lock(session, organization_id):
        original_lock(session, organization_id)
        locked.append(True)

    def capture(at=None):
        if at is None:
            assert locked
            return NOW + timedelta(microseconds=1)
        return original_capture(at)

    monkeypatch.setattr(management, "_lock_organization", lock)
    monkeypatch.setattr(management, "capture_authorization_time", capture)
    with pytest.raises(AuthorizationDenied):
        management.change_organization_membership_status(s, actor_user_id=users[1].id,
            organization_id=org.id, membership_id=members[2].id, new_status="suspended")
    assert members[2].status == "active"
    assert s.scalar(select(models.AuthorizationAuditEvent.id)) is None


def test_membership_audits_supplied_windows_including_null(fixture):
    s, _, _, members, _ = fixture
    member = members[2]
    member.effective_start_at = NOW - timedelta(days=2)
    member.effective_end_at = NOW + timedelta(days=2)
    s.flush()
    offset = timezone(timedelta(hours=3))
    new_start = (NOW - timedelta(days=1)).astimezone(offset)
    change(fixture, effective_start_at=new_start, effective_end_at=None)
    event = s.scalar(select(models.AuthorizationAuditEvent).where(
        models.AuthorizationAuditEvent.event_type == "membership.status_changed"))
    s.refresh(event)
    assert event.before_data == {
        "status": "active", "effective_start_at": (NOW - timedelta(days=2)).isoformat(),
        "effective_end_at": (NOW + timedelta(days=2)).isoformat(),
    }
    assert event.after_data == {
        "status": "suspended", "effective_start_at": (NOW - timedelta(days=1)).isoformat(),
        "effective_end_at": None,
    }
    change(fixture, status="active", effective_end_at=NOW + timedelta(days=1))
    event = s.scalars(select(models.AuthorizationAuditEvent).where(
        models.AuthorizationAuditEvent.event_type == "membership.status_changed"
    ).order_by(models.AuthorizationAuditEvent.id.desc())).first()
    assert event.before_data == {"status": "suspended", "effective_end_at": None}
    assert event.after_data == {"status": "active", "effective_end_at": (NOW + timedelta(days=1)).isoformat()}
    assert member.effective_start_at.replace(tzinfo=timezone.utc) == NOW - timedelta(days=1)


@pytest.mark.parametrize("value", ["2026-05-01", 123, NOW.replace(tzinfo=None)])
def test_invalid_membership_timestamp_rolls_back(fixture, value):
    with pytest.raises(ValueError):
        change(fixture, effective_start_at=value)
    assert fixture[3][2].status == "active"
    assert fixture[0].scalar(select(models.AuthorizationAuditEvent.id)) is None


def test_audit_validation_failure_rolls_back_window_and_status(fixture, monkeypatch):
    import services.organization_role_management as management
    from services.authorization_audit import AuditValidationError

    s, _, _, members, _ = fixture
    grant(fixture)
    def fail(*args, **kwargs):
        raise AuditValidationError("invalid audit")
    monkeypatch.setattr(management, "append_authorization_audit_event", fail)
    with pytest.raises(AuditValidationError):
        change(fixture, effective_start_at=NOW)
    assert members[2].status == "active"
    assert members[2].effective_start_at is None
    assert s.scalar(select(models.OrganizationMembershipRole.status).where(
        models.OrganizationMembershipRole.role == "coach")) == "active"
