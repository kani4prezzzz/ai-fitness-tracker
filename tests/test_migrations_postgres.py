"""Opt-in PostgreSQL migration rehearsal against restore-test only.

Run with RUN_POSTGRES_MIGRATION_TESTS=1. The test refuses every database name
except fitness_tracker_restore_test and never targets the production database.
"""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys

from dotenv import dotenv_values
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
import pytest


ROOT = Path(__file__).resolve().parents[1]
RESTORE_DATABASE = "fitness_tracker_restore_test"
TABLES = (
    "users",
    "teams",
    "team_members",
    "workouts",
    "team_workouts",
    "workout_completions",
)


def _restore_url():
    configured_url = dotenv_values(ROOT / ".env").get("DATABASE_URL")
    if not configured_url:
        pytest.fail("The PostgreSQL migration rehearsal needs DATABASE_URL in .env.")
    url = make_url(configured_url).set(database=RESTORE_DATABASE)
    if url.database != RESTORE_DATABASE:
        pytest.fail("Refusing migration rehearsal outside restore-test database.")
    return url


def _snapshot(engine):
    counts = {}
    digest = hashlib.sha256()
    with engine.connect() as connection:
        for table in TABLES:
            rows = connection.execute(
                text(f'SELECT * FROM public."{table}" ORDER BY id')
            ).mappings().all()
            counts[table] = len(rows)
            for row in rows:
                digest.update(
                    json.dumps(
                        dict(row),
                        sort_keys=True,
                        default=str,
                        separators=(",", ":"),
                    ).encode("utf-8")
                )
    return counts, digest.hexdigest()


def _run_alembic(url, *arguments):
    environment = os.environ.copy()
    environment["DATABASE_URL"] = url.render_as_string(hide_password=False)
    environment["ALEMBIC_TARGET_DATABASE"] = RESTORE_DATABASE
    result = subprocess.run(
        [sys.executable, "-m", "alembic", *arguments],
        cwd=ROOT,
        env=environment,
        text=True,
        capture_output=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.fixture(scope="module")
def migrated_restore_database():
    if os.getenv("RUN_POSTGRES_MIGRATION_TESTS") != "1":
        pytest.skip("Set RUN_POSTGRES_MIGRATION_TESTS=1 for the PostgreSQL rehearsal.")

    url = _restore_url()
    engine = create_engine(url, pool_pre_ping=True)
    before = _snapshot(engine)
    assert before[0] == {
        "users": 4,
        "teams": 1,
        "team_members": 3,
        "workouts": 8,
        "team_workouts": 3,
        "workout_completions": 7,
    }

    _run_alembic(url, "upgrade", "head")
    after_first_upgrade = _snapshot(engine)
    assert after_first_upgrade == before

    _run_alembic(url, "upgrade", "head")
    after_second_upgrade = _snapshot(engine)
    assert after_second_upgrade == before
    _run_alembic(url, "check")

    yield engine, before
    engine.dispose()


def test_postgres_upgrade_preserves_all_legacy_rows_and_values(
    migrated_restore_database,
):
    engine, before = migrated_restore_database
    assert _snapshot(engine) == before


def test_postgres_upgrade_is_idempotent_and_matches_orm(
    migrated_restore_database,
):
    engine, before = migrated_restore_database
    assert _snapshot(engine) == before
    with engine.connect() as connection:
        version = connection.execute(
            text("SELECT version_num FROM public.alembic_version")
        ).scalar_one()
    assert version == "m1_004"
