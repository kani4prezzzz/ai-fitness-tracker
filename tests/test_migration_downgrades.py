import importlib.util
from pathlib import Path

import pytest


ROOT = Path(__file__).resolve().parents[1]


def _load_migration(filename):
    path = ROOT / "alembic" / "versions" / filename
    spec = importlib.util.spec_from_file_location(filename.removesuffix(".py"), path)
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    return migration


@pytest.mark.parametrize(
    ("filename", "message"),
    [
        (
            "0003_unique_workout_completion.py",
            "removing the uniqueness constraint could allow duplicate",
        ),
        (
            "0004_reconcile_legacy_schema.py",
            "Automatic downgrade could remove an unrelated constraint",
        ),
    ],
)
def test_data_integrity_migrations_refuse_automatic_downgrade(filename, message):
    migration = _load_migration(filename)

    with pytest.raises(RuntimeError, match=message):
        migration.downgrade()
