import importlib.util
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
import sqlite3

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import (
    Column,
    ForeignKey,
    Integer,
    MetaData,
    String,
    Table,
    create_engine,
    event,
    inspect,
    select,
    text,
)
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session
import pytest

import models
from database import Base


ROOT = Path(__file__).resolve().parents[1]
MIGRATION_PATH = ROOT / "alembic" / "versions" / "0005_organization_schema.py"
SPEC = importlib.util.spec_from_file_location("organization_schema_migration", MIGRATION_PATH)
organization_migration = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(organization_migration)
BACKFILL_PATH = ROOT / "alembic" / "versions" / "0006_semo_organization_backfill.py"
BACKFILL_SPEC = importlib.util.spec_from_file_location(
    "semo_organization_backfill_migration", BACKFILL_PATH
)
semo_backfill_migration = importlib.util.module_from_spec(BACKFILL_SPEC)
BACKFILL_SPEC.loader.exec_module(semo_backfill_migration)
AUTHORIZATION_PATH = ROOT / "alembic" / "versions" / "0007_organization_authorization_foundation.py"
AUTHORIZATION_SPEC = importlib.util.spec_from_file_location(
    "organization_authorization_foundation_migration", AUTHORIZATION_PATH
)
authorization_migration = importlib.util.module_from_spec(AUTHORIZATION_SPEC)
AUTHORIZATION_SPEC.loader.exec_module(authorization_migration)


@pytest.fixture
def db_session():
    engine = create_engine("sqlite://")

    @event.listens_for(engine, "connect")
    def enable_sqlite_foreign_keys(connection, _record):
        cursor = connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()

    Base.metadata.create_all(bind=engine)
    with Session(engine) as session:
        yield session
    Base.metadata.drop_all(bind=engine)
    engine.dispose()


def create_user(session, username="athlete"):
    user = models.User(username=username, password_hash="test-hash")
    session.add(user)
    session.flush()
    return user


def test_organization_creation_defaults_to_setup_pending(db_session):
    organization = models.Organization(name="Southeast Missouri State University", slug="semo")
    db_session.add(organization)
    db_session.commit()

    stored = db_session.scalar(
        select(models.Organization).where(models.Organization.slug == "semo")
    )
    assert stored is not None
    assert stored.status == "setup_pending"
    assert stored.created_at is not None
    assert stored.updated_at is not None


@pytest.mark.parametrize("slug", ["semo", "georgia-tech", "college123"])
def test_organization_accepts_valid_slug_formats(db_session, slug):
    db_session.add(models.Organization(name="Valid organization", slug=slug))
    db_session.commit()
    assert db_session.scalar(
        select(models.Organization).where(models.Organization.slug == slug)
    ) is not None


@pytest.mark.parametrize(
    "slug",
    ["SEMO", "semo track", "semo_athletics", "-semo", "semo-", "semo--track"],
)
def test_organization_rejects_invalid_slug_formats(db_session, slug):
    with pytest.raises(ValueError, match="Organization slug"):
        models.Organization(name="Invalid organization", slug=slug)


def test_membership_creation_and_relationships(db_session):
    user = create_user(db_session)
    organization = models.Organization(name="SEMO", slug="semo")
    db_session.add(organization)
    db_session.flush()

    membership = models.OrganizationMembership(
        user=user,
        organization=organization,
        status="active",
    )
    db_session.add(membership)
    db_session.flush()

    team = models.Team(
        name="SEMO Track & Field",
        invite_code="team-invite",
        coach_id=user.id,
        organization=organization,
    )
    db_session.add(team)
    db_session.commit()

    assert membership.user.username == "athlete"
    assert membership.organization.slug == "semo"
    assert organization.memberships == [membership]
    assert team.organization_id == organization.id
    assert team.organization.slug == "semo"


def test_user_can_have_only_one_membership_per_organization(db_session):
    user = create_user(db_session)
    organization = models.Organization(name="SEMO", slug="semo")
    db_session.add(organization)
    db_session.flush()
    db_session.add(
        models.OrganizationMembership(user_id=user.id, organization_id=organization.id)
    )
    db_session.commit()

    db_session.add(
        models.OrganizationMembership(user_id=user.id, organization_id=organization.id)
    )
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

    assert db_session.query(models.OrganizationMembership).count() == 1


def test_membership_foreign_keys_reject_missing_user_or_organization(db_session):
    db_session.add(models.Organization(name="SEMO", slug="semo"))
    db_session.commit()
    organization = db_session.query(models.Organization).one()

    db_session.add(
        models.OrganizationMembership(user_id=999, organization_id=organization.id)
    )
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

    db_session.add(
        models.OrganizationMembership(user_id=999, organization_id=998)
    )
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()
    assert db_session.query(models.OrganizationMembership).count() == 0


def test_team_organization_id_remains_nullable(db_session):
    user = create_user(db_session, "coach")
    team = models.Team(
        name="Legacy team",
        invite_code="legacy-invite",
        coach_id=user.id,
    )
    db_session.add(team)
    db_session.commit()

    assert team.organization_id is None
    assert team.organization is None
    column = next(
        item for item in inspect(db_session.bind).get_columns("teams")
        if item["name"] == "organization_id"
    )
    assert column["nullable"] is True


@pytest.mark.parametrize(
    ("model", "values"),
    [
        (models.Organization, {"name": "Invalid", "slug": "invalid", "status": "unknown"}),
        (
            models.OrganizationMembership,
            {"user_id": 1, "organization_id": 1, "status": "unknown"},
        ),
    ],
)
def test_organization_status_checks_reject_unknown_values(db_session, model, values):
    if model is models.OrganizationMembership:
        user = create_user(db_session)
        organization = models.Organization(name="SEMO", slug="semo")
        db_session.add(organization)
        db_session.flush()
        values = {
            "user_id": user.id,
            "organization_id": organization.id,
            "status": "unknown",
        }

    db_session.add(model(**values))
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()


def _legacy_sqlite_engine():
    engine = create_engine("sqlite://")
    metadata = MetaData()
    users = Table(
        "users",
        metadata,
        Column("id", Integer, primary_key=True),
    )
    teams = Table(
        "teams",
        metadata,
        Column("id", Integer, primary_key=True),
        Column("name", String(100), nullable=False),
        Column("invite_code", String(20), nullable=False),
        Column("coach_id", Integer, ForeignKey(users.c.id), nullable=False),
    )
    team_members = Table(
        "team_members",
        metadata,
        Column("id", Integer, primary_key=True),
        Column("user_id", Integer, ForeignKey(users.c.id), nullable=False),
        Column("team_id", Integer, ForeignKey(teams.c.id), nullable=False),
        sqlalchemy_unique_team_membership(),
    )
    metadata.create_all(engine)
    with engine.begin() as connection:
        connection.execute(users.insert().values(id=1))
        connection.execute(
            teams.insert().values(
                id=1,
                name="Legacy team",
                invite_code="legacy-invite",
                coach_id=1,
            )
        )
        connection.execute(
            team_members.insert().values(id=1, user_id=1, team_id=1)
        )
    return engine


def sqlalchemy_unique_team_membership():
    from sqlalchemy import UniqueConstraint

    return UniqueConstraint("user_id", "team_id", name="uq_team_members_user_team")


def _run_migration(connection, function):
    context = MigrationContext.configure(connection)
    with Operations.context(context):
        function()


def test_organization_migration_upgrade_and_empty_schema_downgrade():
    engine = _legacy_sqlite_engine()
    try:
        with engine.begin() as connection:
            _run_migration(connection, organization_migration.upgrade)
            assert set(inspect(connection).get_table_names()) == {
                "users",
                "teams",
                "team_members",
                "organizations",
                "organization_memberships",
            }
            inspector = inspect(connection)
            organizations = inspector.get_columns("organizations")
            assert next(column for column in organizations if column["name"] == "id")["primary_key"] == 1
            assert {constraint["name"] for constraint in inspector.get_unique_constraints("organizations")} == {
                "uq_organizations_slug"
            }
            organization_checks = {
                constraint["name"]: constraint["sqltext"]
                for constraint in inspector.get_check_constraints("organizations")
            }
            assert "ck_organizations_status" in organization_checks
            assert "ck_organizations_slug_format" in organization_checks
            assert "GLOB" in organization_checks["ck_organizations_slug_format"]
            assert {index["name"] for index in inspector.get_indexes("organizations")} == {
                "ix_organizations_status"
            }

            memberships = inspector.get_columns("organization_memberships")
            assert next(column for column in memberships if column["name"] == "id")["primary_key"] == 1
            assert {
                (tuple(fk["constrained_columns"]), fk["referred_table"], tuple(fk["referred_columns"]))
                for fk in inspector.get_foreign_keys("organization_memberships")
            } == {
                (("user_id",), "users", ("id",)),
                (("organization_id",), "organizations", ("id",)),
            }
            assert {
                tuple(constraint["column_names"])
                for constraint in inspector.get_unique_constraints("organization_memberships")
            } == {("user_id", "organization_id")}
            membership_checks = {
                constraint["name"]
                for constraint in inspector.get_check_constraints("organization_memberships")
            }
            assert membership_checks == {
                "ck_organization_memberships_status",
                "ck_organization_memberships_effective_dates",
            }
            assert {
                (index["name"], tuple(index["column_names"]))
                for index in inspector.get_indexes("organization_memberships")
            } == {
                ("ix_organization_memberships_organization_id", ("organization_id",))
            }

            team_columns = {column["name"]: column for column in inspector.get_columns("teams")}
            assert team_columns["organization_id"]["nullable"] is True
            team_fks = inspector.get_foreign_keys("teams")
            assert {
                (tuple(fk["constrained_columns"]), fk["referred_table"], tuple(fk["referred_columns"]))
                for fk in team_fks
            } == {
                (("coach_id",), "users", ("id",)),
                (("organization_id",), "organizations", ("id",)),
            }
            assert {
                (index["name"], tuple(index["column_names"]))
                for index in inspector.get_indexes("teams")
            } == {("ix_teams_organization_id", ("organization_id",))}

            team_members_fks = inspector.get_foreign_keys("team_members")
            assert {
                (tuple(fk["constrained_columns"]), fk["referred_table"], tuple(fk["referred_columns"]))
                for fk in team_members_fks
            } == {
                (("user_id",), "users", ("id",)),
                (("team_id",), "teams", ("id",)),
            }
            assert {
                tuple(constraint["column_names"])
                for constraint in inspector.get_unique_constraints("team_members")
            } == {("user_id", "team_id")}
            assert connection.execute(
                text("SELECT id,user_id,team_id FROM team_members WHERE id=1")
            ).one() == (1, 1, 1)
            assert connection.execute(
                text("SELECT organization_id FROM teams WHERE id=1")
            ).scalar_one() is None
            assert connection.execute(
                text("SELECT count(*) FROM organizations")
            ).scalar_one() == 0
            assert connection.execute(
                text("SELECT count(*) FROM organization_memberships")
            ).scalar_one() == 0

            _run_migration(connection, organization_migration.downgrade)
            assert set(inspect(connection).get_table_names()) == {"users", "teams", "team_members"}
            assert connection.execute(
                text("SELECT id,name,invite_code,coach_id FROM teams WHERE id=1")
            ).one() == (1, "Legacy team", "legacy-invite", 1)
    finally:
        engine.dispose()


def test_organization_migration_downgrade_refuses_to_drop_data():
    engine = _legacy_sqlite_engine()
    try:
        with engine.begin() as connection:
            _run_migration(connection, organization_migration.upgrade)
            connection.execute(
                text(
                    "INSERT INTO organizations (name,slug,created_at,updated_at) "
                    "VALUES ('SEMO','semo',CURRENT_TIMESTAMP,CURRENT_TIMESTAMP)"
                )
            )
            with pytest.raises(RuntimeError, match="organization.*data exists"):
                _run_migration(connection, organization_migration.downgrade)

            assert connection.execute(
                text("SELECT count(*) FROM organizations")
            ).scalar_one() == 1
            assert "organization_id" in {
                column["name"] for column in inspect(connection).get_columns("teams")
            }
    finally:
        engine.dispose()


@pytest.mark.parametrize(
    "slug",
    ["SEMO", "semo track", "semo_athletics", "-semo", "semo-", "semo--track"],
)
def test_migrated_organization_slug_check_rejects_invalid_values(slug):
    engine = _legacy_sqlite_engine()
    try:
        with engine.begin() as connection:
            _run_migration(connection, organization_migration.upgrade)
            with pytest.raises(IntegrityError):
                connection.execute(
                    text(
                        "INSERT INTO organizations (name,slug,created_at,updated_at) "
                        "VALUES (:name,:slug,CURRENT_TIMESTAMP,CURRENT_TIMESTAMP)"
                    ),
                    {"name": "Invalid organization", "slug": slug},
                )
            assert connection.execute(
                text("SELECT count(*) FROM organizations")
            ).scalar_one() == 0
            _run_migration(connection, organization_migration.downgrade)
    finally:
        engine.dispose()


@pytest.mark.parametrize("slug", ["semo", "georgia-tech", "college123"])
def test_migrated_organization_slug_check_accepts_valid_values(slug):
    engine = _legacy_sqlite_engine()
    try:
        with engine.begin() as connection:
            _run_migration(connection, organization_migration.upgrade)
            slug_checks = {
                constraint["name"]: constraint["sqltext"]
                for constraint in inspect(connection).get_check_constraints("organizations")
            }
            assert "ck_organizations_slug_format" in slug_checks
            assert "GLOB" in slug_checks["ck_organizations_slug_format"]

            connection.execute(
                text(
                    "INSERT INTO organizations (name,slug,created_at,updated_at) "
                    "VALUES (:name,:slug,CURRENT_TIMESTAMP,CURRENT_TIMESTAMP)"
                ),
                {"name": "Valid organization", "slug": slug},
            )
            assert connection.execute(
                text("SELECT slug FROM organizations WHERE slug=:slug"),
                {"slug": slug},
            ).scalar_one() == slug
    finally:
        engine.dispose()


def _semo_backfill_sqlite_engine():
    engine = create_engine("sqlite://")
    metadata = MetaData()
    users = Table(
        "users",
        metadata,
        Column("id", Integer, primary_key=True),
        Column("username", String(50), nullable=False, unique=True),
        Column("role", String(20), nullable=False),
    )
    teams = Table(
        "teams",
        metadata,
        Column("id", Integer, primary_key=True),
        Column("name", String(100), nullable=False),
        Column("invite_code", String(20), nullable=False, unique=True),
        Column("coach_id", Integer, ForeignKey(users.c.id), nullable=False),
    )
    team_members = Table(
        "team_members",
        metadata,
        Column("id", Integer, primary_key=True),
        Column("user_id", Integer, ForeignKey(users.c.id), nullable=False),
        Column("team_id", Integer, ForeignKey(teams.c.id), nullable=False),
        sqlalchemy_unique_team_membership(),
    )
    workouts = Table(
        "workouts",
        metadata,
        Column("id", Integer, primary_key=True),
        Column("user_id", Integer, ForeignKey(users.c.id), nullable=False),
        Column("exercise", String(100), nullable=False),
    )
    team_workouts = Table(
        "team_workouts",
        metadata,
        Column("id", Integer, primary_key=True),
        Column("team_id", Integer, ForeignKey(teams.c.id), nullable=False),
        Column("assigned_athlete_id", Integer, ForeignKey(users.c.id)),
        Column("exercise", String(100), nullable=False),
    )
    workout_completions = Table(
        "workout_completions",
        metadata,
        Column("id", Integer, primary_key=True),
        Column("team_workout_id", Integer, ForeignKey(team_workouts.c.id), nullable=False),
        Column("user_id", Integer, ForeignKey(users.c.id), nullable=False),
        Column("completed_sets", Integer, nullable=False),
    )
    metadata.create_all(engine)
    with engine.begin() as connection:
        connection.execute(
            users.insert(),
            [
                {"id": 1, "username": "Kani", "role": "coach"},
                {"id": 2, "username": "testAth", "role": "athlete"},
                {"id": 3, "username": "Jd", "role": "athlete"},
                {"id": 4, "username": "Jonas", "role": "athlete"},
            ],
        )
        connection.execute(
            teams.insert().values(
                id=1,
                name="SEMO Track & Field",
                invite_code="semo-team",
                coach_id=1,
            )
        )
        connection.execute(
            team_members.insert(),
            [
                {"id": 1, "user_id": 2, "team_id": 1},
                {"id": 2, "user_id": 3, "team_id": 1},
                {"id": 3, "user_id": 4, "team_id": 1},
            ],
        )
        connection.execute(
            workouts.insert().values(id=1, user_id=2, exercise="Personal squat")
        )
        connection.execute(
            team_workouts.insert().values(
                id=1,
                team_id=1,
                assigned_athlete_id=None,
                exercise="Team squat",
            )
        )
        connection.execute(
            workout_completions.insert().values(
                id=1, team_workout_id=1, user_id=2, completed_sets=3
            )
        )

    return engine


@contextmanager
def _semo_backfill_connection(engine):
    # The schema migration rebuilds the SQLite teams table, so finish that
    # migration before enabling SQLite FK enforcement for the backfill itself.
    with engine.begin() as connection:
        _run_migration(connection, organization_migration.upgrade)

    with engine.connect() as connection:
        connection.exec_driver_sql("PRAGMA foreign_keys=ON")
        connection.commit()
        with connection.begin():
            assert connection.exec_driver_sql("PRAGMA foreign_keys").scalar_one() == 1
            yield connection


def _apply_semo_backfill(connection):
    _run_migration(connection, semo_backfill_migration.upgrade)


def _legacy_backfill_snapshot(connection):
    queries = {
        "users": "SELECT id,username,role FROM users ORDER BY id",
        "teams": "SELECT id,name,invite_code,coach_id FROM teams ORDER BY id",
        "team_members": "SELECT id,user_id,team_id FROM team_members ORDER BY id",
        "workouts": "SELECT * FROM workouts ORDER BY id",
        "team_workouts": "SELECT * FROM team_workouts ORDER BY id",
        "workout_completions": "SELECT * FROM workout_completions ORDER BY id",
    }
    return {
        table: connection.execute(text(query)).all()
        for table, query in queries.items()
    }


def test_semo_backfill_creates_expected_org_memberships_and_preserves_legacy_data():
    engine = _semo_backfill_sqlite_engine()
    try:
        with _semo_backfill_connection(engine) as connection:
            before = _legacy_backfill_snapshot(connection)
            _apply_semo_backfill(connection)

            organization = connection.execute(
                text("SELECT id,name,slug,status FROM organizations")
            ).one()
            organization_id = organization.id
            assert (organization.name, organization.slug, organization.status) == (
                "Southeast Missouri State University",
                "semo",
                "setup_pending",
            )
            assert connection.execute(
                text("SELECT count(*) FROM organizations")
            ).scalar_one() == 1

            memberships = connection.execute(
                text(
                    "SELECT user_id,organization_id,status "
                    "FROM organization_memberships ORDER BY user_id"
                )
            ).all()
            assert memberships == [
                (1, organization_id, "pending"),
                (2, organization_id, "pending"),
                (3, organization_id, "pending"),
                (4, organization_id, "pending"),
            ]
            assert connection.execute(
                text("SELECT id,name,coach_id,organization_id FROM teams WHERE id=1")
            ).one() == (1, "SEMO Track & Field", 1, organization_id)
            assert connection.execute(
                text("SELECT id,username,role FROM users ORDER BY id")
            ).all() == before["users"]
            assert connection.execute(
                text("SELECT id,user_id,team_id FROM team_members ORDER BY id")
            ).all() == before["team_members"]
            for table in ("workouts", "team_workouts", "workout_completions"):
                assert connection.execute(
                    text(f"SELECT * FROM {table} ORDER BY id")
                ).all() == before[table]

            organization_columns = {
                column["name"] for column in inspect(connection).get_columns("organizations")
            }
            membership_columns = {
                column["name"]
                for column in inspect(connection).get_columns("organization_memberships")
            }
            table_names = set(inspect(connection).get_table_names())
            assert "owner_id" not in organization_columns
            assert not (membership_columns & {"role", "permissions"})
            assert not any("role" in name or "permission" in name for name in table_names)
    finally:
        engine.dispose()


@pytest.mark.parametrize("inconsistency", ["missing_user", "wrong_coach", "missing_athlete_link"])
def test_semo_backfill_fails_before_writing_when_source_data_is_inconsistent(inconsistency):
    engine = _semo_backfill_sqlite_engine()
    try:
        with _semo_backfill_connection(engine) as connection:
            before = _legacy_backfill_snapshot(connection)
            if inconsistency == "missing_user":
                connection.execute(
                    text("UPDATE users SET username='Jonas-renamed' WHERE id=4")
                )
            elif inconsistency == "wrong_coach":
                connection.execute(text("UPDATE teams SET coach_id=2 WHERE id=1"))
            else:
                connection.execute(
                    text("DELETE FROM team_members WHERE user_id=3 AND team_id=1")
                )

            with pytest.raises(RuntimeError, match="Cannot backfill SEMO organization"):
                _run_migration(connection, semo_backfill_migration.upgrade)

            assert connection.execute(
                text("SELECT count(*) FROM organizations")
            ).scalar_one() == 0
            assert connection.execute(
                text("SELECT count(*) FROM organization_memberships")
            ).scalar_one() == 0
            assert connection.execute(
                text("SELECT organization_id FROM teams WHERE id=1")
            ).scalar_one() is None
            if inconsistency == "wrong_coach":
                assert connection.execute(
                    text("SELECT role FROM users WHERE id=2")
                ).scalar_one() == "athlete"
            if inconsistency == "missing_user":
                assert connection.execute(
                    text("SELECT count(*) FROM users")
                ).scalar_one() == 4
                assert connection.execute(
                    text("SELECT count(*) FROM users WHERE username='Jonas-renamed'")
                ).scalar_one() == 1
            if inconsistency == "missing_athlete_link":
                assert connection.execute(
                    text("SELECT count(*) FROM team_members")
                ).scalar_one() == 2
            assert before["workouts"] == connection.execute(
                text("SELECT * FROM workouts ORDER BY id")
            ).all()
    finally:
        engine.dispose()


def test_semo_backfill_downgrade_removes_only_its_own_data():
    engine = _semo_backfill_sqlite_engine()
    try:
        with _semo_backfill_connection(engine) as connection:
            before = _legacy_backfill_snapshot(connection)
            _apply_semo_backfill(connection)
            _run_migration(connection, semo_backfill_migration.downgrade)

            assert connection.execute(
                text("SELECT count(*) FROM organizations")
            ).scalar_one() == 0
            assert connection.execute(
                text("SELECT count(*) FROM organization_memberships")
            ).scalar_one() == 0
            assert connection.execute(
                text("SELECT organization_id FROM teams WHERE id=1")
            ).scalar_one() is None
            assert _legacy_backfill_snapshot(connection) == before
    finally:
        engine.dispose()


def test_semo_backfill_downgrade_refuses_modified_memberships():
    engine = _semo_backfill_sqlite_engine()
    try:
        with _semo_backfill_connection(engine) as connection:
            _apply_semo_backfill(connection)
            connection.execute(
                text(
                    "UPDATE organization_memberships SET status='active' "
                    "WHERE user_id=2"
                )
            )
            with pytest.raises(RuntimeError, match="memberships were added or modified"):
                _run_migration(connection, semo_backfill_migration.downgrade)

            assert connection.execute(
                text("SELECT count(*) FROM organizations")
            ).scalar_one() == 1
            assert connection.execute(
                text("SELECT count(*) FROM organization_memberships")
            ).scalar_one() == 4
            assert connection.execute(
                text("SELECT organization_id FROM teams WHERE id=1")
            ).scalar_one() is not None
    finally:
        engine.dispose()


def test_migrated_sqlite_schema_rejects_invalid_membership_foreign_key():
    engine = _semo_backfill_sqlite_engine()
    try:
        with _semo_backfill_connection(engine) as connection:
            _apply_semo_backfill(connection)
            assert connection.exec_driver_sql("PRAGMA foreign_keys").scalar_one() == 1
            organization_id = connection.execute(
                text("SELECT id FROM organizations WHERE slug='semo'")
            ).scalar_one()
            sqlite_connection = connection.connection.driver_connection

            with pytest.raises(sqlite3.IntegrityError):
                sqlite_connection.execute(
                    "INSERT INTO organization_memberships "
                    "(user_id, organization_id, status, created_at, updated_at) "
                    "VALUES (?, ?, 'pending', CURRENT_TIMESTAMP, CURRENT_TIMESTAMP)",
                    (999999, organization_id),
                )

            assert connection.execute(
                text(
                    "SELECT count(*) FROM organization_memberships "
                    "WHERE user_id=999999"
                )
            ).scalar_one() == 0
    finally:
        engine.dispose()


def _phase2b_sqlite_engine(start_date="2025-02-03", end_date="2025-02-04"):
    engine = _semo_backfill_sqlite_engine()
    with engine.begin() as connection:
        _run_migration(connection, organization_migration.upgrade)
    with engine.begin() as connection:
        _apply_semo_backfill(connection)
        connection.execute(
            text(
                "UPDATE organization_memberships "
                "SET effective_start_date=:start_date, effective_end_date=:end_date "
                "WHERE user_id=2"
            ),
            {"start_date": start_date, "end_date": end_date},
        )
        connection.execute(
            text(
                "UPDATE organization_memberships "
                "SET effective_start_date=NULL, effective_end_date=NULL "
                "WHERE user_id=3"
            )
        )
    with engine.begin() as connection:
        _run_migration(connection, authorization_migration.upgrade)
    return engine


def test_authorization_foundation_migration_converts_dates_and_preserves_legacy_data():
    engine = _semo_backfill_sqlite_engine()
    try:
        with engine.begin() as connection:
            _run_migration(connection, organization_migration.upgrade)
        with engine.begin() as connection:
            _apply_semo_backfill(connection)
            connection.execute(
                text(
                    "UPDATE organization_memberships "
                    "SET effective_start_date='2025-02-03', "
                    "effective_end_date='2025-02-04' WHERE user_id=2"
                )
            )
            connection.execute(
                text(
                    "UPDATE organization_memberships "
                    "SET effective_start_date=NULL, effective_end_date=NULL "
                    "WHERE user_id=3"
                )
            )
            legacy_before = _legacy_backfill_snapshot(connection)
            membership_before = connection.execute(
                text(
                    "SELECT id,user_id,organization_id,status,effective_start_date,"
                    "effective_end_date FROM organization_memberships ORDER BY id"
                )
            ).all()
        with engine.begin() as connection:
            _run_migration(connection, authorization_migration.upgrade)

        with engine.connect() as connection:
            converted = connection.execute(
                text(
                    "SELECT id,user_id,status,effective_start_date,effective_end_date,"
                    "effective_start_at,effective_end_at "
                    "FROM organization_memberships ORDER BY id"
                )
            ).all()
            assert converted[1].status == "pending"
            assert converted[1].effective_start_date == "2025-02-03"
            assert converted[1].effective_end_date == "2025-02-04"
            assert converted[1].effective_start_at == "2025-02-03 00:00:00.000000"
            assert converted[1].effective_end_at == "2025-02-04 23:59:59.999999"
            assert converted[2].effective_start_at is None
            assert converted[2].effective_end_at is None
            assert [
                (row.id, row.user_id, row.status, row.effective_start_date, row.effective_end_date)
                for row in converted
            ] == [
                (row.id, row.user_id, row.status, row.effective_start_date, row.effective_end_date)
                for row in membership_before
            ]
            assert _legacy_backfill_snapshot(connection) == legacy_before
            assert connection.execute(
                text("SELECT count(*) FROM organization_membership_roles")
            ).scalar_one() == 0
            assert connection.execute(
                text("SELECT count(*) FROM team_staff_assignments")
            ).scalar_one() == 0
            assert connection.execute(
                text("SELECT count(*) FROM authorization_audit_events")
            ).scalar_one() == 0

            inspector = inspect(connection)
            assert {
                column["name"] for column in inspector.get_columns("organization_memberships")
            } >= {
                "effective_start_date", "effective_end_date", "effective_start_at", "effective_end_at"
            }
            assert {
                (fk["referred_table"], tuple(fk["constrained_columns"]))
                for fk in inspector.get_foreign_keys("organization_membership_roles")
            } >= {("organization_memberships", ("organization_id", "organization_membership_id"))}
            assert len(inspector.get_indexes("organization_membership_roles")) == 2
            assert len(inspector.get_indexes("team_staff_assignments")) == 3
            role_checks = {
                item["name"] for item in inspector.get_check_constraints("organization_membership_roles")
            }
            assert role_checks >= {
                "ck_organization_membership_roles_role",
                "ck_organization_membership_roles_status",
                "ck_organization_membership_roles_effective_timestamps",
                "ck_organization_membership_roles_lifecycle",
            }
            staff_checks = {
                item["name"] for item in inspector.get_check_constraints("team_staff_assignments")
            }
            assert staff_checks >= {
                "ck_team_staff_assignments_status",
                "ck_team_staff_assignments_effective_timestamps",
                "ck_team_staff_assignments_updated_after_created",
                "ck_team_staff_assignments_ended_lifecycle",
            }
            assert {
                (tuple(fk["constrained_columns"]), fk["referred_table"], tuple(fk["referred_columns"]))
                for fk in inspector.get_foreign_keys("team_staff_assignments")
            } >= {
                (("organization_id", "organization_membership_id"), "organization_memberships", ("organization_id", "id")),
                (("organization_id", "team_id"), "teams", ("organization_id", "id")),
            }
            assert {
                fk["name"] for fk in inspector.get_foreign_keys("authorization_audit_events")
            } >= {
                "authorization_audit_events_organization_id_fkey",
                "authorization_audit_events_actor_user_id_fkey",
                "authorization_audit_events_target_user_id_fkey",
                "authorization_audit_events_target_membership_org_fkey",
                "authorization_audit_events_target_team_org_fkey",
            }
    finally:
        engine.dispose()


@pytest.mark.parametrize(
    ("column", "changed_value"),
    [
        ("effective_start_at", "2001-01-01 00:00:00.000000"),
        ("effective_end_at", "2026-01-02 23:59:59.999999"),
    ],
)
def test_authorization_downgrade_refuses_changed_utc_membership_boundaries(
    column, changed_value
):
    engine = _phase2b_sqlite_engine()
    try:
        with engine.begin() as connection:
            connection.execute(
                text(
                    f"UPDATE organization_memberships SET {column}=:changed_value "
                    "WHERE user_id=2"
                ),
                {"changed_value": changed_value},
            )
            before_memberships = connection.execute(
                text("SELECT * FROM organization_memberships ORDER BY id")
            ).all()
            before_legacy = _legacy_backfill_snapshot(connection)
            before_organizations = connection.execute(
                text("SELECT * FROM organizations ORDER BY id")
            ).all()
            before_teams = connection.execute(
                text("SELECT * FROM teams ORDER BY id")
            ).all()
            before_tables = set(inspect(connection).get_table_names())
            before_columns = {
                item["name"] for item in inspect(connection).get_columns("organization_memberships")
            }

            with pytest.raises(RuntimeError, match="UTC membership boundaries have been changed"):
                _run_migration(connection, authorization_migration.downgrade)

            assert connection.execute(
                text("SELECT * FROM organization_memberships ORDER BY id")
            ).all() == before_memberships
            assert _legacy_backfill_snapshot(connection) == before_legacy
            assert connection.execute(
                text("SELECT * FROM organizations ORDER BY id")
            ).all() == before_organizations
            assert connection.execute(
                text("SELECT * FROM teams ORDER BY id")
            ).all() == before_teams
            assert set(inspect(connection).get_table_names()) == before_tables
            assert {
                item["name"] for item in inspect(connection).get_columns("organization_memberships")
            } == before_columns
            assert "effective_start_at" in before_columns
            assert "effective_end_at" in before_columns
    finally:
        engine.dispose()


def test_role_and_team_staff_constraints_in_model_schema(db_session):
    coach = create_user(db_session, "phase2b-coach")
    athlete = create_user(db_session, "phase2b-athlete")
    organization = models.Organization(name="SEMO", slug="semo")
    db_session.add(organization)
    db_session.flush()
    coach_membership = models.OrganizationMembership(
        user_id=coach.id, organization_id=organization.id, status="active"
    )
    athlete_membership = models.OrganizationMembership(
        user_id=athlete.id, organization_id=organization.id, status="active"
    )
    db_session.add_all([coach_membership, athlete_membership])
    db_session.flush()
    team = models.Team(
        name="SEMO Track & Field",
        invite_code="phase2b-team",
        coach_id=coach.id,
        organization_id=organization.id,
    )
    db_session.add(team)
    db_session.flush()

    coach_role = models.OrganizationMembershipRole(
        organization_id=organization.id,
        organization_membership_id=coach_membership.id,
        role="coach",
    )
    owner_role = models.OrganizationMembershipRole(
        organization_id=organization.id,
        organization_membership_id=coach_membership.id,
        role="owner",
    )
    db_session.add_all([coach_role, owner_role])
    db_session.commit()

    duplicate_coach_role = models.OrganizationMembershipRole(
        organization_id=organization.id,
        organization_membership_id=coach_membership.id,
        role="coach",
    )
    db_session.add(duplicate_coach_role)
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()


    duplicate_owner = models.OrganizationMembershipRole(
        organization_id=organization.id,
        organization_membership_id=athlete_membership.id,
        role="owner",
    )
    db_session.add(duplicate_owner)
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

    revoked_at = datetime.now(timezone.utc)
    revoked_owner_history = models.OrganizationMembershipRole(
        organization_id=organization.id,
        organization_membership_id=athlete_membership.id,
        role="owner",
        status="revoked",
        granted_at=revoked_at,
        revoked_at=revoked_at,
    )
    db_session.add(revoked_owner_history)
    ended_at = datetime.now(timezone.utc)
    ended_owner_history = models.OrganizationMembershipRole(
        organization_id=organization.id,
        organization_membership_id=athlete_membership.id,
        role="owner",
        status="ended",
        granted_at=ended_at,
        ended_at=ended_at,
    )
    db_session.add(ended_owner_history)
    db_session.commit()

    second_organization = models.Organization(name="Georgia Tech", slug="georgia-tech")
    db_session.add(second_organization)
    db_session.flush()
    second_membership = models.OrganizationMembership(
        user_id=athlete.id,
        organization_id=second_organization.id,
        status="active",
    )
    db_session.add(second_membership)
    db_session.flush()
    db_session.commit()
    wrong_organization_role = models.OrganizationMembershipRole(
        organization_id=organization.id,
        organization_membership_id=second_membership.id,
        role="coach",
    )
    db_session.add(wrong_organization_role)
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()


    second_team = models.Team(
        name="Georgia Tech Track",
        invite_code="phase2b-second-team",
        coach_id=coach.id,
        organization_id=second_organization.id,
    )
    db_session.add(second_team)
    db_session.commit()

    first_staff = models.TeamStaffAssignment(
        organization_id=organization.id,
        organization_membership_id=coach_membership.id,
        team_id=team.id,
        status="active",
    )
    second_staff = models.TeamStaffAssignment(
        organization_id=organization.id,
        organization_membership_id=athlete_membership.id,
        team_id=team.id,
        status="active",
    )
    db_session.add_all([first_staff, second_staff])
    db_session.commit()
    assert db_session.query(models.TeamStaffAssignment).count() == 2

    invalid_cross_org_staff = models.TeamStaffAssignment(
        organization_id=organization.id + 1,
        organization_membership_id=coach_membership.id,
        team_id=team.id,
        status="active",
    )
    db_session.add(invalid_cross_org_staff)
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

    mismatched_membership_staff = models.TeamStaffAssignment(
        organization_id=organization.id,
        organization_membership_id=second_membership.id,
        team_id=team.id,
        status="active",
    )
    db_session.add(mismatched_membership_staff)
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()

    mismatched_team_staff = models.TeamStaffAssignment(
        organization_id=organization.id,
        organization_membership_id=coach_membership.id,
        team_id=second_team.id,
        status="active",
    )
    db_session.add(mismatched_team_staff)
    with pytest.raises(IntegrityError):
        db_session.commit()
    db_session.rollback()



def test_migrated_sqlite_schema_rejects_cross_organization_role_and_staff_references():
    engine = _phase2b_sqlite_engine()
    try:
        with engine.connect() as connection:
            connection.exec_driver_sql("PRAGMA foreign_keys=ON")
            connection.commit()
            with connection.begin():
                assert connection.exec_driver_sql("PRAGMA foreign_keys").scalar_one() == 1
                connection.execute(
                    text(
                        "INSERT INTO organizations "
                        "(id,name,slug,status,created_at,updated_at) "
                        "VALUES (2,'Georgia Tech','georgia-tech','setup_pending',"
                        "CURRENT_TIMESTAMP,CURRENT_TIMESTAMP)"
                    )
                )
                connection.execute(
                    text(
                        "INSERT INTO organization_memberships "
                        "(id,user_id,organization_id,status,created_at,updated_at) "
                        "VALUES (5,1,2,'active',CURRENT_TIMESTAMP,CURRENT_TIMESTAMP)"
                    )
                )
                connection.execute(
                    text(
                        "INSERT INTO teams "
                        "(id,name,invite_code,coach_id,organization_id) "
                        "VALUES (2,'Georgia Tech Track','phase2b-cross-team',1,2)"
                    )
                )

                connection.execute(
                    text(
                        "INSERT INTO organization_membership_roles "
                        "(organization_id,organization_membership_id,role,status,granted_at) "
                        "VALUES (1,1,'coach','active',CURRENT_TIMESTAMP)"
                    )
                )
                connection.execute(
                    text(
                        "INSERT INTO organization_membership_roles "
                        "(organization_id,organization_membership_id,role,status,granted_at) "
                        "VALUES (1,1,'assistant_coach','active',CURRENT_TIMESTAMP)"
                    )
                )
                with pytest.raises(IntegrityError):
                    connection.execute(
                        text(
                            "INSERT INTO organization_membership_roles "
                            "(organization_id,organization_membership_id,role,status,granted_at) "
                            "VALUES (1,1,'coach','active',CURRENT_TIMESTAMP)"
                        )
                    )
                connection.execute(
                    text(
                        "INSERT INTO organization_membership_roles "
                        "(organization_id,organization_membership_id,role,status,granted_at,revoked_at) "
                        "VALUES (1,1,'coach','revoked',CURRENT_TIMESTAMP,CURRENT_TIMESTAMP)"
                    )
                )
                connection.execute(
                    text(
                        "INSERT INTO organization_membership_roles "
                        "(organization_id,organization_membership_id,role,status,granted_at) "
                        "VALUES (1,1,'owner','active',CURRENT_TIMESTAMP)"
                    )
                )
                with pytest.raises(IntegrityError):
                    connection.execute(
                        text(
                            "INSERT INTO organization_membership_roles "
                            "(organization_id,organization_membership_id,role,status,granted_at) "
                            "VALUES (1,2,'owner','active',CURRENT_TIMESTAMP)"
                        )
                    )

                with pytest.raises(IntegrityError):
                    connection.execute(
                        text(
                            "INSERT INTO organization_membership_roles "
                            "(organization_id,organization_membership_id,role,status,granted_at) "
                            "VALUES (1,5,'coach','active',CURRENT_TIMESTAMP)"
                        )
                    )
                with pytest.raises(IntegrityError):
                    connection.execute(
                        text(
                            "INSERT INTO team_staff_assignments "
                            "(organization_id,organization_membership_id,team_id,status,"
                            "created_at,updated_at) "
                            "VALUES (1,5,1,'active',CURRENT_TIMESTAMP,CURRENT_TIMESTAMP)"
                        )
                    )
                with pytest.raises(IntegrityError):
                    connection.execute(
                        text(
                            "INSERT INTO team_staff_assignments "
                            "(organization_id,organization_membership_id,team_id,status,"
                            "created_at,updated_at) "
                            "VALUES (1,1,2,'active',CURRENT_TIMESTAMP,CURRENT_TIMESTAMP)"
                        )
                    )

                assert connection.execute(
                    text("SELECT count(*) FROM organization_membership_roles")
                ).scalar_one() == 4
                assert connection.execute(
                    text("SELECT count(*) FROM team_staff_assignments")
                ).scalar_one() == 0
    finally:
        engine.dispose()

def test_authorization_schema_model_defaults_and_uniqueness():
    engine = create_engine("sqlite://")
    try:
        Base.metadata.create_all(engine)
        with Session(engine) as session:
            user = create_user(session, "foundation-user")
            organization = models.Organization(name="SEMO", slug="semo")
            session.add(organization)
            session.flush()
            membership = models.OrganizationMembership(
                user_id=user.id, organization_id=organization.id, status="active"
            )
            session.add(membership)
            session.flush()
            team = models.Team(
                name="SEMO Track & Field",
                invite_code="foundation-team",
                coach_id=user.id,
                organization_id=organization.id,
            )
            session.add(team)
            session.flush()

            assignment = models.TeamStaffAssignment(
                organization_id=organization.id,
                organization_membership_id=membership.id,
                team_id=team.id,
                status="active",
            )
            session.add(assignment)
            session.flush()
            assert assignment.can_view_private_coach_notes is False
            assert assignment.can_verify_performance_records is False

            session.add(
                models.TeamStaffAssignment(
                    organization_id=organization.id,
                    organization_membership_id=membership.id,
                    team_id=team.id,
                    status="active",
                )
            )
            with pytest.raises(IntegrityError):
                session.flush()
            session.rollback()
    finally:
        Base.metadata.drop_all(engine)
        engine.dispose()


def test_authorization_audit_rows_are_append_only_in_migrated_sqlite_schema():
    engine = _phase2b_sqlite_engine()
    try:
        with engine.begin() as connection:
            connection.execute(
                text("INSERT INTO authorization_audit_events "
                     "(organization_id,event_type,occurred_at) "
                     "VALUES (1,'membership.created',CURRENT_TIMESTAMP)")
            )
            with pytest.raises(IntegrityError):
                connection.execute(
                    text("UPDATE authorization_audit_events SET event_type='changed' WHERE id=1")
                )
            with pytest.raises(IntegrityError):
                connection.execute(text("DELETE FROM authorization_audit_events WHERE id=1"))
            assert connection.execute(
                text("SELECT event_type FROM authorization_audit_events WHERE id=1")
            ).scalar_one() == "membership.created"
    finally:
        engine.dispose()


def test_authorization_audit_model_rejects_orm_edits_and_deletes(db_session):
    user = create_user(db_session, "audit-model-user")
    organization = models.Organization(name="SEMO", slug="semo")
    db_session.add(organization)
    db_session.flush()
    audit_event = models.AuthorizationAuditEvent(
        organization_id=organization.id,
        actor_user_id=user.id,
        event_type="membership.created",
    )
    db_session.add(audit_event)
    db_session.commit()

    audit_event.event_type = "membership.changed"
    with pytest.raises(ValueError, match="append-only"):
        db_session.commit()
    db_session.rollback()

    audit_event = db_session.get(models.AuthorizationAuditEvent, audit_event.id)
    db_session.delete(audit_event)
    with pytest.raises(ValueError, match="append-only"):
        db_session.commit()
    db_session.rollback()
    assert db_session.query(models.AuthorizationAuditEvent).count() == 1


def test_authorization_migration_downgrade_refuses_to_remove_audit_history():
    engine = _phase2b_sqlite_engine()
    try:
        with engine.begin() as connection:
            connection.execute(
                text(
                    "INSERT INTO authorization_audit_events "
                    "(organization_id,event_type,occurred_at) "
                    "VALUES (1,'membership.created',CURRENT_TIMESTAMP)"
                )
            )
            with pytest.raises(RuntimeError, match="audit data exists"):
                _run_migration(connection, authorization_migration.downgrade)
            assert "effective_start_at" in {
                column["name"]
                for column in inspect(connection).get_columns("organization_memberships")
            }
            assert connection.execute(
                text("SELECT count(*) FROM authorization_audit_events")
            ).scalar_one() == 1
    finally:
        engine.dispose()


def test_authorization_migration_downgrade_preserves_legacy_membership_dates():
    engine = _semo_backfill_sqlite_engine()
    try:
        with engine.begin() as connection:
            _run_migration(connection, organization_migration.upgrade)
        with engine.begin() as connection:
            _apply_semo_backfill(connection)
            connection.execute(
                text(
                    "UPDATE organization_memberships SET effective_start_date='2025-03-01', "
                    "effective_end_date='2025-03-31' WHERE user_id=2"
                )
            )
        with engine.begin() as connection:
            _run_migration(connection, authorization_migration.upgrade)
        with engine.begin() as connection:
            _run_migration(connection, authorization_migration.downgrade)
            assert connection.execute(
                text(
                    "SELECT effective_start_date,effective_end_date,status "
                    "FROM organization_memberships WHERE user_id=2"
                )
            ).one() == ("2025-03-01", "2025-03-31", "pending")
            assert "effective_start_at" not in {
                column["name"]
                for column in inspect(connection).get_columns("organization_memberships")
            }
            assert connection.execute(
                text("SELECT count(*) FROM team_members")
            ).scalar_one() == 3
    finally:
        engine.dispose()


@pytest.mark.parametrize(
    "mutation",
    [
        "UPDATE organizations SET created_at='2000-01-01 00:00:00' WHERE slug='semo'",
        "UPDATE organizations SET updated_at='2000-01-01 00:00:00' WHERE slug='semo'",
        "UPDATE organization_memberships SET created_at='2000-01-01 00:00:00' WHERE user_id=2",
        "UPDATE organization_memberships SET updated_at='2000-01-01 00:00:00' WHERE user_id=2",
        "UPDATE organization_memberships SET effective_start_date='2000-01-01' WHERE user_id=2",
    ],
)
def test_semo_backfill_downgrade_refuses_changed_migration_fields(mutation):
    engine = _semo_backfill_sqlite_engine()
    try:
        with _semo_backfill_connection(engine) as connection:
            _apply_semo_backfill(connection)
            connection.execute(text(mutation))

            with pytest.raises(RuntimeError):
                _run_migration(connection, semo_backfill_migration.downgrade)

            assert connection.execute(
                text("SELECT count(*) FROM organizations")
            ).scalar_one() == 1
            assert connection.execute(
                text("SELECT count(*) FROM organization_memberships")
            ).scalar_one() == 4
            assert connection.execute(
                text("SELECT organization_id FROM teams WHERE id=1")
            ).scalar_one() is not None
    finally:
        engine.dispose()
