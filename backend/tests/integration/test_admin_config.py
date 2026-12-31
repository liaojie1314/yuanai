"""模型与开关 PATCH 的显式空值必须能清除已有治理条件。"""

from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.feature_flag import FeatureFlag
from app.models.model_config import ModelConfig


async def test_model_explicit_null_clears_nullable_fields(
    client: AsyncClient,
    db: AsyncSession,
    operator_auth_headers: dict[str, str],
) -> None:
    """不传与传 null 区分，删除限额/灰度/fallback 时真实落库。"""
    config = ModelConfig(
        model_key="deepseek-v4-flash",
        daily_token_limit=100,
        fallback_model_key="deepseek-v4-pro",
        gray_user_ids=["old"],
        data_region="local",
    )
    db.add(config)
    await db.commit()
    response = await client.put(
        "/api/v1/admin/models/deepseek-v4-flash",
        headers=operator_auth_headers,
        json={"dailyTokenLimit": None, "fallbackModelKey": None, "grayUserIds": None},
    )
    assert response.status_code == 204, response.text
    await db.refresh(config)
    assert config.daily_token_limit is None
    assert config.fallback_model_key is None
    assert config.gray_user_ids is None
    assert config.data_region == "local"


async def test_flag_explicit_null_removes_rollout_conditions(
    client: AsyncClient,
    db: AsyncSession,
    operator_auth_headers: dict[str, str],
) -> None:
    """灰度条件清除后不残留旧条件，同时保持未传字段原值。"""
    flag = FeatureFlag(key="test.rollout", enabled=True, rollout_percent=10, user_ids=["old"])
    db.add(flag)
    await db.commit()
    response = await client.patch(
        "/api/v1/admin/feature-flags/test.rollout",
        headers=operator_auth_headers,
        json={"rolloutPercent": None, "userIds": None},
    )
    assert response.status_code == 204, response.text
    await db.refresh(flag)
    assert flag.rollout_percent is None
    assert flag.user_ids is None
    assert flag.enabled is True
