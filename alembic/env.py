import os
from logging.config import fileConfig

from alembic import context
from dotenv import load_dotenv
from sqlalchemy import engine_from_config, pool
from sqlalchemy.engine import make_url

load_dotenv()

from database import Base, DATABASE_URL
import models  # noqa: F401 - registers models with Base.metadata

config = context.config
if config.config_file_name is not None:
    fileConfig(config.config_file_name)

database_url = os.getenv(
    "ALEMBIC_DATABASE_URL",
    os.getenv("DATABASE_URL", DATABASE_URL),
)
expected_database = os.getenv("ALEMBIC_TARGET_DATABASE")
if not expected_database:
    raise RuntimeError(
        "Set ALEMBIC_TARGET_DATABASE to the exact database name before running Alembic."
    )

actual_database = make_url(database_url).database
if actual_database != expected_database:
    raise RuntimeError(
        "Selected Alembic database URL does not match ALEMBIC_TARGET_DATABASE."
    )

# Keep connection strings and credentials out of alembic.ini and logs.
config.set_main_option("sqlalchemy.url", database_url.replace("%", "%%"))
target_metadata = Base.metadata


def include_object(object_, name, type_, reflected, compare_to):
    if type_ == "table" and name == "alembic_version":
        return False
    return True


def run_migrations_offline():
    context.configure(
        url=database_url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        compare_type=True,
        compare_server_default=True,
        include_object=include_object,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online():
    connectable = engine_from_config(
        config.get_section(config.config_ini_section, {}),
        prefix="sqlalchemy.",
        poolclass=pool.NullPool,
    )
    with connectable.connect() as connection:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            compare_type=True,
            compare_server_default=True,
            include_object=include_object,
        )
        with context.begin_transaction():
            context.run_migrations()
    connectable.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
