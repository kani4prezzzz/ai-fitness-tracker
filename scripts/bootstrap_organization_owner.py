"""Protected, explicitly invoked initial-owner operator command.

Linux deployment configuration is provisioned outside the repository at
/etc/ai-fitness-tracker/owner-bootstrap.json. It and its parent directories
must be root-owned and not group/world writable. Secret files must additionally
be readable only by their owner (root or the command's effective UID).

The approval JSON contains deployment, host, port, database, role, ca_file,
marker (a UUID), revision, key_file and credentials_file. The credentials JSON
contains host, port, database, role, sslmode and password. All file paths are
absolute. The fixed, externally provisioned marker query reads the singleton
row of deployment_control.database_identity (deployment_id, instance_id,
singleton). Provisioning and privileges are outside this command.

The operator role must not own or have write privileges over the marker, or
have unnecessary administrative privileges. Prevent untrusted users from
creating or replacing objects in public and other schemas used by the command.
Protect the approved CA file and its directory hierarchy from unauthorized
modification. The marker must distinguish the intended database instance from
restored or cloned databases.

Supply one authorization via an approved protected stdin channel. A pipe alone
does not authenticate its source or guarantee secrecy. Use a trusted delivery
mechanism. No authorization is issued here. The trusted deployment must
provision random key bytes separately. Actual PostgreSQL TLS, role privileges,
marker protection and concurrency require separate authorized verification.
"""

import argparse
from dataclasses import dataclass
from datetime import datetime, timezone
import json
import logging
import os
from pathlib import Path
import re
import stat
import sys
from uuid import UUID

from sqlalchemy import create_engine, event, text
from sqlalchemy.engine import URL
from sqlalchemy.orm import Session
from sqlalchemy.pool import NullPool

from services.owner_bootstrap_authorization import (
    MAX_AUTHORIZATION_LENGTH,
    verify_owner_bootstrap_authorization,
)

APPROVAL_FILE = "/etc/ai-fitness-tracker/owner-bootstrap.json"
EXPECTED_REVISION = "m2b1_001"
MAX_FILE_BYTES = 16384
_DEPLOYMENT = re.compile(r"[a-z0-9][a-z0-9_-]{0,62}", re.ASCII)
_HOST = re.compile(r"(?=.{1,253}\Z)[a-zA-Z0-9](?:[a-zA-Z0-9.-]*[a-zA-Z0-9])?", re.ASCII)
_IDENTIFIER = re.compile(r"[a-z_][a-z0-9_]{0,62}", re.ASCII)


class Rejected(ValueError):
    """A sanitized operator-command validation failure."""


class UsageError(ValueError):
    pass


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise UsageError("Invalid command usage.")


def _positive_id(value):
    if not re.fullmatch(r"[0-9]{1,10}", value, re.ASCII):
        raise argparse.ArgumentTypeError("Invalid identifier.")
    result = int(value)
    if not 0 < result <= 2147483647:
        raise argparse.ArgumentTypeError("Invalid identifier.")
    return result


def _parse_args(argv):
    parser = Parser(prog="python -m scripts.bootstrap_organization_owner",
                    allow_abbrev=False)
    parser.add_argument("--organization-id", required=True, type=_positive_id)
    parser.add_argument("--actor-user-id", required=True, type=_positive_id)
    parser.add_argument("--target-membership-id", required=True, type=_positive_id)
    parser.add_argument("--deployment", required=True)
    return parser.parse_args(argv)


def _read_authorization(stream):
    if stream.isatty():
        raise Rejected()
    raw = stream.read(MAX_AUTHORIZATION_LENGTH + 2)
    if not isinstance(raw, bytes):
        raise Rejected()
    if raw.endswith(b"\n"):
        raw = raw[:-1]
    if not raw or len(raw) > MAX_AUTHORIZATION_LENGTH:
        raise Rejected()
    if not re.fullmatch(rb"v1\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+", raw):
        raise Rejected()
    return raw.decode("ascii")


def _trusted_uid():
    return 0


def _check_directory(info):
    if (not stat.S_ISDIR(info.st_mode) or info.st_uid != _trusted_uid()
            or info.st_mode & 0o022):
        raise Rejected()


def _open_trusted_file(path, *, secret=False):
    # Walk directory descriptors without following symlinks. Validate and read
    # the same final descriptor, so pathname replacement cannot swap the file.
    if not isinstance(path, str) or not path.startswith("/"):
        raise Rejected()
    parts = path.split("/")[1:]
    if not parts or any(part in {"", ".", ".."} for part in parts):
        raise Rejected()
    directory = os.open("/", os.O_RDONLY | os.O_DIRECTORY)
    try:
        _check_directory(os.fstat(directory))
        for part in parts[:-1]:
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW,
                            dir_fd=directory)
            os.close(directory)
            directory = child
            _check_directory(os.fstat(directory))
        fd = os.open(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                     dir_fd=directory)
        try:
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode):
                raise Rejected()
            if secret:
                if info.st_uid not in {_trusted_uid(), os.geteuid()} or info.st_mode & 0o077:
                    raise Rejected()
            elif info.st_uid != _trusted_uid() or info.st_mode & 0o022:
                raise Rejected()
            return fd
        except BaseException:
            os.close(fd)
            raise
    finally:
        os.close(directory)


def _read_file(path, *, secret=False):
    fd = _open_trusted_file(path, secret=secret)
    with os.fdopen(fd, "rb") as handle:
        data = handle.read(MAX_FILE_BYTES + 1)
    if not data or len(data) > MAX_FILE_BYTES:
        raise Rejected()
    return data


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise Rejected()
        result[key] = value
    return result


def _json_file(path, *, secret=False):
    try:
        result = json.loads(_read_file(path, secret=secret).decode("utf-8"),
                            object_pairs_hook=_unique_pairs)
    except (ValueError, UnicodeError, RecursionError):
        raise Rejected() from None
    if type(result) is not dict:
        raise Rejected()
    return result


@dataclass(repr=False, frozen=True)
class Deployment:
    deployment: str
    host: str
    port: int
    database: str
    role: str
    ca_file: str
    marker: str
    password: str
    key: bytes


def _load_deployment(selection):
    if not isinstance(selection, str) or not _DEPLOYMENT.fullmatch(selection):
        raise Rejected()
    approval = _json_file(APPROVAL_FILE)
    if set(approval) != {"deployment", "host", "port", "database", "role", "ca_file",
                         "marker", "revision", "key_file", "credentials_file"}:
        raise Rejected()
    if (approval["deployment"] != selection or approval["revision"] != EXPECTED_REVISION
            or type(approval["port"]) is not int or not 1 <= approval["port"] <= 65535
            or not isinstance(approval["host"], str)
            or not _HOST.fullmatch(approval["host"])
            or any(not isinstance(approval[k], str) or not _IDENTIFIER.fullmatch(approval[k])
                   for k in ("database", "role"))):
        raise Rejected()
    try:
        marker = str(UUID(approval["marker"]))
    except (ValueError, TypeError, AttributeError):
        raise Rejected() from None
    if marker != approval["marker"]:
        raise Rejected()
    repository = Path(__file__).resolve().parents[1]
    for field in ("key_file", "credentials_file"):
        path = approval[field]
        if (not isinstance(path, str) or not os.path.isabs(path)
                or os.path.commonpath((str(repository), os.path.normpath(path))) == str(repository)):
            raise Rejected()
    credentials = _json_file(approval["credentials_file"], secret=True)
    if set(credentials) != {"host", "port", "database", "role", "sslmode", "password"}:
        raise Rejected()
    if (any(credentials[k] != approval[k] or type(credentials[k]) is not type(approval[k])
            for k in ("host", "port", "database", "role"))
            or credentials["sslmode"] != "verify-full"
            or not isinstance(credentials["password"], str) or not credentials["password"]
            or "\x00" in credentials["password"]):
        raise Rejected()
    # libpq opens this path later. Root-controlled, non-writable ancestors and
    # file protect it from unprivileged substitution.
    ca_fd = _open_trusted_file(approval["ca_file"])
    os.close(ca_fd)
    key = _read_file(approval["key_file"], secret=True)
    if len(key) < 32:
        raise Rejected()
    return Deployment(selection, approval["host"], approval["port"], approval["database"],
                      approval["role"], approval["ca_file"], marker,
                      credentials["password"], key)


def _check_driver_environment():
    # libpq environment options can change routing, authentication or TLS.
    if any(name.upper().startswith("PG") or name.upper() in {
        "SSL_CERT_FILE", "SSL_CERT_DIR", "OPENSSL_CONF"
    } for name in os.environ):
        raise Rejected()


def _make_engine(config):
    _check_driver_environment()
    url = URL.create("postgresql+psycopg", username=config.role, password=config.password,
                     host=config.host, port=config.port, database=config.database)
    engine = create_engine(url, echo=False, hide_parameters=True, poolclass=NullPool,
                           connect_args={"sslmode": "verify-full", "sslrootcert": config.ca_file,
                                         "gssencmode": "disable",
                                         "options": "-c search_path=pg_catalog,public"})
    attempted = False

    @event.listens_for(engine, "do_connect")
    def connect_once(dialect, connection_record, cargs, cparams):
        nonlocal attempted
        if attempted:
            raise Rejected()
        attempted = True

    return engine


def _verify_connection(connection, config):
    row = connection.execute(text(
        "SELECT pg_catalog.current_database(), session_user, current_user"
    )).one()
    if tuple(row) != (config.database, config.role, config.role):
        raise Rejected()
    marker = connection.execute(text(
        "SELECT deployment_id, instance_id::text FROM deployment_control.database_identity "
        "WHERE singleton = true"
    )).all()
    if len(marker) != 1 or tuple(marker[0]) != (config.deployment, config.marker):
        raise Rejected()
    revisions = connection.execute(text("SELECT version_num FROM public.alembic_version")).scalars().all()
    if revisions != [EXPECTED_REVISION]:
        raise Rejected()


def _usable(connection, transaction):
    if connection.closed or connection.invalidated or not transaction.is_active:
        raise Rejected()


def _cleanup(action):
    try:
        action()
    except BaseException:
        pass


def _execute(config, authorization, args):
    # Importing the existing models registers the application's base. No
    # application engine is used or connected, and no schema is created here.
    from services.organization_owner_bootstrap import bootstrap_initial_owner
    from services.organization_role_management import _require_valid_owner

    engine = connection = transaction = session = None
    committing = committed = False
    try:
        engine = _make_engine(config)
        connection = engine.connect()
        transaction = connection.begin()
        _verify_connection(connection, config)
        _usable(connection, transaction)
        # The connection owns the outer transaction. Session commits cannot
        # commit it, and session rollback propagates to it.
        session = Session(bind=connection, join_transaction_mode="rollback_only")
        bootstrap_initial_owner(session, organization_id=args.organization_id,
                                actor_user_id=args.actor_user_id,
                                target_membership_id=args.target_membership_id,
                                authorization=authorization, verification_key=config.key)
        session.flush()
        _usable(connection, transaction)
        _require_valid_owner(session, args.organization_id, datetime.now(timezone.utc))
        _usable(connection, transaction)
        committing = True
        transaction.commit()
        committed = True
        return 0
    except BaseException:
        if committed:
            return 0
        if transaction is not None:
            _cleanup(transaction.rollback)
        return 3 if committing else 1
    finally:
        if session is not None:
            _cleanup(session.close)
        if connection is not None:
            _cleanup(connection.close)
        if engine is not None:
            _cleanup(engine.dispose)


_MESSAGES = {
    0: "Owner bootstrap committed.",
    1: "Owner bootstrap rejected or failed before commit.",
    2: "Invalid command usage.",
    3: "Commit outcome uncertain. Reconcile ownership and audit history before retrying.",
}


def main(argv=None, *, stdin=None, stdout=None, stderr=None):
    stdin = sys.stdin.buffer if stdin is None else stdin
    stdout = sys.stdout if stdout is None else stdout
    stderr = sys.stderr if stderr is None else stderr
    try:
        args = _parse_args(argv)
    except UsageError:
        print(_MESSAGES[2], file=stderr)
        return 2
    # Driver/pool cleanup can log raw exceptions independently of our catches.
    # This dedicated command emits only the fixed messages below.
    previous_log_disable = logging.root.manager.disable
    logging.disable(sys.maxsize)
    try:
        config = _load_deployment(args.deployment)
        authorization = _read_authorization(stdin)
        verify_owner_bootstrap_authorization(
            authorization, organization_id=args.organization_id,
            actor_user_id=args.actor_user_id, target_membership_id=args.target_membership_id,
            verification_key=config.key, at=datetime.now(timezone.utc),
        )
        code = _execute(config, authorization, args)
    except BaseException:
        code = 1
    finally:
        logging.disable(previous_log_disable)
    print(_MESSAGES[code], file=stdout if code == 0 else stderr)
    return code


if __name__ == "__main__":
    sys.exit(main())
