from datetime import datetime, timedelta, timezone
import base64
import hashlib
import hmac
import json

import pytest
from sqlalchemy import create_engine, event, select
from sqlalchemy.orm import Session

import models
from database import Base
from services.authorization_audit import AuditValidationError, append_authorization_audit_event
from services.organization_authorization import AuthorizationDenied, resolve_organization_context
from services.organization_owner_bootstrap import bootstrap_initial_owner
from services.owner_bootstrap_authorization import BootstrapAuthorizationError

NOW = datetime(2026, 5, 1, 12, tzinfo=timezone.utc)
KEY = b"synthetic-bootstrap-test-key-only-32-bytes"


def encode(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def authorization(org=1, actor=1, target=2, nonce=bytes(range(32))):
    payload = {
        "organization_id": org, "actor_user_id": actor, "target_membership_id": target,
        "purpose": "initial_owner_bootstrap", "issued_at": "2026-05-01T12:00:00Z",
        "expires_at": "2026-05-01T12:05:00Z", "nonce": encode(nonce),
    }
    body = encode(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode())
    message = f"v1.{body}"
    return f"{message}.{encode(hmac.new(KEY, message.encode(), hashlib.sha256).digest())}"


@pytest.fixture
def fixture():
    engine = create_engine("sqlite://")

    @event.listens_for(engine, "connect")
    def foreign_keys(connection, _):
        connection.execute("PRAGMA foreign_keys=ON")

    Base.metadata.create_all(engine)
    with Session(engine) as s:
        s.add_all([models.Organization(id=1, name="SEMO", slug="semo"),
                   models.Organization(id=2, name="Other", slug="other")])
        s.add_all(models.User(id=i, username=f"user{i}", password_hash="test") for i in range(1, 4))
        s.flush()
        s.add_all([
            models.OrganizationMembership(id=1, organization_id=1, user_id=1),
            models.OrganizationMembership(id=2, organization_id=1, user_id=2),
            models.OrganizationMembership(id=3, organization_id=2, user_id=3),
        ])
        s.commit()
        yield s
    engine.dispose()


def bootstrap(s, actor=1, target=2, org=1, token=None, at=NOW):
    return bootstrap_initial_owner(s, organization_id=org, actor_user_id=actor,
        target_membership_id=target, authorization=token if token is not None else authorization(org, actor, target),
        verification_key=KEY, at=at)


def events(s):
    return s.scalars(select(models.AuthorizationAuditEvent).order_by(models.AuthorizationAuditEvent.id)).all()


def snapshot(s, model):
    return [tuple(getattr(row, column.key) for column in model.__table__.columns)
            for row in s.scalars(select(model).order_by(model.id))]


def utc(value):
    return value.replace(tzinfo=timezone.utc) if value is not None and value.tzinfo is None else value


@pytest.mark.parametrize("status", ["pending", "active"])
@pytest.mark.parametrize("target", [1, 2])
def test_bootstrap_and_replay(fixture, status, target):
    s = fixture
    member = s.get(models.OrganizationMembership, target)
    member.status = status
    member.effective_start_at = NOW - timedelta(days=1)
    s.commit()
    owner = bootstrap(s, target=target)
    assert member.status == "active"
    assert utc(member.effective_start_at) == NOW - timedelta(days=1)
    assert member.effective_end_at is None
    assert (owner.organization_id, owner.role, owner.status) == (1, "owner", "active")
    assert utc(owner.granted_at) == utc(owner.effective_start_at) == NOW
    assert len(s.scalars(select(models.OrganizationMembershipRole).where(
        models.OrganizationMembershipRole.organization_id == 1,
        models.OrganizationMembershipRole.role == "owner")).all()) == 1
    assert owner.organization_membership_id == target
    assert owner.granted_by_user_id == 1
    assert owner.effective_end_at is None
    assert owner.granted_at == owner.effective_start_at
    assert s.get(models.Organization, 1).status == "setup_pending"
    assert [e.event_type for e in events(s)] == (
        (["membership.status_changed"] if status == "pending" else [])
        + ["role.granted", "ownership.bootstrapped"])
    for e in events(s):
        assert e.occurred_at.replace(tzinfo=timezone.utc) == NOW
        assert (e.actor_user_id, e.target_user_id, e.target_membership_id) == (1, target, target)
    s.commit()
    for token in (authorization(target=target), authorization(target=target, nonce=b"x" * 32)):
        with pytest.raises(AuthorizationDenied):
            bootstrap(s, target=target, token=token)
    with pytest.raises(AuthorizationDenied):
        resolve_organization_context(s, user_id=target, organization_id=1, at=NOW)
    if target != 1:
        assert s.get(models.OrganizationMembership, 1).status == "pending"
        assert s.scalar(select(models.OrganizationMembershipRole.id).where(
            models.OrganizationMembershipRole.organization_membership_id == 1)) is None


@pytest.mark.parametrize("case", [
    "invalid", "org_binding", "actor_binding", "target_binding", "expired",
    "active_org", "operator_missing", "target_missing", "cross_target",
    "suspended", "ended", "future", "end",
])
def test_rejections(fixture, case):
    s = fixture
    kwargs = {}
    if case == "invalid":
        kwargs["token"] = "invalid"
    elif case == "org_binding":
        kwargs["token"] = authorization(org=2)
    elif case == "actor_binding":
        kwargs["token"] = authorization(actor=2)
    elif case == "target_binding":
        kwargs["token"] = authorization(target=1)
    elif case == "expired":
        kwargs["at"] = NOW + timedelta(minutes=5)
    elif case == "active_org":
        s.get(models.Organization, 1).status = "active"
    elif case == "operator_missing":
        kwargs["actor"] = 3
    elif case == "target_missing":
        kwargs["target"] = 999
    elif case == "cross_target":
        kwargs["target"] = 3
    elif case in {"suspended", "ended"}:
        s.get(models.OrganizationMembership, 2).status = case
    elif case == "future":
        s.get(models.OrganizationMembership, 2).effective_start_at = NOW + timedelta(seconds=1)
    else:
        s.get(models.OrganizationMembership, 2).effective_end_at = NOW + timedelta(days=1)
    s.flush()
    with pytest.raises((AuthorizationDenied, BootstrapAuthorizationError)):
        bootstrap(s, **kwargs)
    assert not events(s)
    assert s.scalar(select(models.OrganizationMembershipRole.id)) is None


@pytest.mark.parametrize("status", ["active", "revoked", "ended"])
def test_owner_history_blocks_bootstrap(fixture, status):
    s = fixture
    s.add(models.OrganizationMembershipRole(organization_id=1, organization_membership_id=1,
        role="owner", status=status, granted_at=NOW,
        revoked_at=NOW if status == "revoked" else None,
        ended_at=NOW if status == "ended" else None))
    s.flush()
    with pytest.raises(AuthorizationDenied, match="history"):
        bootstrap(s)
    assert not events(s)


@pytest.mark.parametrize("kind", ["new", "dirty", "deleted"])
def test_dirty_session_preserved(fixture, kind):
    s = fixture
    obj = s.get(models.OrganizationMembership, 3)
    if kind == "new":
        pending = models.User(username="pending", password_hash="test")
        s.add(pending)
    elif kind == "dirty":
        obj.status = "suspended"
    else:
        s.delete(obj)
    with pytest.raises(ValueError, match="pending ORM"):
        bootstrap(s)
    assert (bool(s.new), bool(s.dirty), bool(s.deleted)) == {
        "new": (True, False, False), "dirty": (False, True, False),
        "deleted": (False, False, True),
    }[kind]


def test_expiration_after_lock(fixture, monkeypatch):
    import services.organization_owner_bootstrap as service
    original = service._lock_organization
    locked = []

    def lock(s, org):
        original(s, org)
        locked.append(True)

    monkeypatch.setattr(service, "_lock_organization", lock)
    monkeypatch.setattr(service, "capture_authorization_time",
        lambda at: NOW + timedelta(minutes=5) if locked else NOW)
    with pytest.raises(BootstrapAuthorizationError):
        bootstrap(fixture, at=None)
    assert locked and not events(fixture)


def seed_stale(s):
    s.add_all([models.Team(id=1, name="Track", invite_code="track", coach_id=1, organization_id=1),
               models.Team(id=2, name="Other", invite_code="other", coach_id=3, organization_id=2),
               models.Team(id=3, name="Field", invite_code="field", coach_id=1, organization_id=1)])
    s.flush()
    s.add_all([
        models.OrganizationMembershipRole(organization_id=1, organization_membership_id=2,
            role="coach", effective_start_at=NOW + timedelta(days=1), granted_at=NOW),
        models.OrganizationMembershipRole(organization_id=2, organization_membership_id=3,
            role="athlete", granted_at=NOW),
        models.OrganizationMembershipRole(organization_id=1, organization_membership_id=2,
            role="assistant_coach", effective_end_at=NOW - timedelta(days=1),
            granted_at=NOW - timedelta(days=2)),
        models.OrganizationMembershipRole(organization_id=1, organization_membership_id=2,
            role="athlete", status="revoked", granted_at=NOW - timedelta(days=2),
            revoked_at=NOW - timedelta(days=1)),
        models.OrganizationMembershipRole(organization_id=1, organization_membership_id=1,
            role="read_only_staff", granted_at=NOW),
        models.TeamStaffAssignment(organization_id=1, organization_membership_id=2, team_id=1,
            status="active", effective_end_at=NOW - timedelta(days=1),
            can_view_private_coach_notes=True, can_verify_performance_records=True,
            created_at=NOW - timedelta(days=2), updated_at=NOW - timedelta(days=2)),
        models.TeamStaffAssignment(organization_id=2, organization_membership_id=3, team_id=2,
            status="active", created_at=NOW, updated_at=NOW),
        models.TeamStaffAssignment(organization_id=1, organization_membership_id=2, team_id=3,
            status="active", effective_start_at=NOW + timedelta(days=1),
            can_view_private_coach_notes=True, can_verify_performance_records=True,
            created_at=NOW, updated_at=NOW),
        models.TeamStaffAssignment(organization_id=1, organization_membership_id=2, team_id=1,
            status="ended", ended_at=NOW - timedelta(days=1),
            can_view_private_coach_notes=True, created_at=NOW - timedelta(days=2),
            updated_at=NOW - timedelta(days=1)),
        models.TeamStaffAssignment(organization_id=1, organization_membership_id=1, team_id=1,
            status="active", can_verify_performance_records=True, created_at=NOW, updated_at=NOW),
    ])
    s.commit()


def test_stale_privileges_and_unrelated_records(fixture):
    s = fixture
    seed_stale(s)
    roles_before = snapshot(s, models.OrganizationMembershipRole)
    staff_before = snapshot(s, models.TeamStaffAssignment)
    operator_before = tuple(getattr(s.get(models.OrganizationMembership, 1), c.key)
                            for c in models.OrganizationMembership.__table__.columns)
    bootstrap(s)
    roles = s.scalars(select(models.OrganizationMembershipRole).order_by(
        models.OrganizationMembershipRole.id)).all()
    assert [(r.organization_id, r.role, r.status) for r in roles] == [
        (1, "coach", "ended"), (2, "athlete", "active"),
        (1, "assistant_coach", "ended"), (1, "athlete", "revoked"),
        (1, "read_only_staff", "active"), (1, "owner", "active")]
    assert utc(roles[0].ended_at) == utc(roles[2].ended_at) == NOW
    assert utc(roles[-1].granted_at) == utc(roles[-1].effective_start_at) == NOW
    roles_after = snapshot(s, models.OrganizationMembershipRole)
    for index in (1, 3, 4):
        assert roles_after[index] == roles_before[index]
    staff = s.scalars(select(models.TeamStaffAssignment).order_by(models.TeamStaffAssignment.id)).all()
    assert staff[0].status == "ended" and staff[1].status == "active"
    assert staff[0].can_view_private_coach_notes and staff[0].can_verify_performance_records
    assert staff[0].ended_at.replace(tzinfo=timezone.utc) == NOW
    assert staff[2].status == "ended" and utc(staff[2].ended_at) == NOW
    for assignment in (staff[0], staff[2]):
        assert utc(assignment.updated_at) == NOW
        assert assignment.can_view_private_coach_notes and assignment.can_verify_performance_records
    staff_after = snapshot(s, models.TeamStaffAssignment)
    for index in (1, 3, 4):
        assert staff_after[index] == staff_before[index]
    assert tuple(getattr(s.get(models.OrganizationMembership, 1), c.key)
                 for c in models.OrganizationMembership.__table__.columns) == operator_before
    assert utc(s.get(models.OrganizationMembership, 2).updated_at) == NOW
    assert [e.event_type for e in events(s)] == [
        "role.ended", "role.ended", "team_staff_assignment.ended",
        "team_staff_assignment.ended", "membership.status_changed",
        "role.granted", "ownership.bootstrapped"]
    assert all(e.occurred_at.replace(tzinfo=timezone.utc) == NOW for e in events(s))


@pytest.mark.parametrize("stage", [
    "role.ended", "team_staff_assignment.ended", "membership.status_changed",
    "role.granted", "ownership.bootstrapped", "invariant",
])
def test_failure_rolls_back_everything(fixture, monkeypatch, stage):
    import services.organization_owner_bootstrap as service
    s = fixture
    seed_stale(s)
    tracked = (models.OrganizationMembership, models.OrganizationMembershipRole,
               models.TeamStaffAssignment, models.AuthorizationAuditEvent)
    before = {model: snapshot(s, model) for model in tracked}
    original = service.append_authorization_audit_event

    def audit(session, **kwargs):
        if kwargs["event_type"] == stage:
            raise AuditValidationError("synthetic failure")
        return original(session, **kwargs)

    def fail_invariant(*args):
        raise AuthorizationDenied("synthetic failure")

    monkeypatch.setattr(service, "append_authorization_audit_event", audit)
    if stage == "invariant":
        monkeypatch.setattr(service, "_require_valid_owner", fail_invariant)
    with pytest.raises((AuditValidationError, AuthorizationDenied)):
        bootstrap(s)
    assert s.get(models.OrganizationMembership, 2).status == "pending"
    assert s.scalar(select(models.TeamStaffAssignment.status).where(
        models.TeamStaffAssignment.organization_id == 1)) == "active"
    assert not events(s)
    for model in tracked:
        assert snapshot(s, model) == before[model]
    assert s.scalar(select(models.OrganizationMembershipRole.id).where(
        models.OrganizationMembershipRole.organization_id == 1,
        models.OrganizationMembershipRole.role == "owner")) is None
    monkeypatch.undo()
    assert bootstrap(s).role == "owner"


def test_outer_rollback_and_retry(fixture):
    s = fixture
    bootstrap(s)
    s.rollback()
    assert not events(s)
    assert s.scalar(select(models.OrganizationMembershipRole.id).where(
        models.OrganizationMembershipRole.organization_id == 1,
        models.OrganizationMembershipRole.role == "owner")) is None
    assert s.get(models.OrganizationMembership, 2).status == "pending"
    assert bootstrap(s).role == "owner"


def test_bootstrap_audit_validation(fixture):
    s = fixture
    args = dict(organization_id=1, actor_user_id=1, event_type="ownership.bootstrapped",
                target_user_id=2, target_membership_id=2)
    for changes in [
        {"target_user_id": None}, {"target_membership_id": None},
        {"target_user_id": 1}, {"after_data": None},
        {"after_data": {"owner_membership_id": 1}},
        {"after_data": {"owner_membership_id": 2, "token": "secret"}},
        {"before_data": {"owner_membership_id": 1}},
        {"before_data": {"password": "secret"}},
    ]:
        with pytest.raises(AuditValidationError):
            append_authorization_audit_event(s, **{
                **args, "after_data": {"owner_membership_id": 2}, **changes})
    assert not events(s)
