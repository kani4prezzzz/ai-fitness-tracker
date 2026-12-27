import importlib.util
from pathlib import Path

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import create_engine, inspect


ROOT = Path(__file__).resolve().parents[1]
BASELINE_PATH = ROOT / "alembic" / "versions" / "0001_legacy_schema_baseline.py"
SPEC = importlib.util.spec_from_file_location("legacy_schema_baseline", BASELINE_PATH)
baseline = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(baseline)


def test_legacy_baseline_creates_the_six_tables_on_an_empty_database():
    engine = create_engine("sqlite://")
    try:
        with engine.begin() as connection:
            context = MigrationContext.configure(connection)
            with Operations.context(context):
                baseline.upgrade()

            assert set(inspect(connection).get_table_names()) == {
                "users",
                "teams",
                "team_members",
                "workouts",
                "team_workouts",
                "workout_completions",
            }
            assert "assigned_athlete_id" not in {
                column["name"]
                for column in inspect(connection).get_columns("team_workouts")
            }
    finally:
        engine.dispose()
