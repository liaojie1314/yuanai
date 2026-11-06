"""策略层级解析、Run 钉版本与执行记录版本落库。"""

from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.agent_run import AgentRun
from app.models.assistant import Assistant
from app.models.policy import PolicyScope, PolicyVersion
from app.models.user import User
from app.services.governance import policy_service
from tests.governance_fixtures import synthetic_runtime_model  # noqa: F401


async def _platform_policy(db: AsyncSession, rules: dict[str, object]) -> PolicyVersion:
    version = PolicyVersion(
        scope=PolicyScope.platform.value, version=1, rules=rules, created_by="test"
    )
    db.add(version)
    await db.commit()
    await db.refresh(version)
    return version


async def test_resolve_empty_keeps_legacy_behavior(db: AsyncSession, test_user: User) -> None:
    policy = await policy_service.resolve(db, test_user.tenant_id, test_user.id)
    assert policy.rules == {}
    assert policy.source_version_ids == {}


async def test_layers_merge_only_tighten(db: AsyncSession, test_user: User) -> None:
    await _platform_policy(db, {"denied_tools": ["x"], "limits": {"max_steps": 12}})
    db.add(
        PolicyVersion(
            scope=PolicyScope.user.value,
            tenant_id=test_user.tenant_id,
            user_id=test_user.id,
            version=1,
            rules={"denied_tools": ["y"], "limits": {"max_steps": 4}},
        )
    )
    await db.commit()

    policy = await policy_service.resolve(db, test_user.tenant_id, test_user.id)
    assert sorted(policy.rules["denied_tools"]) == ["x", "y"]
    assert policy.rules["limits"]["max_steps"] == 4
    assert set(policy.source_version_ids) == {"platform", "user"}


async def test_run_pins_policy_versions(
    db: AsyncSession, test_user: User, auth_headers: dict[str, str], client: AsyncClient
) -> None:
    version = await _platform_policy(db, {"denied_tools": []})
    assistant = Assistant(
        user_id=test_user.id,
        tenant_id=test_user.tenant_id,
        name="钉版本助理",
        default_model="runtime-test-model",
    )
    db.add(assistant)
    await db.commit()
    await db.refresh(assistant)

    resp = await client.post(
        "/api/v1/agent/runs",
        headers=auth_headers,
        json={"assistantId": str(assistant.id), "goal": "策略钉版本", "idempotencyKey": "pin-1"},
    )
    assert resp.status_code == 202, resp.text

    # 起跑后发布新版本，已钉 Run 的版本引用不变
    run = await db.get(AgentRun, resp.json()["id"])
    assert run is not None
    assert run.policy_version_ids == {"platform": version.id}
    db.add(
        PolicyVersion(
            scope=PolicyScope.platform.value,
            version=2,
            rules={"denied_tools": []},
            created_by="test",
        )
    )
    await db.commit()
    await db.refresh(run)
    assert run.policy_version_ids == {"platform": version.id}


async def test_execution_records_policy_version(db: AsyncSession, test_user: User) -> None:
    from app.services.tool_runtime_service import ToolRuntimeService
    from app.tools.contracts import ToolRisk

    class _StubRegistry:
        def __init__(self) -> None:
            from app.tools.contracts import ToolSpec

            self.spec = ToolSpec(
                name="stub",
                version="1.0.0",
                description="策略版本桩",
                input_schema={"type": "object"},
                risk_level=ToolRisk.read,
                execution_location="either",
                data_region="local",
            )

        def get_spec(self, name: str) -> object:
            return self.spec

        def validate_arguments(self, name: str, arguments: dict[str, object]) -> dict[str, object]:
            return arguments

    version = await _platform_policy(db, {"denied_tools": []})
    service = ToolRuntimeService.__new__(ToolRuntimeService)
    service.registry = _StubRegistry()  # type: ignore[assignment]
    execution = await service.create_execution(
        user_id=test_user.id,
        tenant_id=test_user.tenant_id,
        tool_name="stub",
        arguments={"k": "v"},
        execution_location="cloud",
        db=db,
        policy_version_id=version.id,
    )
    await db.commit()
    assert execution.policy_version_id == version.id
