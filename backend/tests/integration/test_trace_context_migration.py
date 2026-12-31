"""在随机隔离 schema 中验证 trace 列升级、回退和再次升级的数据保留。"""

import uuid
from pathlib import Path

from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from sqlalchemy import text

from tests.conftest import test_engine


async def test_trace_context_migration_roundtrip_preserves_existing_runs() -> None:
    """可空上下文兼容存量行，回退不会删除 Run，再升级仍能写入必要W3C字段。"""
    schema = f"trace_migration_{uuid.uuid4().hex}"
    directory = ScriptDirectory.from_config(
        Config(str(Path(__file__).resolve().parents[2] / "alembic.ini"))
    )
    revision = directory.get_revision("ze5f6a7b8c9d")
    assert revision is not None
    async with test_engine.begin() as connection:
        await connection.execute(text(f'CREATE SCHEMA "{schema}"'))
        await connection.execute(text(f'SET LOCAL search_path TO "{schema}"'))
        await connection.execute(text("CREATE TABLE agent_runs (id integer PRIMARY KEY)"))
        await connection.execute(text("INSERT INTO agent_runs (id) VALUES (1)"))

        def migrate(sync_connection, direction: str) -> None:
            with Operations.context(MigrationContext.configure(sync_connection)):
                getattr(revision.module, direction)()

        try:
            await connection.run_sync(migrate, "upgrade")
            assert (
                await connection.execute(text("SELECT id, trace_context FROM agent_runs"))
            ).one() == (1, None)
            context = "00-0af7651916cd43dd8448eb211c80319c-b7ad6b7169203331-03"
            await connection.execute(
                text("UPDATE agent_runs SET trace_context=:context"), {"context": context}
            )
            assert await connection.scalar(text("SELECT trace_context FROM agent_runs")) == context
            await connection.run_sync(migrate, "downgrade")
            assert await connection.scalar(text("SELECT id FROM agent_runs")) == 1
            await connection.run_sync(migrate, "upgrade")
            assert (
                await connection.execute(text("SELECT id, trace_context FROM agent_runs"))
            ).one() == (1, None)
        finally:
            await connection.execute(text(f'DROP SCHEMA "{schema}" CASCADE'))
