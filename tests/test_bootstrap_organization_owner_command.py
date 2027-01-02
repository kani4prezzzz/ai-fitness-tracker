import base64
from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import io
import json
import os
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from sqlalchemy import create_engine, event, select, text
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

import models
from database import Base
from scripts import bootstrap_organization_owner as command

KEY = b"synthetic-test-key-not-a-deployment-secret"
MARKER = "12345678-1234-4234-8234-123456789abc"
ARGS = ["--organization-id", "1", "--actor-user-id", "1",
        "--target-membership-id", "2", "--deployment", "test"]


def encode(value):
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")


def token(**changes):
    now = datetime.now(timezone.utc).replace(microsecond=0)
    data = dict(organization_id=1, actor_user_id=1, target_membership_id=2,
                purpose="initial_owner_bootstrap",
                issued_at=(now - timedelta(seconds=1)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                expires_at=(now + timedelta(minutes=2)).strftime("%Y-%m-%dT%H:%M:%SZ"),
                nonce=encode(bytes(range(32))))
    data.update(changes)
    message = "v1." + encode(json.dumps(data, sort_keys=True, separators=(",", ":")).encode())
    return message + "." + encode(hmac.new(KEY, message.encode(), hashlib.sha256).digest())


def invoke(args=ARGS, raw=None, stream=None):
    out, err = io.StringIO(), io.StringIO()
    if stream is None:
        stream = io.BytesIO((token() + "\n").encode() if raw is None else raw)
    result = command.main(args, stdin=stream, stdout=out, stderr=err)
    return result, out.getvalue(), err.getvalue()


@pytest.fixture
def config():
    return command.Deployment("test", "db.example", 5432, "testdb", "operator",
                              "/trusted/ca", MARKER, "synthetic-password", KEY)


@pytest.fixture
def isolated(tmp_path, monkeypatch, config):
    path = tmp_path / "isolated.sqlite"
    engine = create_engine(f"sqlite:///{path}")

    @event.listens_for(engine, "connect")
    def foreign_keys(dbapi, _record):
        dbapi.execute("PRAGMA foreign_keys=ON")

    Base.metadata.create_all(engine)
    with Session(engine) as session:
        session.add_all([models.Organization(id=1, name="Test", slug="test"),
                         models.User(id=1, username="operator", password_hash="test"),
                         models.User(id=2, username="target", password_hash="test")])
        session.flush()
        session.add_all([models.OrganizationMembership(id=1, organization_id=1, user_id=1),
                         models.OrganizationMembership(id=2, organization_id=1, user_id=2)])
        session.commit()

    connections = []
    monkeypatch.setattr(command, "_load_deployment", lambda _: config)
    monkeypatch.setattr(command, "_make_engine", lambda _: engine)

    def verify(connection, _config):
        connections.append(connection)
        connection.execute(text("SELECT 1")).scalar_one()

    monkeypatch.setattr(command, "_verify_connection", verify)
    yield engine, path, connections
    engine.dispose()


def state(path):
    engine = create_engine(f"sqlite:///{path}")
    try:
        with Session(engine) as session:
            return (
                [(r.role, r.status) for r in session.scalars(select(models.OrganizationMembershipRole))],
                [r.event_type for r in session.scalars(select(models.AuthorizationAuditEvent))],
                session.get(models.OrganizationMembership, 2).status,
            )
    finally:
        engine.dispose()


@pytest.mark.parametrize("args", [[], ["--organization-id", "secret"], ARGS[:-2],
    [*ARGS, "--unexpected", "sensitive-value"],
    ["--organization-id", "0", *ARGS[2:]],
    ["--organization-id", "-1", *ARGS[2:]],
    ["--organization-id", "true", *ARGS[2:]],
    ["--organization-id", "1.2", *ARGS[2:]]])
def test_bad_arguments_sanitized(args):
    code, out, err = invoke(args=args)
    assert code == 2 and not out
    assert "secret" not in err and "sensitive-value" not in err


def test_interactive_rejected():
    class Terminal(io.BytesIO):
        def isatty(self):
            return True

    with pytest.raises(command.Rejected):
        command._read_authorization(Terminal(b"anything"))


@pytest.mark.parametrize("raw", [b"", b"\n", b"x", b"v1.a.b\r\n", b"v1.a.b\n\n",
    b"v1.a.b\nv1.c.d", b"v1.a.b trailing", b"v1.\xff.b", b"x" * 2051])
def test_invalid_input(raw, monkeypatch, config):
    monkeypatch.setattr(command, "_load_deployment", lambda _: config)
    engine = Mock(side_effect=RuntimeError("unexpected connection"))
    monkeypatch.setattr(command, "_make_engine", engine)
    code, out, err = invoke(raw=raw)
    engine.assert_not_called()
    assert code == 1 and not out and err == command._MESSAGES[1] + "\n"


@pytest.mark.parametrize("changes", [
    {"organization_id": 2}, {"actor_user_id": 2}, {"target_membership_id": 1},
    {"issued_at": "2000-01-01T00:00:00Z", "expires_at": "2000-01-01T00:01:00Z"},
    {"issued_at": "2099-01-01T00:00:00Z", "expires_at": "2099-01-01T00:01:00Z"},
])
def test_preliminary_verification_before_connection(changes, monkeypatch, config):
    monkeypatch.setattr(command, "_load_deployment", lambda _: config)
    engine = Mock(side_effect=RuntimeError("unexpected connection"))
    monkeypatch.setattr(command, "_make_engine", engine)
    signed = token(**changes)
    code, out, err = invoke(raw=signed.encode())
    engine.assert_not_called()
    assert code == 1 and not out and signed not in err


def test_invalid_signature_before_connection(monkeypatch, config):
    monkeypatch.setattr(command, "_load_deployment", lambda _: config)
    engine = Mock(side_effect=RuntimeError("unexpected connection"))
    monkeypatch.setattr(command, "_make_engine", engine)
    signed = token()
    message, _ = signed.rsplit(".", 1)
    code, out, err = invoke(raw=(message + "." + encode(bytes(32))).encode())
    engine.assert_not_called()
    assert code == 1 and not out and signed not in err


@pytest.fixture
def files(tmp_path, monkeypatch):
    # The test directory is not a deployment trust root. Preserve real
    # descriptor/file checks while substituting the directory trust check.
    monkeypatch.setattr(command, "_trusted_uid", os.geteuid)
    monkeypatch.setattr(command, "_check_directory", lambda info: None)
    key = tmp_path / "key"
    credentials = tmp_path / "credentials"
    approval = tmp_path / "approval"
    ca = tmp_path / "ca"
    key.write_bytes(KEY + b"\x00\n ")
    credentials.write_text(json.dumps(dict(host="db.example", port=5432, database="testdb",
        role="operator", sslmode="verify-full", password="synthetic-password")))
    approval.write_text(json.dumps(dict(deployment="test", host="db.example", port=5432,
        database="testdb", role="operator", ca_file=str(ca), marker=MARKER,
        revision=command.EXPECTED_REVISION, key_file=str(key), credentials_file=str(credentials))))
    ca.write_text("synthetic CA")
    for path in (key, credentials, approval, ca):
        path.chmod(0o600)
    monkeypatch.setattr(command, "APPROVAL_FILE", str(approval))
    return SimpleNamespace(key=key, credentials=credentials, approval=approval, ca=ca)


def test_raw_key_and_independent_approval(files, monkeypatch):
    loaded = command._load_deployment("test")
    assert loaded.key == KEY + b"\x00\n "
    assert "synthetic-password" not in repr(loaded) and repr(KEY) not in repr(loaded)
    with pytest.raises(command.Rejected):
        command._load_deployment("other")
    data = json.loads(files.credentials.read_text())
    data["host"] = "other.example"
    files.credentials.write_text(json.dumps(data))
    with pytest.raises(command.Rejected):
        command._load_deployment("test")


@pytest.mark.parametrize("case", ["missing", "empty", "short", "permissions", "symlink"])
def test_key_file_rejected(files, case):
    if case == "missing":
        files.key.unlink()
    elif case == "empty":
        files.key.write_bytes(b"")
    elif case == "short":
        files.key.write_bytes(b"x" * 31)
    elif case == "permissions":
        files.key.chmod(0o644)
    else:
        original = files.key.with_name("original")
        files.key.rename(original)
        files.key.symlink_to(original)
    with pytest.raises((command.Rejected, OSError)):
        command._load_deployment("test")


def test_untrusted_directory_and_file_owner_rejected(monkeypatch):
    info = SimpleNamespace(st_mode=0o40777, st_uid=0)
    with pytest.raises(command.Rejected):
        command._check_directory(info)
    monkeypatch.setattr(command, "_trusted_uid", lambda: 12345)
    with pytest.raises(command.Rejected):
        command._check_directory(SimpleNamespace(st_mode=0o40755, st_uid=0))


@pytest.mark.parametrize("field,value", [
    ("sslmode", "require"), ("port", 5433), ("database", "other"),
    ("role", "other"), ("host", "other.example"), ("password", ""),
    ("service", "alternate"), ("hostaddr", "127.0.0.1"),
])
def test_connection_overrides_rejected(files, field, value):
    data = json.loads(files.credentials.read_text())
    data[field] = value
    files.credentials.write_text(json.dumps(data))
    with pytest.raises(command.Rejected):
        command._load_deployment("test")


@pytest.mark.parametrize("name", ["PGHOST", "PGSERVICE", "PGOPTIONS", "SSL_CERT_FILE"])
def test_driver_environment_rejected(monkeypatch, name):
    monkeypatch.setenv(name, "untrusted")
    with pytest.raises(command.Rejected):
        command._check_driver_environment()


def test_success_and_replay(isolated, monkeypatch):
    _engine, path, connections = isolated
    import services.organization_owner_bootstrap as bootstrap
    original = bootstrap.bootstrap_initial_owner
    seen = []

    def checked(session, **kwargs):
        seen.append(session.connection())
        return original(session, **kwargs)

    monkeypatch.setattr(bootstrap, "bootstrap_initial_owner", checked)
    code, out, err = invoke()
    assert (code, out, err) == (0, command._MESSAGES[0] + "\n", "")
    assert len(seen) == len(connections) == 1
    assert seen[0] is connections[0]
    roles, events, status = state(path)
    assert roles == [("owner", "active")] and status == "active"
    assert "ownership.bootstrapped" in events
    assert invoke()[0] == 1
    assert state(path) == (roles, events, status)


def test_audit_failure_rolls_back(isolated, monkeypatch):
    import services.organization_owner_bootstrap as bootstrap
    original = bootstrap.append_authorization_audit_event

    def fail(session, **kwargs):
        result = original(session, **kwargs)
        if kwargs["event_type"] == "ownership.bootstrapped":
            raise RuntimeError("synthetic sensitive error")
        return result

    monkeypatch.setattr(bootstrap, "append_authorization_audit_event", fail)
    code, out, err = invoke()
    assert code == 1 and not out and "sensitive" not in err
    assert state(isolated[1]) == ([], [], "pending")


@pytest.mark.parametrize("exception", [RuntimeError, KeyboardInterrupt])
def test_commit_failure_uncertain_no_retry(isolated, monkeypatch, exception):
    engine, path, connections = isolated
    calls = []

    @event.listens_for(engine, "commit")
    def fail_commit(_connection):
        calls.append(1)
        raise exception("synthetic secret")

    code, out, err = invoke()
    assert code == 3 and not out and "secret" not in err and calls == [1]
    assert len(connections) == 1
    assert state(path) == ([], [], "pending")


def test_precommit_interruption_rolls_back(isolated, monkeypatch):
    import services.organization_owner_bootstrap as bootstrap

    def interrupted(*args, **kwargs):
        raise KeyboardInterrupt()

    monkeypatch.setattr(bootstrap, "bootstrap_initial_owner", interrupted)
    assert invoke()[0] == 1
    assert state(isolated[1]) == ([], [], "pending")


def test_cleanup_failure_preserves_confirmed_commit(isolated, monkeypatch):
    engine, path, _ = isolated

    class Wrapped:
        def connect(self):
            return engine.connect()

        def dispose(self):
            raise RuntimeError("secret cleanup failure")

    monkeypatch.setattr(command, "_make_engine", lambda _: Wrapped())
    code, out, err = invoke()
    assert code == 0 and not err and "secret" not in out
    assert state(path)[0] == [("owner", "active")]


@pytest.mark.parametrize("failure", ["identity", "invalidation"])
def test_identity_or_connection_failure_prevents_bootstrap(isolated, monkeypatch, failure):
    import services.organization_owner_bootstrap as bootstrap
    forbidden = Mock(side_effect=RuntimeError("unexpected bootstrap"))
    monkeypatch.setattr(bootstrap, "bootstrap_initial_owner", forbidden)
    engine = Mock(wraps=command._make_engine)
    monkeypatch.setattr(command, "_make_engine", engine)
    checkouts = []
    verifications = []
    event.listen(isolated[0], "checkout", lambda *args: checkouts.append(1))

    def reject(connection, _config):
        verifications.append(connection)
        if failure == "invalidation":
            connection.invalidate()
        else:
            raise RuntimeError("synthetic sensitive configuration")

    monkeypatch.setattr(command, "_verify_connection", reject)
    code, out, err = invoke()
    forbidden.assert_not_called()
    engine.assert_called_once()
    assert len(checkouts) == 1
    assert len(verifications) == 1
    assert code == 1 and not out and "sensitive" not in err
    assert state(isolated[1]) == ([], [], "pending")


@pytest.mark.parametrize("database,role,marker,revisions", [
    ("wrong", "operator", [("test", MARKER)], [command.EXPECTED_REVISION]),
    ("testdb", "wrong", [("test", MARKER)], [command.EXPECTED_REVISION]),
    ("testdb", "operator", [], [command.EXPECTED_REVISION]),
    ("testdb", "operator", [("test", "wrong")], [command.EXPECTED_REVISION]),
    ("testdb", "operator", [("test", MARKER)], []),
    ("testdb", "operator", [("test", MARKER)], ["wrong"]),
    ("testdb", "operator", [("test", MARKER)], [command.EXPECTED_REVISION] * 2),
])
def test_identity_and_revision_checks(config, database, role, marker, revisions):
    class Result:
        def __init__(self, rows):
            self.rows = rows

        def one(self):
            return self.rows[0]

        def all(self):
            return self.rows

        def scalars(self):
            return self

    class Connection:
        def execute(self, statement):
            sql = str(statement)
            if "current_database" in sql:
                return Result([(database, role, role)])
            if "database_identity" in sql:
                return Result(marker)
            if "alembic_version" in sql:
                return Result(revisions)
            raise AssertionError()

    with pytest.raises(command.Rejected):
        command._verify_connection(Connection(), config)


def test_valid_identity_mock(config):
    class Result:
        def __init__(self, rows):
            self.rows = rows

        def one(self):
            return self.rows[0]

        def all(self):
            return self.rows

        def scalars(self):
            return self

    class Connection:
        def execute(self, statement):
            sql = str(statement)
            if "current_database" in sql:
                return Result([("testdb", "operator", "operator")])
            if "database_identity" in sql:
                return Result([("test", MARKER)])
            if "alembic_version" in sql:
                return Result([command.EXPECTED_REVISION])
            raise AssertionError()

    command._verify_connection(Connection(), config)


def test_missing_approval_and_repository_secret_rejected(files, monkeypatch):
    files.approval.unlink()
    with pytest.raises(OSError):
        command._load_deployment("test")
    files.approval.write_text(json.dumps(dict(
        deployment="test", host="db.example", port=5432, database="testdb",
        role="operator", ca_file=str(files.ca), marker=MARKER,
        revision=command.EXPECTED_REVISION,
        key_file=str(Path(command.__file__).resolve()), credentials_file=str(files.credentials),
    )))
    with pytest.raises(command.Rejected):
        command._load_deployment("test")


def test_missing_or_unapproved_deployment_never_connects(files, monkeypatch):
    engine = Mock(side_effect=RuntimeError("unexpected connection"))
    monkeypatch.setattr(command, "_make_engine", engine)
    assert invoke(args=[*ARGS[:-1], "unknown"])[0] == 1
    assert invoke(args=ARGS[:-2])[0] == 2
    files.approval.unlink()
    assert invoke()[0] == 1
    engine.assert_not_called()


def test_engine_uses_only_approved_postgres_configuration(config, monkeypatch):
    for name in list(os.environ):
        if name.upper().startswith("PG") or name.upper() in {
            "SSL_CERT_FILE", "SSL_CERT_DIR", "OPENSSL_CONF"
        }:
            monkeypatch.delenv(name)
    monkeypatch.setenv("DATABASE_URL", "postgresql://untrusted/other")
    captured = {}
    fake_engine = object()
    callbacks = []

    def make(url, **kwargs):
        captured.update(url=url, **kwargs)
        return fake_engine

    registrations = []

    def listens_for(engine, name):
        registrations.append((engine, name))

        def register(callback):
            callbacks.append(callback)
            return callback

        return register

    monkeypatch.setattr(command, "create_engine", make)
    monkeypatch.setattr(command.event, "listens_for", listens_for)
    assert command._make_engine(config) is fake_engine
    assert captured["url"].drivername == "postgresql+psycopg"
    assert captured["url"].host == config.host
    assert captured["url"].port == config.port
    assert captured["url"].database == config.database
    assert captured["url"].username == config.role
    assert captured["url"].password == config.password
    assert captured["connect_args"] == {
        "sslmode": "verify-full",
        "sslrootcert": config.ca_file,
        "gssencmode": "disable",
        "options": "-c search_path=pg_catalog,public",
    }
    assert captured["poolclass"] is NullPool
    assert captured["hide_parameters"] is True and captured["echo"] is False
    assert registrations == [(fake_engine, "do_connect")]
    assert len(callbacks) == 1
    callbacks[0](None, None, None, None)
    with pytest.raises(command.Rejected):
        callbacks[0](None, None, None, None)


def test_commit_once_and_no_success_before_acknowledgment(isolated, monkeypatch):
    engine, path, _ = isolated
    out, err = io.StringIO(), io.StringIO()
    commits = []
    output_at_commit = []

    @event.listens_for(engine, "commit")
    def observe(_connection):
        output_at_commit.append((out.getvalue(), err.getvalue()))
        commits.append(1)

    code = command.main(ARGS, stdin=io.BytesIO(token().encode()), stdout=out, stderr=err)
    assert code == 0 and commits == [1]
    assert output_at_commit == [("", "")]
    assert out.getvalue() == command._MESSAGES[0] + "\n"
    assert state(path)[0] == [("owner", "active")]


def test_authenticated_and_effective_roles_are_both_checked(config):
    class Result:
        def one(self):
            return ("testdb", "operator", "other")

    class Connection:
        def execute(self, _statement):
            return Result()

    with pytest.raises(command.Rejected):
        command._verify_connection(Connection(), config)


def test_secret_errors_never_print_values(monkeypatch, config):
    signed = token()

    def fail(_selection):
        raise RuntimeError(f"{signed} {config.password} {config.key!r}")

    monkeypatch.setattr(command, "_load_deployment", fail)
    code, out, err = invoke(raw=signed.encode())
    assert code == 1 and not out
    assert err == command._MESSAGES[1] + "\n"
    assert signed not in err and config.password not in err


def test_unreadable_key_fails_closed(files, monkeypatch):
    original = os.open

    def deny(path, *args, **kwargs):
        if path == files.key.name:
            raise PermissionError("synthetic private path")
        return original(path, *args, **kwargs)

    monkeypatch.setattr(command.os, "open", deny)
    with pytest.raises(PermissionError):
        command._load_deployment("test")


def test_foreign_key_file_owner_rejected(files, monkeypatch):
    original = os.fstat
    key_inode = files.key.stat().st_ino

    def foreign_owner(fd):
        info = original(fd)
        if info.st_ino == key_inode:
            return SimpleNamespace(st_mode=info.st_mode, st_uid=os.geteuid() + 12345)
        return info

    monkeypatch.setattr(command.os, "fstat", foreign_owner)
    with pytest.raises(command.Rejected):
        command._load_deployment("test")


def test_symlinked_secret_directory_rejected(files, tmp_path):
    actual = tmp_path / "actual"
    actual.mkdir()
    (actual / "key").write_bytes(KEY)
    (actual / "key").chmod(0o600)
    link = tmp_path / "link"
    link.symlink_to(actual, target_is_directory=True)
    with pytest.raises((command.Rejected, OSError)):
        command._read_file(str(link / "key"), secret=True)


def test_driver_logging_suppressed_and_restored(monkeypatch, caplog):
    import logging

    previous = logging.root.manager.disable

    def fail(_selection):
        logging.getLogger("sqlalchemy.pool").error("synthetic secret")
        raise RuntimeError("synthetic secret")

    monkeypatch.setattr(command, "_load_deployment", fail)
    assert invoke()[0] == 1
    assert "synthetic secret" not in caplog.text
    assert logging.root.manager.disable == previous
