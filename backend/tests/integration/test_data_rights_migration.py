"""在隔离 schema 验证数据权利迁移升级、回退和重升。"""

import importlib.util
import uuid
from pathlib import Path

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import inspect, text

from tests.conftest import test_engine


@pytest.mark.asyncio
async def test_data_rights_migration_round_trip():
    schema = "data_rights_" + uuid.uuid4().hex
    path = (
        Path(__file__).resolve().parents[2]
        / "alembic/versions/zd4e5f6a7b8c_add_data_rights_jobs.py"
    )
    spec = importlib.util.spec_from_file_location("data_rights_migration", path)
    assert spec is not None and spec.loader is not None
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    assert migration.down_revision == "zc2d3e4f5a6b"

    def round_trip(connection):
        context = MigrationContext.configure(connection)
        with Operations.context(context):
            migration.upgrade()
            inspector = inspect(connection)
            assert {"data_jobs", "data_retentions"} <= set(inspector.get_table_names(schema=schema))
            assert inspector.get_foreign_keys("data_jobs", schema=schema) == []
            assert {
                entry["name"] for entry in inspector.get_indexes("data_jobs", schema=schema)
            } == {"ix_data_jobs_owner_created", "ix_data_jobs_status_created"}
            migration.downgrade()
            assert not {"data_jobs", "data_retentions"} & set(
                inspect(connection).get_table_names(schema=schema)
            )
            migration.upgrade()
            assert {
                column["name"]
                for column in inspect(connection).get_columns("data_retentions", schema=schema)
            } >= {"conversations_days", "screenshot_days", "tool_log_days", "artifact_days"}

    async with test_engine.begin() as connection:
        await connection.execute(text(f'CREATE SCHEMA "{schema}"'))
        await connection.execute(text(f'SET LOCAL search_path TO "{schema}"'))
        await connection.execute(text("CREATE TABLE users (id uuid PRIMARY KEY)"))
        await connection.execute(text("CREATE TABLE tenants (id uuid PRIMARY KEY)"))
        await connection.run_sync(round_trip)
        await connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
