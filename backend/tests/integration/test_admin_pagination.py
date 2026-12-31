"""动态运营列表必须由服务端处理分页，避免前端只能看到固定上限。"""

from datetime import UTC, datetime, timedelta

from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.agent_run import AgentRun, AgentRunStatus
from app.models.assistant import Assistant
from app.models.automation import Automation
from app.models.safety_event import SafetyEvent
from app.models.tool_runtime import ExecutionNode, ExecutionNodeStatus
from app.models.user import User


async def test_dynamic_admin_lists_apply_limit_and_offset(
    client: AsyncClient,
    db: AsyncSession,
    test_user: User,
    operator_auth_headers: dict[str, str],
) -> None:
    """节点、自动化、运行和安全事件翻页都改变后端结果。"""
    assistant = Assistant(
        user_id=test_user.id,
        tenant_id=test_user.tenant_id,
        name="分页合成助理",
        default_model="deepseek-v4-flash",
    )
    db.add(assistant)
    await db.flush()
    now = datetime.now(UTC)
    for index in range(3):
        moment = now - timedelta(minutes=index)
        db.add(
            ExecutionNode(
                user_id=test_user.id,
                tenant_id=test_user.tenant_id,
                name=f"分页节点{index}",
                platform="linux",
                app_version="0.2.0",
                status=ExecutionNodeStatus.offline,
                last_seen_at=moment,
            )
        )
        db.add(
            Automation(
                user_id=test_user.id,
                tenant_id=test_user.tenant_id,
                assistant_id=assistant.id,
                name=f"分页自动化{index}",
                goal="private goal",
                timezone="UTC",
                created_at=moment,
            )
        )
        db.add(
            AgentRun(
                user_id=test_user.id,
                tenant_id=test_user.tenant_id,
                assistant_id=assistant.id,
                goal="private goal",
                model="deepseek-v4-flash",
                status=AgentRunStatus.failed,
                error_code=f"TEST_{index}",
                created_at=moment,
            )
        )
        db.add(
            SafetyEvent(kind="test.pagination", detail={"code": f"TEST_{index}"}, created_at=moment)
        )
    await db.commit()
    for path, collection, field, expected in (
        ("nodes", "nodes", "name", "分页节点1"),
        ("automations", "automations", "name", "分页自动化1"),
        ("agent-runs", None, "errorCode", "TEST_1"),
        ("safety-events", "events", "kind", "test.pagination"),
    ):
        response = await client.get(
            f"/api/v1/admin/{path}", params={"limit": 1, "offset": 1}, headers=operator_auth_headers
        )
        assert response.status_code == 200
        rows = response.json()[collection] if collection else response.json()
        assert len(rows) == 1, (path, response.text)
        assert rows[0][field] == expected
        assert "private goal" not in response.text


async def test_tenant_pages_do_not_repeat_first_result(
    client: AsyncClient,
    test_user: User,
    operator_auth_headers: dict[str, str],
) -> None:
    """两个个人租户分别出现在不同页面，翻页不是客户端假切换。"""
    first = await client.get(
        "/api/v1/admin/tenants", params={"limit": 1, "offset": 0}, headers=operator_auth_headers
    )
    second = await client.get(
        "/api/v1/admin/tenants", params={"limit": 1, "offset": 1}, headers=operator_auth_headers
    )
    assert len(first.json()["tenants"]) == 1
    assert len(second.json()["tenants"]) == 1
    assert first.json()["tenants"][0]["id"] != second.json()["tenants"][0]["id"]
