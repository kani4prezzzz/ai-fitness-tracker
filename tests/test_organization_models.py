import importlib.util
from contextlib import contextmanager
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
