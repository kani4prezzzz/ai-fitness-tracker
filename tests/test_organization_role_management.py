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


def setup_pending(f):
    s, org, users, members, outsider = f
    org.status = "setup_pending"
    user = models.User(username="setup-target", password_hash="test", role="coach")
    s.add(user)
    s.flush()
    target = models.OrganizationMembership(organization_id=org.id, user_id=user.id, status="active")
    s.add(target)
    s.flush()
    return target


@pytest.mark.parametrize("role", ["coach", "assistant_coach", "athlete", "read_only_staff", "administrator"])
def test_setup_owner_grants_and_revokes(fixture, role):
    s, org, users, members, _ = fixture
    target = setup_pending(fixture)
    role_grant = grant_organization_role(s, actor_user_id=users[0].id, organization_id=org.id,
        target_membership_id=target.id, role=role, at=NOW)
    assert role_grant.role == role and role_grant.granted_at.replace(tzinfo=timezone.utc) == NOW
    revoke_organization_role(s, actor_user_id=users[0].id, organization_id=org.id,
                             role_grant_id=role_grant.id, at=NOW)
    assert role_grant.status == "revoked"
    audit = s.scalars(select(models.AuthorizationAuditEvent).order_by(models.AuthorizationAuditEvent.id)).all()
    assert [e.event_type for e in audit] == ["role.granted", "role.revoked"]
    assert all((e.actor_user_id, e.target_membership_id, e.organization_id) ==
               (users[0].id, target.id, org.id) for e in audit)
    with pytest.raises(AuthorizationDenied):
        resolve_organization_context(s, user_id=target.user_id, organization_id=org.id, at=NOW)


@pytest.mark.parametrize("before,after", [
    ("pending", "active"), ("active", "suspended"), ("active", "ended"),
    ("suspended", "active"), ("suspended", "ended"), ("ended", "active"),
])
def test_setup_owner_membership_transitions(fixture, before, after):
    from services.organization_role_management import change_organization_membership_status
    s, org, users, _, _ = fixture
    target = setup_pending(fixture)
    target.status = before
    s.flush()
    change_organization_membership_status(s, actor_user_id=users[0].id, organization_id=org.id,
        membership_id=target.id, new_status=after, at=NOW)
    assert target.status == after
    audit = s.scalar(select(models.AuthorizationAuditEvent).where(
        models.AuthorizationAuditEvent.event_type == "membership.status_changed"))
    assert (audit.organization_id, audit.actor_user_id, audit.target_user_id,
            audit.target_membership_id) == (org.id, users[0].id, target.user_id, target.id)
    assert audit.before_data == {"status": before}
    assert audit.after_data == {"status": after}
    assert audit.occurred_at is not None
    assert target.updated_at.replace(tzinfo=timezone.utc) == NOW


@pytest.mark.parametrize("role", ["administrator", "coach", "assistant_coach", "athlete", "read_only_staff", None])
def test_setup_nonowner_cannot_manage(fixture, role):
    from services.organization_role_management import change_organization_membership_status
    s, org, users, members, _ = fixture
    target = setup_pending(fixture)
    if role != "administrator":
        # Remove the fixture's administrator authority from this actor.
        admin = s.scalar(select(models.OrganizationMembershipRole).where(
            models.OrganizationMembershipRole.organization_membership_id == members[1].id))
        admin.status = "revoked"
        admin.revoked_at = NOW
        if role:
            s.add(models.OrganizationMembershipRole(organization_id=org.id,
                organization_membership_id=members[1].id, role=role, granted_at=NOW))
    s.flush()
    target_role = models.OrganizationMembershipRole(organization_id=org.id,
        organization_membership_id=target.id, role="coach", granted_at=NOW)
    s.add(target_role)
    s.flush()
    with pytest.raises(AuthorizationDenied):
        grant_organization_role(s, actor_user_id=users[1].id, organization_id=org.id,
            target_membership_id=target.id, role="athlete", at=NOW)
    with pytest.raises(AuthorizationDenied):
        revoke_organization_role(s, actor_user_id=users[1].id, organization_id=org.id,
                                 role_grant_id=target_role.id, at=NOW)
    with pytest.raises(AuthorizationDenied):
        change_organization_membership_status(s, actor_user_id=users[1].id, organization_id=org.id,
            membership_id=target.id, new_status="suspended", at=NOW)
    assert not s.scalars(select(models.AuthorizationAuditEvent)).all()
    with pytest.raises(AuthorizationDenied):
        resolve_organization_context(s, user_id=users[1].id, organization_id=org.id, at=NOW)


@pytest.mark.parametrize("invalid", ["missing", "suspended", "future_member", "future_grant", "end", "revoked"])
def test_setup_invalid_owner_denied(fixture, invalid):
    s, org, users, members, _ = fixture
    target = setup_pending(fixture)
    owner = s.scalar(select(models.OrganizationMembershipRole).where(
        models.OrganizationMembershipRole.role == "owner"))
    if invalid == "missing":
        owner.status, owner.ended_at = "ended", NOW
    elif invalid == "revoked":
        owner.status, owner.revoked_at = "revoked", NOW
    elif invalid == "suspended":
        members[0].status = "suspended"
    elif invalid == "future_member":
        members[0].effective_start_at = NOW + timedelta(seconds=1)
    elif invalid == "future_grant":
        owner.effective_start_at = NOW + timedelta(seconds=1)
    else:
        members[0].effective_end_at = NOW + timedelta(days=1)
    target_role = models.OrganizationMembershipRole(organization_id=org.id,
        organization_membership_id=target.id, role="coach", granted_at=NOW)
    s.add(target_role)
    s.flush()
    def stored_state():
        return tuple(tuple(tuple(getattr(row, c.key) for c in model.__table__.columns)
                           for row in s.scalars(select(model).order_by(model.id)))
                     for model in (models.OrganizationMembership, models.OrganizationMembershipRole,
                                   models.TeamStaffAssignment, models.AuthorizationAuditEvent))
    s.expire_all()
    before = stored_state()
    with pytest.raises(AuthorizationDenied):
        grant_organization_role(s, actor_user_id=users[0].id, organization_id=org.id,
            target_membership_id=target.id, role="coach", at=NOW)
    assert stored_state() == before
    with pytest.raises(AuthorizationDenied):
        revoke_organization_role(s, actor_user_id=users[0].id, organization_id=org.id,
                                 role_grant_id=target_role.id, at=NOW)
    assert stored_state() == before
    with pytest.raises(AuthorizationDenied):
        change(fixture)
    assert stored_state() == before
    assert not s.scalars(select(models.AuthorizationAuditEvent)).all()


@pytest.mark.parametrize("start,end", [
    (NOW + timedelta(days=1), None), (None, NOW - timedelta(days=1)), (None, None),
])
def test_setup_owner_manages_elevated_membership(fixture, start, end):
    from services.organization_role_management import change_organization_membership_status
    s, org, users, members, _ = fixture
    target = setup_pending(fixture)
    s.add(models.OrganizationMembershipRole(organization_id=org.id, organization_membership_id=target.id,
        role="administrator", effective_start_at=start, effective_end_at=end,
        granted_at=NOW - timedelta(days=2)))
    s.flush()
    change_organization_membership_status(s, actor_user_id=users[0].id, organization_id=org.id,
        membership_id=target.id, new_status="suspended", at=NOW)
    role = s.scalar(select(models.OrganizationMembershipRole).where(
        models.OrganizationMembershipRole.organization_membership_id == target.id))
    assert role.status == "ended" and role.ended_at.replace(tzinfo=timezone.utc) == NOW
    audit = s.scalars(select(models.AuthorizationAuditEvent).order_by(models.AuthorizationAuditEvent.id)).all()
    assert [e.event_type for e in audit] == ["role.ended", "membership.status_changed"]
    assert all((e.organization_id, e.actor_user_id, e.target_user_id, e.target_membership_id) ==
               (org.id, users[0].id, target.user_id, target.id) for e in audit)
    assert target.updated_at.replace(tzinfo=timezone.utc) == NOW


def test_setup_owner_protections_and_rollback(fixture, monkeypatch):
    import services.organization_role_management as management
    s, org, users, members, outsider = fixture
    target = setup_pending(fixture)
    for status in ("suspended", "ended"):
        with pytest.raises(AuthorizationDenied):
            management.change_organization_membership_status(s, actor_user_id=users[0].id,
                organization_id=org.id, membership_id=members[0].id, new_status=status, at=NOW)
    with pytest.raises(AuthorizationDenied):
        grant_organization_role(s, actor_user_id=users[0].id, organization_id=org.id,
            target_membership_id=target.id, role="owner", at=NOW)
    with pytest.raises(AuthorizationDenied):
        grant_organization_role(s, actor_user_id=users[0].id, organization_id=org.id,
            target_membership_id=outsider.id, role="coach", at=NOW)
    def fail(*args, **kwargs):
        raise RuntimeError("audit failed")
    monkeypatch.setattr(management, "append_authorization_audit_event", fail)
    with pytest.raises(RuntimeError):
        grant_organization_role(s, actor_user_id=users[0].id, organization_id=org.id,
            target_membership_id=target.id, role="coach", at=NOW)
    assert s.scalar(select(models.OrganizationMembershipRole.id).where(
        models.OrganizationMembershipRole.organization_membership_id == target.id)) is None


def test_setup_bootstrap_workflow(fixture):
    import base64
    import hashlib
    import hmac
    import json
    from services.organization_owner_bootstrap import bootstrap_initial_owner
    from services.organization_role_management import change_organization_membership_status

    s, org, users, members, _ = fixture
    org.status = "setup_pending"
    # The fixture's active owner is removed before the synthetic initial bootstrap.
    owner = s.scalar(select(models.OrganizationMembershipRole).where(
        models.OrganizationMembershipRole.role == "owner"))
    s.delete(owner)
    members[0].status = "pending"
    members[1].status = "pending"
    s.commit()
    def encode(data):
        return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")
    payload = dict(organization_id=org.id, actor_user_id=users[0].id,
        target_membership_id=members[0].id, purpose="initial_owner_bootstrap",
        issued_at="2026-05-01T00:00:00Z", expires_at="2026-05-01T00:05:00Z",
        nonce=encode(bytes(range(32))))
    # NOW is midnight UTC.
    message = "v1." + encode(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode())
    key = b"synthetic-test-bootstrap-key-32-bytes"
    token = message + "." + encode(hmac.new(key, message.encode(), hashlib.sha256).digest())
    bootstrap_initial_owner(s, organization_id=org.id, actor_user_id=users[0].id,
        target_membership_id=members[0].id, authorization=token, verification_key=key, at=NOW)
    change_organization_membership_status(s, actor_user_id=users[0].id, organization_id=org.id,
        membership_id=members[1].id, new_status="active", at=NOW)
    role = grant_organization_role(s, actor_user_id=users[0].id, organization_id=org.id,
        target_membership_id=members[1].id, role="coach", at=NOW)
    target_role = grant_organization_role(s, actor_user_id=users[0].id, organization_id=org.id,
        target_membership_id=members[2].id, role="athlete", at=NOW)
    def assert_denied_while_active():
        for operation in (
            lambda: grant_organization_role(s, actor_user_id=users[1].id, organization_id=org.id,
                target_membership_id=members[2].id, role="read_only_staff", at=NOW),
            lambda: revoke_organization_role(s, actor_user_id=users[1].id, organization_id=org.id,
                role_grant_id=target_role.id, at=NOW),
            lambda: change_organization_membership_status(s, actor_user_id=users[1].id,
                organization_id=org.id, membership_id=members[2].id, new_status="suspended", at=NOW),
            lambda: resolve_organization_context(s, user_id=users[1].id, organization_id=org.id, at=NOW),
        ):
            with pytest.raises(AuthorizationDenied):
                operation()
        assert org.status == "setup_pending"
    assert_denied_while_active()
    revoke_organization_role(s, actor_user_id=users[0].id, organization_id=org.id,
                             role_grant_id=role.id, at=NOW)
    grant_organization_role(s, actor_user_id=users[0].id, organization_id=org.id,
        target_membership_id=members[1].id, role="administrator", at=NOW)
    assert_denied_while_active()
    assert org.status == "setup_pending"
    for user in users[:2]:
        with pytest.raises(AuthorizationDenied):
            resolve_organization_context(s, user_id=user.id, organization_id=org.id, at=NOW)
    with pytest.raises(AuthorizationDenied):
        grant_organization_role(s, actor_user_id=users[1].id, organization_id=org.id,
            target_membership_id=members[0].id, role="athlete", at=NOW)


def test_setup_post_lock_owner_invalidation_and_outer_rollback(fixture, monkeypatch):
    import services.organization_role_management as management
    s, org, users, members, _ = fixture
    target = setup_pending(fixture)
    s.commit()
    lock = management._lock_organization
    locked = []

    def lock_then_expire(session, organization_id):
        lock(session, organization_id)
        members[0].status = "suspended"
        session.flush()
        locked.append(True)

    monkeypatch.setattr(management, "_lock_organization", lock_then_expire)
    with pytest.raises(AuthorizationDenied):
        grant_organization_role(s, actor_user_id=users[0].id, organization_id=org.id,
            target_membership_id=target.id, role="coach", at=NOW)
    assert locked
    monkeypatch.undo()
    s.rollback()
    grant_organization_role(s, actor_user_id=users[0].id, organization_id=org.id,
        target_membership_id=target.id, role="coach", at=NOW)
    s.rollback()
    assert s.scalar(select(models.OrganizationMembershipRole.id).where(
        models.OrganizationMembershipRole.organization_membership_id == target.id)) is None
    assert s.scalar(select(models.AuthorizationAuditEvent.id)) is None


def test_setup_uses_post_lock_decision_time(fixture, monkeypatch):
    import services.organization_role_management as management
    s, org, users, members, _ = fixture
    target = setup_pending(fixture)
    members[0].effective_start_at = NOW + timedelta(seconds=1)
    s.flush()
    lock = management._lock_organization
    capture = management.capture_authorization_time
    locked = []

    def lock_then_mark(session, organization_id):
        lock(session, organization_id)
        locked.append(True)

    def capture_after_lock(at=None):
        assert locked
        return capture(NOW + timedelta(seconds=1) if at is None else at)

    monkeypatch.setattr(management, "_lock_organization", lock_then_mark)
    monkeypatch.setattr(management, "capture_authorization_time", capture_after_lock)
    role = grant_organization_role(s, actor_user_id=users[0].id, organization_id=org.id,
        target_membership_id=target.id, role="coach")
    assert role.granted_at.replace(tzinfo=timezone.utc) == NOW + timedelta(seconds=1)


def test_setup_owner_grant_cannot_be_revoked(fixture):
    s, org, users, _, _ = fixture
    setup_pending(fixture)
    owner = s.scalar(select(models.OrganizationMembershipRole).where(
        models.OrganizationMembershipRole.role == "owner"))
    with pytest.raises(AuthorizationDenied):
        revoke_organization_role(s, actor_user_id=users[0].id, organization_id=org.id,
                                 role_grant_id=owner.id, at=NOW)


def test_setup_cross_organization_all_operations(fixture):
    from services.organization_role_management import change_organization_membership_status
    s, org, users, _, outsider = fixture
    target = setup_pending(fixture)
    other = s.get(models.Organization, outsider.organization_id)
    other.status = "setup_pending"
    foreign = models.OrganizationMembershipRole(organization_id=other.id,
        organization_membership_id=outsider.id, role="coach", granted_at=NOW)
    s.add_all([foreign, models.OrganizationMembershipRole(organization_id=other.id,
        organization_membership_id=outsider.id, role="owner", granted_at=NOW)])
    local = models.OrganizationMembershipRole(organization_id=org.id,
        organization_membership_id=target.id, role="coach", granted_at=NOW)
    s.add(local)
    s.flush()
    for actor, member, grant_id in (
        (users[3].id, target.id, local.id), (users[0].id, outsider.id, foreign.id),
    ):
        with pytest.raises(AuthorizationDenied):
            grant_organization_role(s, actor_user_id=actor, organization_id=org.id,
                target_membership_id=member, role="athlete", at=NOW)
        with pytest.raises(AuthorizationDenied):
            revoke_organization_role(s, actor_user_id=actor, organization_id=org.id,
                role_grant_id=grant_id, at=NOW)
        with pytest.raises(AuthorizationDenied):
            change_organization_membership_status(s, actor_user_id=actor, organization_id=org.id,
                membership_id=member, new_status="suspended", at=NOW)
    assert local.status == foreign.status == "active"
    assert target.status == outsider.status == "active"
    assert s.scalar(select(models.AuthorizationAuditEvent.id)) is None


@pytest.mark.parametrize("operation", ["revoke", "membership"])
@pytest.mark.parametrize("failure", [True, False])
def test_setup_revocation_and_membership_rollback(fixture, monkeypatch, operation, failure):
    import services.organization_role_management as management
    s, org, users, _, _ = fixture
    target = setup_pending(fixture)
    role = grant_organization_role(s, actor_user_id=users[0].id, organization_id=org.id,
        target_membership_id=target.id, role="coach", at=NOW)
    role_id = role.id
    s.commit()

    def state():
        return tuple(tuple(tuple(getattr(row, c.key) for c in model.__table__.columns)
                           for row in s.scalars(select(model).order_by(model.id)))
                     for model in (models.OrganizationMembership, models.OrganizationMembershipRole,
                                   models.TeamStaffAssignment, models.AuthorizationAuditEvent))

    before = state()
    original = management.append_authorization_audit_event

    def audit(session, **kwargs):
        if failure and kwargs["event_type"] == (
            "role.revoked" if operation == "revoke" else "membership.status_changed"
        ):
            raise RuntimeError("audit failed")
        return original(session, **kwargs)

    monkeypatch.setattr(management, "append_authorization_audit_event", audit)

    def perform():
        if operation == "revoke":
            revoke_organization_role(s, actor_user_id=users[0].id, organization_id=org.id,
                                    role_grant_id=role_id, at=NOW)
        else:
            management.change_organization_membership_status(s, actor_user_id=users[0].id,
                organization_id=org.id, membership_id=target.id, new_status="suspended", at=NOW)

    if failure:
        with pytest.raises(RuntimeError, match="audit failed"):
            perform()
    else:
        perform()
        s.rollback()
    assert state() == before
