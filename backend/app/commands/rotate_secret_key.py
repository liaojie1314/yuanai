"""使用部署环境中的双密钥原子轮换数据库凭据，不接收命令行密钥。"""

import asyncio
import json
import sys

from sqlalchemy.exc import SQLAlchemyError


async def _rotate() -> int:
    from app.core.config import settings

    # 运维输出仅允许计数和结果，禁用 SQL 参数日志。
    settings.debug = False
    from app.core.database import engine
    from app.services.secret_store import DatabaseSecretStore

    try:
        return await DatabaseSecretStore().rotate_key()
    finally:
        await engine.dispose()


def main() -> int:
    """执行轮换并返回退出码；配置或数据库异常只输出固定安全错误码。"""
    if len(sys.argv) != 1:
        print(json.dumps({"status": "failed", "errorCode": "SECRET_ROTATION_ARGUMENTS_REJECTED"}))
        return 2
    try:
        rotated = asyncio.run(_rotate())
    except (RuntimeError, ValueError, SQLAlchemyError, OSError):
        print(json.dumps({"status": "failed", "errorCode": "SECRET_ROTATION_FAILED"}))
        return 1
    print(json.dumps({"status": "success", "rotated": rotated}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
