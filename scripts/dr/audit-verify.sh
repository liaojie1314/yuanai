#!/usr/bin/env bash
# 审计哈希链完整性校验 — Phase 8 §13.4
# 对真实库全量 audit_events 重算哈希链，任何一环对不上即退出非零。
set -euo pipefail
cd "$(dirname "$0")/../../backend"

ALL_PROXY= all_proxy= PYTHONPATH= uv run python - <<'PY'
import asyncio

from sqlalchemy import select

from app.core.database import get_session_local
from app.models.audit import AuditEvent
from app.services.governance.audit_service import verify_chain


async def main() -> None:
    session_factory = get_session_local()
    async with session_factory() as db:
        total = (await db.scalar(select(AuditEvent.id).order_by(AuditEvent.id.desc()).limit(1))) or 0
        ok = await verify_chain(db)
        print(f"审计链校验：{'通过' if ok else '失败'}（共 {total} 条事件）")
        raise SystemExit(0 if ok else 1)


asyncio.run(main())
PY
