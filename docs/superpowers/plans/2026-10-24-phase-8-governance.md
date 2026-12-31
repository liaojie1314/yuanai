# Phase 8 治理、运营后台与可观测性实现计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 把「能运行的 Agent」升级为「用户敢授权、团队能运营、事故可追踪」：RBAC + 多租户 + 哈希链审计 + 预算硬上限 + 模型控制面 + 15 页运营后台 + 用户控制中心 4 页 + OTel/Langfuse/Prometheus/Grafana/GlitchTip 自托管全家桶 + 安全演练与灾备演练，phase-8 十条验收全部本地闭环。

**Architecture:** 治理服务集中在 `backend/app/services/governance/`（rbac/policy/audit/budget/flag/model_registry/cost/tenant/safety/break_glass/retention），admin API 按阶段文档 §12 落在 `api/v1/admin/`；多租户为应用层隔离（tenant_id 全表 + TenantContext 依赖注入，RLS 只出 ADR）；成本唯一真源是 CNY（`model_prices` 版本化），USD 指标按可配汇率折算；可观测容器独立 compose，OTel/Sentry SDK 无端点时 no-op。

**Tech Stack:** FastAPI 0.115 + SQLAlchemy 2.0 async + Alembic + PostgreSQL 16 / pyotp + sentry-sdk + opentelemetry-sdk / Next.js 15 + TanStack Query v5 / vitest + pytest + Playwright / docker compose（全部 tag+digest 双钉）

**Spec:** [`docs/superpowers/specs/2026-10-24-phase-8-governance-design.md`](../specs/2026-10-24-phase-8-governance-design.md)

## Global Constraints

- 前端 TypeScript strict，**禁止 `any` / `object`**；后端 Pydantic v2 + mypy，公共函数必须类型注解 + 中文 docstring
- 注释**只能中文**，禁止写进度/批次信息；TS 导出必须 JSDoc
- 所有 AI 调用必须经 `backend/app/services/ai_service.py`；`packages/` 禁止平台专用 API
- API 接口新增或变更必须同步 `packages/types`；新增文案必须同时进 `zh-CN.json` 与 `en.json`（locale-parity 门禁）
- 后端错误统一 `detail={"code","message"}`；裸 `except` 禁止（Ruff 强制）
- Commit 走 Conventional Commits；scope 只能取 `web|mobile|desktop|backend|ui|core|types|e2e|config`；禁版本号前缀、禁 Co-Authored-By；提交时 `ALL_PROXY= all_proxy=` 清空代理变量
- pnpm/Node 用固定运行时（Node 22.21.1 / pnpm 10.22.0，见 `.codex/runtime-toolchain.md`）；启动/构建一律走 package.json scripts
- docker 镜像 **tag + sha256 digest 双钉**；本机环境问题写 `.codex/environment-issues.md`，不进仓库
- 一个 commit = 一个完整逻辑关注点；`git commit -- <路径>` 指定路径（并行 agent 共用索引）；禁止 `--no-verify`、`--amend`
- 真实后端 E2E 用 `E2E_REAL_BACKEND=1`；截图 1440×900 整页、先修 UI 再截图
- 执行用子 agent（flash 模型，经 workflow 承载，≤2 并发）；每任务完成后本地跑对应测试再 commit

## Review Focus

1. **审计哈希链并发写竞态**——两个事务同时 append 会互覆盖 prev_hash 造成链断裂。→ T3 的 `test_concurrent_append_keeps_chain`（并发 5 写后 verify_chain 通过）
2. **预算并发原子性**——两个 Run 同时判定「未超限」会双超。→ T6 的 `test_concurrent_budget_check_is_atomic`（行锁串行判定，恰好一个被拦）
3. **权限矩阵有端点漏网**——新增 admin 端点忘了挂 `require_permission` 就是裸奔。→ T10 的参数化矩阵测试**从路由注册表自动枚举** `/api/v1/admin/*` 全部路径，任何未声明权限的端点直接测试失败
4. **kill switch 30 秒缓存延迟**——熔断后新 Step 最多 30s 才停，验收「规定时间内停止」不达标。→ T4 的 `test_flag_update_invalidates_cache_immediately`（写路径 bump Redis 版本键，评估路径每次比对版本键）
5. **admin 响应泄漏正文/Secret**——schema 手滑带出 content/密文。→ T10 的 `test_admin_responses_never_contain_raw_content`（断言响应 schema 无 content/secret 明文字段 + support 角色访问 diagnostic 只拿到哈希）

---

## Task 1: 多租户地基与角色列

**Files:**

- Create: `backend/app/models/tenant.py`（Tenant）
- Modify: `backend/app/models/user.py`（+role/tenant_id/is_active/mfa_enabled/mfa_secret_ref/agent_paused）
- Create: `backend/alembic/versions/z1d2e3f4a5b6_add_tenants_and_user_governance_columns.py`
- Create: `backend/app/services/governance/__init__.py`、`backend/app/services/governance/tenant_service.py`
- Modify: `backend/app/api/deps.py`（+`TenantCtx` 类型别名与 `get_tenant_ctx` 依赖）
- Modify: `backend/app/core/config.py`（+`platform_admin_user_ids`、`fx_cny_per_usd: float = 7.2`、`agent_default_max_tokens/cost_cny/duration_seconds`、`agent_max_reenqueue: int = 3`）
- Modify: `backend/tests/conftest.py`（`_TRUNCATE_SQL` 补 `tenants`）
- Test: `backend/tests/integration/test_tenant_models.py`、`backend/tests/unit/test_tenant_service.py`

**Interfaces:**

- Produces: `Tenant(id, name, namespace, kind, created_at)`；`User.role: str`（7 值白名单）、`User.tenant_id`、`User.is_active`、`User.agent_paused`、`User.mfa_enabled`、`User.mfa_secret_ref`
- Produces: `ensure_personal_tenant(db, user) -> Tenant`（幂等：无则建 `namespace=token_hex(16)`，名 `personal:{username}`）；`ensure_platform_admin(db, user)`（id 在 env 白名单时置 `role="platform_admin"`）
- Produces: `TenantCtx = tuple[uuid.UUID, uuid.UUID, str]`（tenant_id, user_id, role）与依赖 `get_tenant_ctx(current_user) -> TenantCtx`

- [ ] **Step 1: 失败测试**：建租户幂等、namespace 唯一且 32 hex、role 白名单拒绝非法值（应用层校验函数 `validate_role`）、`get_tenant_ctx` 返回三元组、存量用户迁移后 tenant_id 非空
- [ ] **Step 2: 跑测试确认失败**：`cd backend && uv run pytest tests/integration/test_tenant_models.py tests/unit/test_tenant_service.py -q`
- [ ] **Step 3: 实现模型、迁移（建表 + users 加列 + 回填：每存量用户建租户并回填 tenant_id）、service、依赖**
- [ ] **Step 4: 迁移在真实库验证**：`docker compose up -d postgres && uv run alembic upgrade head`，`alembic heads` 单头 `z1d2e3f4a5b6`，`downgrade -1` 后重升
- [ ] **Step 5: 跑测试通过 + commit**：`feat(backend): add tenants table and user governance columns`

## Task 2: tenant_id 全表回填与 TenantContext 写入接线

**Files:**

- Create: `backend/alembic/versions/z2e3f4a5b6c7_add_tenant_id_to_core_tables.py`
- Modify: `backend/app/models/{conversation,file,agent_run,tool_runtime,approval,memory,knowledge,skill,automation,assistant,persona,media_generation_task}.py`（模型加 `tenant_id` 列，仅 Task 1 清单中的表）
- Modify: 写入这些表的 service 创建点（`conversation_service`、`chat_service`、`api/v1/agent.py` 建 Run、`approval_service.create_request`、`memory_*`、`knowledge_service`、`skill_service`、`automation_service`、`assistant_service`、`tool_runtime_service`、`media worker`、节点注册）——创建时显式填 `tenant_id=ctx.tenant_id`；**对象存储新上传 key 前缀 `tenant/{namespace}/…`（file_service 上传路径 + 读取兼容无前缀旧 key）**
- Test: `backend/tests/integration/test_tenant_isolation.py`

**Interfaces:**

- Consumes: Task 1 的 `TenantCtx`/`ensure_personal_tenant`
- Produces: 全部核心表的 `tenant_id` 列（nullable=False 带 server_default 回填后去 default）；迁移后**对账断言**：清单内每表零 NULL

- [ ] **Step 1: 失败测试**：用户 A 的 Run/会话/记忆对用户 B 的直接查询不可达（现有接口已按 user 过滤，此测试锁住 tenant_id 列被正确填充：A 创建 → 断言行 tenant_id == A.tenant_id）；跨租户构造行（直接写库）后经 API 全部 404
- [ ] **Step 2: 跑测试确认失败**
- [ ] **Step 3: 实现迁移（ADD COLUMN + UPDATE FROM users + SET NOT NULL + 索引）与各创建点填列**
- [ ] **Step 4: 真实库迁移验证 + 对账**：`alembic upgrade head`，SQL 对账每表 `COUNT(*) WHERE tenant_id IS NULL` = 0
- [ ] **Step 5: 全量后端测试回归**（改动面大，`uv run pytest tests/unit tests/integration -q`）+ commit：`feat(backend): backfill tenant_id across agent core tables`

## Task 3: RBAC 权限矩阵与依赖工厂

**Files:**

- Create: `backend/app/services/governance/rbac_service.py`
- Modify: `backend/app/api/deps.py`（+`require_permission(perm)` 依赖工厂）
- Modify: `backend/app/api/v1/admin_agent.py`（白名单门禁 → `require_permission("admin.runs:read")`）
- Modify: `backend/app/services/auth_service.py`（登录成功后调 `ensure_platform_admin`；`get_current_user` 校验 `is_active`，inactive → 401 `AUTH_ACCOUNT_DISABLED`）
- Modify: `backend/tests/integration/test_agent_api.py`（admin 相关用例改用角色 fixture）
- Test: `backend/tests/unit/test_rbac_service.py`、`backend/tests/integration/test_rbac_dependency.py`

**Interfaces:**

- Produces: `PERMISSIONS` 常量集（spec §5.1 全部权限点）、`ROLE_PERMISSIONS: dict[str, frozenset[str]]`、`has_permission(role, perm) -> bool`
- Produces: `require_permission(perm: str)` FastAPI 依赖（403 `GOV_PERMISSION_DENIED`）；`admin_user`/`operator_user`/`support_user`/`security_admin_user` 测试 fixtures（conftest）

- [ ] **Step 1: 失败测试**：矩阵单元测试（platform_admin 全量、security_admin 只治安全簇、operator 无 break_glass:approve、workspace_* 零权限、user 零 admin 权限）；集成：非管理员访问 `/api/v1/admin/agent-runs` 403、operator 200、inactive 用户 401
- [ ] **Step 2: 跑测试确认失败**
- [ ] **Step 3: 实现 + 迁移既有 admin 门禁**
- [ ] **Step 4: 测试通过 + commit**：`feat(backend): add RBAC permission matrix and dependency factory`

## Task 4: 审计日志哈希链

**Files:**

- Create: `backend/app/models/audit.py`、`backend/alembic/versions/z3f4a5b6c7d8_add_audit_events.py`（含触发器 `audit_events_immutable`）
- Create: `backend/app/services/governance/audit_service.py`
- Modify: `backend/app/services/auth_service.py`（登录/注册/刷新/登出/MFA 事件埋点）、`approval_service.py`（创建/决定）、`api/v1/agent.py`（Run 创建）、`tool_runtime_service.py`（risk ≥ high 的 ToolExecution 落 `tool.high_risk_call` 审计，detail 只带 `arguments_hash`）
- Test: `backend/tests/unit/test_audit_service.py`、`backend/tests/integration/test_audit_events.py`

**Interfaces:**

- Produces: `AuditEvent` 模型（spec §4.1 列）；`async record(db, *, action: str, actor: User | None, tenant_id: UUID | None, resource_type: str, resource_id: str, outcome: Literal["success","failure","denied"], detail: dict) -> None`（同事务 append，末条 `FOR UPDATE`）
- Produces: `hash_event(prev_hash: str, evt_fields: dict) -> str`（`sha256(prev_hash + json.dumps(fields, sort_keys, ensure_ascii=False))`）；`async verify_chain(db, limit=1000) -> bool`
- Produces: `audit_events_no_update_delete` 触发器（BEFORE UPDATE OR DELETE 抛 `'audit_events is append-only'`）

- [ ] **Step 1: 失败测试**：链首 prev_hash 为 64 个 `0`；顺序 append 可 verify；UPDATE/DELETE 被触发器拒（sqlalchemy 报 StatementError）；`test_concurrent_append_keeps_chain`（asyncio.gather 5 写 → verify_chain True）；埋点冒烟（登录后 audit_events 出现 `auth.login`，detail 无正文字段）
- [ ] **Step 2: 确认失败 → Step 3: 实现**（触发器用迁移 `op.execute` 建函数+触发器，downgrade 删）
- [ ] **Step 4: 测试通过 + commit**：`feat(backend): add hash-chained append-only audit log`

## Task 5: feature flags 与 kill switch

**Files:**

- Create: `backend/app/models/feature_flag.py`、`backend/alembic/versions/z4a5b6c7d8e9_add_feature_flags.py`
- Create: `backend/app/services/governance/flag_service.py`
- Modify: `backend/app/services/agent/access.py`（`is_agent_enabled_for` 变 env && DB 双闸 && `agent.paused` flag && `users.<id>.agent_paused`）
- Modify: `backend/app/services/agent/coordinator.py`（Step 循环前查 `tool.<name>.disabled` → `TOOL_KILLED` 失败；agent 暂停 → Run 置 `waiting`）
- Test: `backend/tests/unit/test_flag_service.py`、`backend/tests/integration/test_kill_switch.py`

**Interfaces:**

- Produces: `FeatureFlag` 模型；`async enabled(db, key: str, user: User | None, client_version: str | None = None) -> bool`（全局→tenant allowlist→user allowlist→semver 区间→百分比 `int(sha1(f"{key}:{user_id}").hexdigest(),16)%100 < pct`）；缓存：进程内 30s TTL + 每次评估比对 Redis 版本键 `gov:flags:version`（写路径 INCR）
- Produces: `TOOL_DISABLED_PREFIX = "tool."`、`MODEL_DISABLED_PREFIX = "model."`、`NODE_DISABLED_PREFIX = "node."`

- [ ] **Step 1: 失败测试**：各级作用域判定；百分比分桶稳定（同 user 两次同值）；semver 区间匹配（`>=1.2.0 <2.0.0`）；`test_flag_update_invalidates_cache_immediately`（改 flag 后新评估立即可见）；kill switch 集成：置 `tool.web_search.disabled` → coordinator Step 失败 `TOOL_KILLED` + safety_event 落库；置 `agent.paused` → 新 Run 拒绝创建
- [ ] **Step 2: 确认失败 → Step 3: 实现**
- [ ] **Step 4: 测试通过 + commit**：`feat(backend): add db-backed feature flags with kill switch semantics`

## Task 6: 模型控制面（configs + prices + 熔断/fallback/灰度）

**Files:**

- Create: `backend/app/models/model_config.py`、`backend/alembic/versions/z5b6c7d8e9f0_add_model_configs_and_prices.py`
- Create: `backend/app/services/governance/model_registry_service.py`
- Modify: `backend/app/services/ai_service.py`（模型列表/解析接 effective catalog：disabled/circuit open 抛 `MODEL_DISABLED`/`MODEL_CIRCUIT_OPEN`；fallback 同能力模型选择）
- Modify: `backend/app/models/agent_run.py`（+`requested_model`）与 `api/v1/agent.py`、`chat_service`（记录 requested vs actual）
- Test: `backend/tests/unit/test_model_registry_service.py`、`backend/tests/integration/test_model_governance.py`

**Interfaces:**

- Produces: `ModelConfig`（key PK, enabled, display_name, daily_token_limit, gray_tenant_ids/gray_user_ids, fallback_model_key, circuit_state/circuit_reason/circuit_opened_at）、`ModelPrice`（prices JSON 7 键 CNY）
- Produces: `async effective_catalog(db) -> list[EffectiveModel]`（代码目录 ⨝ configs ⨝ 当前价）；`async price_for(db, model_key, at: datetime | None) -> dict[str, Decimal | None]`（版本化取当时价）；`async open_circuit(db, key, reason)`/`close_circuit`
- Consumes: Task 5 的 `model.<key>.disabled` 前缀（disabled 判定 = configs.enabled 或 flag）

- [ ] **Step 1: 失败测试**：无配置行 = 代码目录默认行为不变（兼容存量）；disabled → `/api/v1/models` 不列出 + 创建 Run 409 `MODEL_DISABLED`；circuit open 同；fallback 记录 `requested_model != model` + 原因；灰度 tenant allowlist 外不可用；价格版本化（两条 effective_from 取晚者；历史时点取当时）
- [ ] **Step 2: 确认失败 → Step 3: 实现**（初始价格迁移从模型目录静态 pricing 写入 `model_prices` 首版）
- [ ] **Step 4: 测试通过 + commit**：`feat(backend): add model control plane with circuit breaker and versioned prices`

## Task 7: 预算与成本核算（S1 + M7 关闭）

**Files:**

- Create: `backend/app/models/budget.py`（UserBudget）、`backend/alembic/versions/z6c7d8e9f0a1_add_budgets_and_run_cost_columns.py`（+`agent_runs.estimated_cost_cny`、`waiting_budget` 状态、automations 三预算列）
- Create: `backend/app/services/governance/budget_service.py`、`cost_service.py`
- Modify: `backend/app/services/agent/coordinator.py`（`CoordinatorBudget.max_cost_usd` → `max_cost_cny`；片段成本 CNY 累加进 `run.estimated_cost_cny`；`_budget_error` 判 CNY；指标上报处 USD = cny/fx）
- Modify: `backend/app/workers/agent_worker.py`（构造时 `budget=budget_service.effective_budgets(...)`——S1 接线；Run 前硬上限预检 → `waiting_budget`）
- Modify: `backend/app/workers/recovery_worker.py`（`waiting_budget` Run 在预算窗口重置后转回 queued）
- Test: `backend/tests/unit/test_budget_service.py`、`backend/tests/unit/test_agent_metrics.py`（成本指标改断言）、`backend/tests/integration/test_budget_enforcement.py`

**Interfaces:**

- Produces: `async effective_budgets(db, user, automation=None) -> CoordinatorBudget`（policy ∩ user_budgets ∩ automation ∩ config 默认，数值取 min）
- Produces: `async spend_in_window(db, user_id, start: datetime) -> tuple[int, Decimal]`（窗口 token/cny 合计，`FOR UPDATE` 锁 `user_budgets` 行保证并发原子）
- Produces: `cost_service.estimate_cny(prices: dict, input_tokens: int, output_tokens: int) -> Decimal`

- [ ] **Step 1: 失败测试**：`test_concurrent_budget_check_is_atomic`（两个协程同时过闸只放一个）；软提醒阈值发通知；硬上限 → Run `waiting_budget` + safety_event，窗口重置恢复；automation 独立预算生效；`agent_estimated_cost_usd` 指标值 = CNY 增量/7.2（改 fx 后随动）；无预算配置时默认 config 上限生效（S1 的行为面）
- [ ] **Step 2: 确认失败 → Step 3: 实现**
- [ ] **Step 4: 测试通过 + commit**：`feat(backend): enforce user and automation budgets with CNY cost accrual`

## Task 8: Policy 层级与版本钉住

**Files:**

- Create: `backend/app/models/policy.py`、`backend/alembic/versions/z7d8e9f0a1b2_add_policy_versions.py`（+`tool_executions.policy_version_id`、`agent_runs.policy_version_ids`、**`knowledge_sources.max_data_classification`、`mcp_servers.max_data_classification`** 两分级列）
- Create: `backend/app/services/governance/policy_service.py`
- Modify: `backend/app/services/agent/policy.py`（PolicyEngine.decide 扩展：接 EffectivePolicy——denied_tools/kill 联动/数据分级 ceiling vs ToolSpec 分级/allowed_domains）
- Modify: `backend/app/tools/contracts.py`（ToolSpec +`data_classification` 字段，注册表各工具补声明）
- Modify: `backend/app/services/agent/coordinator.py`（Run 启动时 resolve + 钉 `policy_version_ids`；Step 执行把 version_id 写进 tool_execution）
- Test: `backend/tests/unit/test_policy_service.py`、`backend/tests/integration/test_policy_enforcement.py`

**Interfaces:**

- Produces: `PolicyVersion` 模型；`EffectivePolicy`（rules 合并结果 + `source_version_ids: dict[str, int]`）；`async resolve(db, tenant_id, user_id, assistant_id) -> EffectivePolicy`；`merge_rules(lower, upper) -> dict`（数值 min、allow 交集、deny 并集）
- Produces: rules 键校验 `RULE_KEYS`（spec §6.1 全键）

- [ ] **Step 1: 失败测试**：层级合并只紧不松（8 组参数化用例：数值/allow/deny 各向）；版本切换不影响运行中 Step（Run 钉版本后新建版本，Step 判定仍按旧版）；restricted 分级工具在 ceiling=sensitive 时 `PolicyDecision(False,"DATA_CLASSIFICATION_DENIED")`；domain 不在 allowlist 拒绝；无任何 policy 行 = 现行为不变（兼容）
- [ ] **Step 2: 确认失败 → Step 3: 实现**
- [ ] **Step 4: 测试通过 + commit**：`feat(backend): add hierarchical versioned policies pinned per run`

## Task 9: TOTP MFA

**Files:**

- Modify: `backend/pyproject.toml`（+`pyotp`）
- Create: `backend/app/services/governance/mfa_service.py`
- Modify: `backend/app/api/v1/auth.py`（+`POST /auth/mfa/setup|verify|challenge`、`DELETE /auth/mfa`；登录返回 `mfa_required` + 短时 `mfa_token`）、`auth_service.py`
- Test: `backend/tests/unit/test_mfa_service.py`、`backend/tests/integration/test_mfa_flow.py`

**Interfaces:**

- Produces: `mfa_service.begin_enrollment(user) -> tuple[str, str]`（secret + otpauth URI；密文经 TenantSecretStore 存，`mfa_secret_ref` 落列）；`verify_and_enable(db, user, code) -> list[str]`（恢复码 10 条，bcrypt 哈希存 detail）；`challenge(db, mfa_token, code) -> AuthTokens`；防重放：`last_totp_counter` 存 Redis `gov:mfa:{user_id}:counter`
- Produces: 管理员角色（operator/security_admin/platform_admin）密码通过但未过 MFA → 登录响应 `{mfa_required: true, mfa_token}` 不发 JWT；break-glass 批准消费同一验证

- [ ] **Step 1: 失败测试**：管理员无 MFA 登不进（无 JWT）；两步流程通过；同时间片重放拒绝；恢复码一次性；普通用户可选开启不强制；`mfa_secret_ref` 在库、明文不落任何表
- [ ] **Step 2: 确认失败 → Step 3: 实现**
- [ ] **Step 4: 测试通过 + commit**：`feat(backend): add TOTP MFA mandatory for admin roles`

## Task 10: break-glass 与 Run 诊断

**Files:**

- Create: `backend/app/models/break_glass.py`、`backend/alembic/versions/z8e9f0a1b2c3_add_break_glass.py`
- Create: `backend/app/services/governance/break_glass_service.py`、`backend/app/api/v1/admin/runs.py`（诊断端点）
- Modify: `backend/app/services/notification_service.py`（复用发送，不加新通道）
- Test: `backend/tests/unit/test_break_glass_service.py`、`backend/tests/integration/test_run_diagnostics.py`

**Interfaces:**

- Produces: `async request(bg fields) -> BreakGlassRequest`、`async approve(db, req, approver, totp_code) -> BreakGlassRequest`（security_admin + 有效 TOTP）、`async active_window(db, target_user_id) -> BreakGlassRequest | None`（过期自动标 expired）
- Produces: `GET /admin/agent-runs/{id}/diagnostic`：时间线（状态机事件 + steps + 错误码）、参数默认 `{"fields": [...], "arguments_hash": "..."}`；窗口内且字段在清单才给明文；`POST /admin/agent-runs/{id}/steps/{n}/retry`（仅 `tool_executions.idempotency_key` 满足幂等条件）
- Produces: `POST /me/diagnostics/grant`（用户主动授权，一次一 Run 限定字段时限，同一消费出口）

- [ ] **Step 1: 失败测试**：无窗口访问 diagnostic 全哈希；窗口内只放开清单字段；过期/撤销后立刻收回；approve 无 TOTP/非 security_admin 拒；全程 audit（request/approve/start/end）+ 目标用户收到通知；用户主动授权路径等效；retry 对无幂等键 Step 拒 409；**无任何「强制标记成功」端点**（断言 OpenAPI paths 无该路由）
- [ ] **Step 2: 确认失败 → Step 3: 实现**
- [ ] **Step 4: 测试通过 + commit**：`feat(backend): add break-glass flow and redacted run diagnostics`

## Task 11: admin API 全家 + DLQ + 限流 + 心跳（含 S6）

**Files:**

- Create: `backend/app/api/v1/admin/{users,tenants,models,costs,policies,audit,system,tools,queues,flags,safety,break_glass}.py`（runs.py 已在 T10）
- Create: `backend/app/services/governance/{safety_service,cost_service 扩展,usage_queries.py}`、`backend/app/services/rate_limit.py`
- Modify: `backend/app/api/v1/tools.py`（+`GET /tool-executions/{id}` 快照——S6）、MCP 启停/测试/删除端点——S6
- Modify: `backend/app/main.py`（挂 admin 路由树 + 限流中间件；`/health` 增强 DB/Redis 探活）、`backend/app/workers/{agent_worker,recovery_worker,automation_scheduler,memory_worker,node_sweeper}.py`（心跳写 `worker:heartbeat:{name}`）
- Modify: `backend/app/workers/recovery_worker.py`（重投超 `agent_max_reenqueue` → `failed` + `agent:dlq` RPUSH + safety_event；副作用未知标 `dlq_note="manual_reconciliation"`）
- Modify: `backend/app/core/metrics.py`（+治理指标 6 个）
- Test: `backend/tests/integration/test_admin_api_matrix.py`、`backend/tests/integration/test_queues_and_dlq.py`、`backend/tests/unit/test_rate_limit.py`、`backend/tests/test_health.py`（改断言）

**Interfaces:**

- Produces: 权限矩阵参数化测试**自动枚举** `app.routes` 中 `/api/v1/admin/*`，与 `EXPECTED_ADMIN_PERMS`（路径→权限点）对照：未声明权限的端点 fail、角色×端点 200/403 全断言
- Produces: `GET /admin/overview`（成功率/P50/P95 直方图分桶/排队时长/活跃用户/工具成功率/审批等待/节点在线率/成本，全聚合）；`GET /admin/usage/cost?group_by=`；`GET /admin/queues`（depth/oldest/consumed_per_min/heartbeats）；DLQ retry 仅错误码白名单（`MODEL_FAILED` 等无副作用类）
- Produces: `rate_limit.fixed_window(redis, key, limit_per_min) -> bool`（分钟桶，抽自 WebhookGuard 语义，Webhook 改调它）

- [ ] **Step 1: 失败测试**：矩阵测试（7 角色 × 全 admin 端点）；`test_admin_responses_never_contain_raw_content`（overview/usage/diagnostic 响应 JSON 序列化后不含 "content"/"secret"/"token" 键——白名单豁免哈希字段）；DLQ 入队/白名单 retry/manual_reconciliation 拒自动重放；限流触发 429 + `gov_rate_limited_total`；`/health` 停 Redis 后如实标 degraded；心跳键 TTL 60s
- [ ] **Step 2: 确认失败 → Step 3: 实现**
- [ ] **Step 4: 全量后端回归 + commit**：`feat(backend): add admin api surface with dlq, rate limiting and worker heartbeats`

## Task 12: 用户控制中心 API

**Files:**

- Create: `backend/app/api/v1/me.py`（spec §8 全部 `/me/*` 端点）
- Create: `backend/app/models/data_rights.py`（DeletionJob, DataRetention）、`backend/alembic/versions/z9f0a1b2c3d4_add_data_rights.py`
- Create: `backend/app/services/governance/{retention_service,export_service}.py`、`backend/app/services/governance/deletion_worker.py`（API 进程内 asyncio，media worker 同模式）
- Modify: `backend/app/main.py`（lifespan 启动 deletion/retention 周期任务）、节点网关已有本地清除通道复用
- Test: `backend/tests/integration/test_me_governance.py`、`backend/tests/unit/test_export_service.py`

**Interfaces:**

- Produces: `GET /me/permissions`（工具/连接/设备/记忆/自动化 + 各项 last_used_at 与 run_id）；`POST /me/agent-pause`（写 users.agent_paused + 审计）；`POST /me/revoke-all/{connections|devices}`
- Produces: `POST /me/data/export` → job → `GET /me/data/export/{id}/download`（JSON 包：会话/Run 元数据/记忆/知识元数据/Skills/自动化/审计摘要）；`POST /me/data/delete`（scope 枚举，异步进度）；`PUT /me/retention`；`GET /me/nodes`；`POST /me/nodes/{id}/purge-local`（节点离线 → 409 `NODE_OFFLINE`，不静默）

- [ ] **Step 1: 失败测试**：权限总览聚合字段齐全；暂停后新 Run 创建被拒（`AGENT_PAUSED`）；撤销全部设备后节点 token 失效（复用既有撤销路径断言）；导出包含七类且**不含本机正文**（S17 既有约束顺带断言 local_node content 为 null）；删除 job 进度推进到 completed 且数据真删；保留策略触发清理（fake 时间）
- [ ] **Step 2: 确认失败 → Step 3: 实现**
- [ ] **Step 4: 测试通过 + commit**：`feat(backend): add user control center apis for permissions, budgets and data rights`

## Task 13: packages types + core 全量接线

**Files:**

- Modify: `packages/types/src/index.ts`（+Governance 段：Tenant/UserRole/Permission/AuditEvent/FeatureFlag/ModelConfig/ModelPrice/UserBudget/PolicyVersion/SafetyEvent/BreakGlassRequest/DiagnosticRun/DlqItem/QueueStats/UsageAggregate/MePermissions/DataJob 等，全部 JSDoc）
- Create: `packages/core/src/api/{governance,admin,me}.ts`、`packages/core/src/hooks/{useGovernance,useAdmin,useMe}.ts`（或按域拆多文件，遵循现有 16 hooks 命名）
- Test: `packages/core/src/api/__tests__/{governance,admin,me}.test.ts`、hooks 测试（MSW）

**Interfaces:**

- Consumes: Task 10-12 的后端 schema（字段名逐一对齐，camelCase 映射沿用现有 apiClient 惯例）
- Produces: `getAdminOverview()`、`listAuditEvents(params)`、`updateFeatureFlag(key, patch)`、`openModelCircuit(key, reason)`、`getMyPermissions()`、`setMyBudgets()`、`requestDataExport()` 等全部函数 + 对应 hooks（query key 规范 `['admin', …]`/`['me', …]`）

- [ ] **Step 1: 失败测试**：api 层 URL/method/参数序列化断言（MSW）；hooks 的 enabled/loading/失效断言
- [ ] **Step 2: 确认失败 → Step 3: 实现** — Step 4: `pnpm --filter @yuanai/core test:unit` 通过 + commit：`feat(core): add governance, admin and me api clients with hooks`

## Task 14: 独立 Admin Web 应用与 15 页后台

**Files:**

- Create: `apps/admin/package.json`、Next.js/TypeScript/Vitest/Playwright 配置与独立应用入口（复用已安装的框架版本）
- Create: `apps/admin/src/app/` 的登录/MFA 与后台布局、15 个管理页面（根路径进入 `/overview`）
- Create: `apps/admin/src/components/admin/{AdminShell,OverviewCards,AdminTable,UserRowActions,FlagToggle,CircuitButton,DlqActions,DiagnosticViewer,…}.tsx`
- Move: 原用户 Web 中的管理页面迁入 `apps/admin`；旧地址如保留只做固定后台地址跳转，不传递 token
- Create: `apps/admin/src/i18n/messages/{zh-CN,en}.json`、独立主题与双语门禁；认证/类型/API/UI 通过现有共享包复用
- Modify: 根 `package.json`（`dev:admin`、`build:admin` 及运行时预检）、工作区锁文件与必要的 Turbo/CI 配置、开发文档
- Test: `apps/admin/src/components/admin/__tests__/{AdminShell,OverviewCards,FlagAdminPage,AuditLogPage}.test.tsx`（MSW；其余页覆盖数据、空与错误态）

**Interfaces:**

- Consumes: Task 13 hooks 与既有登录/MFA API；403 屏按实际权限点判断
- Produces: 独立 `@yuanai/admin` 应用，`pnpm dev:admin` 默认 3004 端口，`pnpm build:admin` 单独构建
- Produces: 15 页路由 ↔ `ADMIN_NAV` 清单双向 parity 测试（照抄 agentCenters 模式）

- [ ] **Step 1: 失败测试**：parity 测试 + 每页渲染用例 + 非 admin 角色 403 屏 + kill switch 按钮可用性（enabled 属性）+ i18n 英文断言一条
- [ ] **Step 2: 确认失败 → Step 3: 实现**（表格原语先行，页面薄组装；诊断查看器默认只显示哈希，窗口内字段按后端返回放开）
- [ ] **Step 4: `pnpm --filter @yuanai/admin test:unit` + typecheck/lint/独立构建 + commit**：`feat(web): add standalone admin app with governance console`

## Task 15: 用户控制中心 4 页（含 S47）

**Files:**

- Create: `apps/web/src/app/(main)/agent/{permissions,usage,data,devices}/page.tsx` + `components/agent/{PermissionsCenter,UsageCenter,DataRightsCenter,DevicesCenter}.tsx`
- Modify: `apps/web/src/components/chat/agentCenters.ts`（+4 入口）、`components/agent/AgentSettings.tsx`（S47：默认助理下拉改真调 `updateAssistant`）
- Modify: i18n 双语键
- Test: `apps/web/src/components/agent/__tests__/{PermissionsCenter,UsageCenter,DataRightsCenter,DevicesCenter}.test.tsx`、`agentCenters.test.ts`（自动覆盖新页）

- [ ] **Step 1: 失败测试**：四中心渲染 + 暂停按钮确认流 + 预算表单提交断言 PUT payload + S47 用例（选助理 → 保存 → `updateAssistant` 被调）+ 错误 detail 码渲染（复用 apiError）
- [ ] **Step 2: 确认失败 → Step 3: 实现** — Step 4: web 测试 + commit：`feat(web): add user control centers for permissions, usage, data rights and devices`

## Task 16: OTel trace 串联 + /health + Sentry + 治理指标

**Files:**

- Modify: `backend/pyproject.toml`（+`opentelemetry-sdk`、`opentelemetry-instrumentation-{fastapi,sqlalchemy,redis,httpx}`、`sentry-sdk`）
- Create: `backend/app/observability/{__init__,tracing,redaction}.py`
- Modify: `backend/app/main.py`（启动时 init tracing——env `OTEL_EXPORTER_OTLP_ENDPOINT` 未设则完全 no-op；sentry_sdk.init 同理 DSN 未设不初始化）
- Modify: `backend/app/services/agent/{coordinator,queue}.py`（span 树 per spec §10.2；QueueItem +`trace_context` 兼容旧负载）
- Test: `backend/tests/unit/test_redaction.py`、`backend/tests/integration/test_tracing_spans.py`（in-memory span exporter 断言 span 树与属性白名单）

**Interfaces:**

- Produces: `tracing.setup() -> TracerProvider | None`；`redaction.scrub_attributes(attrs: dict) -> dict`（白名单外丢 + `gov_redaction_dropped_total` 计数）；span 命名 `agent.run/context.build/model.call/policy.evaluate/approval.wait/tool.execute/sandbox.start/artifact.store/memory.extract`
- Produces: worker 侧 `extract_context(item) -> context`（traceparent 续链）

- [ ] **Step 1: 失败测试**：span 树结构（run 下挂 model.call/tool.execute 子 span）；属性含 token/prompt 的键被丢且计数；无 env 时 setup 返回 None 且主链路零报错；QueueItem 无 trace_context 字段时反序列化不崩（旧负载兼容）
- [ ] **Step 2: 确认失败 → Step 3: 实现** — Step 4: 测试 + commit：`feat(backend): add otel tracing with redaction and queue context propagation`

## Task 17: 可观测 compose 全家桶 + Grafana provisioning

**Files:**

- Create: `docker-compose.observability.yml`（otel-collector、langfuse-web、langfuse-worker、clickhouse、prometheus、postgres-exporter、redis-exporter、grafana、glitchtip——**全部 tag+digest 双钉**，digest 用 registry API 查询取值记录进 .codex/）
- Create: `observability/{otelcol/config.yaml,prometheus/prometheus.yml,grafana/provisioning/{datasources,dashboards,alerting}/*,dashboards/*.json}`
- Modify: `package.json`（+`dev:observability`、`sbom:generate` script）、`scripts/observability.mjs`、`docs/dev-guide.md`（能力依赖表 + 启停命令）

**Interfaces:**

- Produces: `pnpm dev:observability` 一键起栈（等健康检查通过）；Grafana `http://127.0.0.1:3002`（admin/admin 引导，env 可改）；Langfuse `127.0.0.1:3001`；dashboard：Agent 运行概览（8 指标 + 治理指标）、成本、队列与心跳
- Produces: 告警规则：Run 失败率 >20%（5m）、P95 时长 >300s、审批等待 P95 >600s、recovery >5/10m、预算拦截 >10/h

- [ ] **Step 1: 镜像钉版调研**（WebFetch registry API 取 digest，**只读查询**）；**Step 2: 写 compose + provisioning**
- [ ] **Step 3: 本地实测**：`pnpm dev:observability` 起栈 → `dev:real` 起主链路 → 跑一次真实 Agent Run → Grafana 面板出数、Langfuse 出 trace、Prometheus targets 全 UP（curl 验证 + 截图存证）
- [ ] **Step 4: commit**：`feat(config): add self-hosted observability stack with provisioned dashboards`

## Task 18: 安全工程（threat model + SBOM + 轮换 + ADR + SLO/Runbook）

**Files:**

- Create: `docs/security/threat-model.md`（§9.1 清单逐威胁 STRIDE + 缓解 + 残余风险）、`docs/adr/0001-tenant-isolation-app-layer.md`、`docs/slo.md`、`docs/runbooks/{alert-run-failure,alert-approval-stall,kill-switch,provider-circuit,dlq-reconciliation}.md`
- Create: `scripts/generate-sbom.mjs`（离线解析双 lockfile → CycloneDX JSON）、`scripts/rotate-secret-key.mjs`（调后端管理命令重加密，审计）
- Modify: `package.json`（sbom script 已在 T17 加）、`docs/README.md` 索引

- [ ] **Step 1: 文档与脚本实现**；**Step 2: 验证**：`pnpm sbom:generate` 产出含两 lockfile 全部包的 JSON；轮换脚本在真实栈演练一次（旧密文可读→重加密→新钥可读旧钥不可读→audit 落库）
- [ ] **Step 3: commit**：`docs: add phase-8 security engineering docs, sbom and key rotation`

## Task 19: 演练与灾备

**Files:**

- Test: `backend/tests/integration/test_security_drills.py`（§13.3 六项：诱导外发未审批拒、MCP schema 替换拒、撤销节点重放拒、重复副作用幂等、管理员泄漏最小影响=矩阵+MFA+审计链复核、熔断后新 Run 阻断）
- Create: `scripts/dr/{pitr-drill.sh,redis-loss-drill.sh,minio-version-restore.sh,audit-verify.sh}`、`docs/dr-drills.md`（RPO/RTO 实测记录）
- Modify: `docker-compose.yml`（postgres 加 WAL 归档参数 + 归档卷）、MinIO 桶版本化（init 脚本）

- [ ] **Step 1: 写演练测试**（多数复用既有注入点断言）→ **Step 2: 四个 DR 脚本在本地真实跑一遍并记录 RPO/RTO 到 docs/dr-drills.md**
- [ ] **Step 3: commit**：`test(backend): add phase-8 security drills and dr rehearsal scripts`

## Task 20: E2E、真机回归、本地 CI 与文档回写

**Files:**

- Test: `apps/admin/tests/e2e/governance.spec.ts`（独立后台真实栈：管理员 MFA 登录 → overview 有数 → kill switch 关工具 → 审计页见记录）
- Test: `apps/web/tests/e2e/governance.spec.ts`（用户 Web：设预算 → 超限 Run waiting → 权限总览撤销设备）
- Modify: `docs/master-plan.md`（§0 登记 Phase 8 条目状态 + 新债、§1 Phase 8 → ✅/🟡、§2.15 交付证据）、`README.md`、`CLAUDE.md`、`AGENTS.md`（能力清单同步）、`docs/README.md`
- 回归: 桌面 Electron 冒烟（登录+对话）、Android 模拟器冒烟（adb reverse 真实后端，登录+对话）

- [ ] **Step 1: E2E 真实栈跑通**（先 `pnpm dev:real` 与 `pnpm dev:admin`；分别用 `E2E_REAL_BACKEND=1 pnpm --filter @yuanai/web test:e2e governance --project=chromium` 和 `E2E_REAL_BACKEND=1 pnpm --filter @yuanai/admin test:e2e governance --project=chromium`）
- [ ] **Step 2: 桌面/移动冒烟 + 截图**（改到的界面重截：用户面板入口、admin 壳）
- [ ] **Step 3: 本地全量 CI**：`pnpm typecheck && pnpm lint && pnpm format:check && pnpm test:unit && pnpm test:coverage` + 后端 `uv run pytest tests/unit tests/integration -q` + ruff + mypy
- [ ] **Step 4: 文档回写 + commit**：`docs: record phase-8 delivery and register new debts`
- [ ] **Step 5: 请求用户批准合并**：`--no-ff` 合回 `dev`、push 前再确认本地 CI 绿

---

## 执行顺序与依赖

T1→T2→(T3,T4,T5 可并行波次)→T6→T7→(T8,T9,T10)→T11→T12→T13→(T14,T15)→T16→T17→T18→T19→T20。
T3-T5 与 T8-T10 组内可并行（不同文件面）；子 agent ≤2 并发、flash 模型、每个任务独立测试+commit。
