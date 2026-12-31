# Phase 8 治理、用户控制中心、运营后台与可观测性 — 设计

> 对应 [Phase 8 阶段文档](../../phases/phase-8-governance-admin-observability.md)全量交付，
> 顺带关闭 master-plan **S1**（agent_worker 不传 budget）、**S6**（MCP 测试/启停/删除与
> `/tool-executions/{id}`）、**S47**（默认助理下拉是装饰品），并为 **M7** 的
> `agent_estimated_cost_usd` 补上真实数据源。
>
> **日期**：2026-10-24 · **分支**：`feature/phase-8-governance` · **基线**：`dev`

---

## 1. 为什么做

Phase 1-7 交付的是「能运行的 Agent」；Phase 8 要把它升级为「用户敢授权、团队能运营、
事故可追踪」的产品。当前仓库的治理面是零散的：

| 缺口                                                            | 现状证据                                                        |
| --------------------------------------------------------------- | --------------------------------------------------------------- |
| 无角色系统，唯一管理面门禁是环境变量白名单                      | `api/v1/admin_agent.py:16` 对比 `settings.agent_admin_user_ids` |
| 无审计日志表                                                    | 全仓 `audit` 零命中（`agent_events` 只服务 SSE 重放）           |
| 预算机制存在但没接线，token/金额上限在生产路径从不生效          | `workers/agent_worker.py:99-102` 不传 `budget=`（S1）           |
| `agent_estimated_cost_usd` 恒 0，因为没人核算成本               | master-plan §2.4（M7 🟡）                                       |
| feature flag 只有静态环境变量，改一次重启一次，没有 kill switch | `settings.agent_enabled` + `services/agent/access.py`           |
| 无多租户概念，隔离全靠每条查询手写 `user_id` 过滤               | `AgentRun` 注释自称 `user_id` 是「租户边界」                    |
| 模型目录是代码静态列表，无启停/价格/熔断/灰度                   | `ai_service.py` 静态列表                                        |
| `/health` 连数据库挂了都报 ok；无 trace、无仪表盘               | `main.py:129` 只返回 `{"status":"ok"}`                          |

用户已拍板：**整阶段 8 本轮全量完成**（后续直接进 Phase 9），验收基线为
**本地真实栈全量验收**（10 条验收标准全部在本地闭环；「生产部署环境验收」仍按
master-plan §0 ⛔ 不做）。

## 2. 目标与非目标

**目标**（phase-8 §14 十条验收全部本地达成）

1. 用户能查看并撤销工具、设备、记忆和自动化权限；能一键「暂停全部 Agent」
2. 用户能设预算硬上限，超限后 Run 进 waiting，不产生额外消费
3. 运营后台 15 页能定位失败 Run、队列拥堵和成本异常
4. support/operator 默认看不到用户原始内容与 Secret
5. 高风险策略、管理员操作、break-glass 全部进哈希链审计
6. Prompt injection、SSRF、跨租户、重复副作用演练以测试形式通过
7. OTel trace 串联 Run、模型、工具、审批和 Worker
8. kill switch 能即时停止新高风险执行
9. 数据导出/删除与本地节点清除流程可验证
10. Grafana 仪表盘、告警规则与 Runbook 就绪（本地栈）

**非目标**

- 不做生产环境部署与放行（⛔ 沿用 master-plan）
- 不做 Windows/macOS 安装包签名与桌面自动更新签名（桌面端本轮不动，登记为债）
- 不做离线依赖漏洞扫描（需 CVE 库或 OSV 网络，与「不外发」约束冲突；SBOM 落地，扫描登记为债）
- 不做 WORM 对象存储归档与 Merkle root 批次（审计哈希链已拍板为深度上限）
- 不动 `apps/mobile` / `apps/desktop` 功能代码（phase-8 执行范围原文排除）

## 3. 本轮决策记录

用户 2026-10-24 逐项拍定：

| #   | 决策           | 选择                                                                                               |
| --- | -------------- | -------------------------------------------------------------------------------------------------- |
| D1  | 范围           | **整阶段 8 全量**，波次推进，本地全量验收                                                          |
| D2  | 多租户         | **本轮做**：tenant_id 全表 + TenantContext + 应用层隔离测试                                        |
| D3  | RLS            | **只评估不落地**，评估结论写 ADR；应用层隔离测试不可省略                                           |
| D4  | 可观测组件     | **全家桶自托管**：OTel Collector + Langfuse v3 + Prometheus + Grafana + GlitchTip（Sentry 兼容）   |
| D5  | 审计不可变性   | **哈希链**（前条哈希 + DB 触发器禁改删），不做 Merkle/WORM                                         |
| D6  | 角色集         | **7 角色全建**，`workspace_*` 两个为占位（Phase 9 启用）                                           |
| D7  | 单价与成本口径 | **CNY/Mtok 落库**（版本化价格表）+ 可配汇率（默认 7.2）折算 USD 指标；界面展示 CNY                 |
| D8  | MFA            | **TOTP 本轮做**：管理员角色登录强制、普通用户可选、break-glass 复用                                |
| D9  | 模型控制面     | **半迁移覆盖层**：代码 adapter 仍是能力真源，DB 配置叠加启停/价格/限额/灰度/熔断                   |
| D10 | 验收基线       | 本地全量验收，生产放行 ⛔                                                                          |
| D11 | 移动/桌面端    | 不动，只做回归冒烟                                                                                 |
| D12 | 后台应用边界   | 2026-11-05 用户确认：新建 **`apps/admin` 独立 Next.js 应用**，单独启动/构建/访问，复用共享包和后端 |

2026-11-05 补充：D11 仅获准桌面扫码 MFA 失败状态、转 Web 提示与必要测试的最小修复；
其余移动/桌面功能范围保持原决策。D12 替代原先把后台放在用户 Web `(admin)` 路由组的安排。

**实现者裁定**（spec 层面定死，不算用户决策）：

| 裁定                                                                                                      | 依据                                                                                  |
| --------------------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------- |
| break-glass 采用 **security_admin 单人批准**                                                              | phase-8 §2.3 原文「两人审批**或**安全管理员批准」，后者满足                           |
| 可观测容器放独立 `docker-compose.observability.yml`，`pnpm dev:observability` 启动，`dev:real` 默认不拉起 | ClickHouse 启动重，拖慢日常开发；OTel SDK 无 Collector 时自动 no-op，不存在静默缺功能 |
| Prometheus 只 scrape API 进程 `/metrics`；worker 指标维持结构化日志                                       | worker 是无 HTTP 端口的独立进程，为指标开端口得不偿失                                 |
| 数据删除 job 用 API 进程内 asyncio 任务（同 media worker 模式）                                           | 避免再添常驻 worker 重蹈 `memory:worker` 静默缺功能覆辙                               |
| `estimated_cost_cny` 新列是成本唯一真源，旧 `estimated_cost_usd` 列保留但不再累加                         | CNY 落库是 D7；指标在暴露时按汇率折算                                                 |
| 审计哈希链串行化用 `SELECT ... FOR UPDATE` 锁末条                                                         | 本地量级足够；真正高吞吐时再换批量链                                                  |

## 4. 数据模型

一个 Alembic 迁移链（按波次拆 3-4 个迁移文件，`down_revision` 依次接 `y0d1e2f3a4b5`）。

### 4.1 新表

| 表                     | 关键列                                                                                                                                                                                                                                                                                                                                                                      |
| ---------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| `tenants`              | `id` UUID PK、`name`、`namespace` **unique 不可猜测**（`secrets.token_hex(16)`）、`kind`（首版只有 `personal`）、`created_at`                                                                                                                                                                                                                                               |
| `audit_events`         | `id` BigInteger 自增 PK、`occurred_at`、`actor_user_id` nullable、`actor_role` String(32)、`tenant_id` nullable、`action` String(64)（如 `auth.login`）、`resource_type` String(32)、`resource_id` String(64)、`outcome` Enum `success/failure/denied`、`detail` JSON（最小化）、`prev_hash` String(64)、`hash` String(64)。**DB 触发器拒绝 UPDATE/DELETE**                 |
| `feature_flags`        | `key` String(64) PK（约定命名空间：`tool.<name>.disabled` / `model.<key>.disabled` / `node.<id>.disabled` / `agent.paused` 等）、`description`、`enabled` Boolean、`rollout_percent` Integer nullable、`tenant_ids` JSON nullable（allowlist）、`user_ids` JSON nullable（allowlist）、`client_versions` JSON nullable（semver 区间，如 `">=1.2.0"`）、`updated_by`、时间戳 |
| `model_configs`        | `model_key` String(64) PK（对应代码目录的模型标识）、`display_name`、`enabled` Boolean、`daily_token_limit` nullable、`gray_tenant_ids`/`gray_user_ids` JSON nullable、`fallback_model_key` nullable、`circuit_state` Enum `closed/open`、`circuit_reason` nullable、`circuit_opened_at` nullable、时间戳                                                                   |
| `model_prices`         | `id`、`model_key` FK 逻辑关联、`prices` JSON（键固定：`input/output/cached_input/reasoning/embedding/image/audio`，值为 CNY 单价，文本类 per-Mtok、图像音频 per-千次，无价键留 null）、`effective_from` timestamptz、`created_by`、`created_at`。**版本化**：查价取 `effective_from <= now` 最新一条；coordinator 现只累加 `input/output`，其余键在 provider 回报后接入     |
| `user_budgets`         | `user_id` UUID PK FK、`monthly_token_limit` nullable、`monthly_cost_cny_limit` nullable、`daily_cost_cny_limit` nullable、`soft_warn_percent` Integer default 80、时间戳                                                                                                                                                                                                    |
| `policy_versions`      | `id`、`scope` Enum `platform/tenant/user/assistant`、`tenant_id`/`user_id`/`assistant_id` nullable（按 scope 恰一非空，platform 全空）、`version` Integer、`rules` JSON、`created_by`、`created_at`。`UNIQUE(scope, tenant_id, user_id, assistant_id, version)` — 用 nullable 唯一索引技巧或部分索引                                                                        |
| `safety_events`        | `id` BigInteger 自增、`tenant_id`/`user_id` nullable、`kind` String（`injection_suspected`/`policy_denied`/`rate_limited`/`break_glass`/`kill_switch`/`dlq`/`budget_exceeded`…）、`severity` Enum `info/warning/critical`、`subject_type`/`subject_id`、`detail` JSON 最小化、`created_at`                                                                                  |
| `break_glass_requests` | `id`、`target_user_id`、`requested_by`、`ticket` String(64)、`reason` Text、`fields` JSON（限定可见字段清单）、`expires_at`、`status` Enum `pending/approved/denied/expired/revoked`、`approved_by` nullable、`decided_at` nullable、时间戳                                                                                                                                 |
| `deletion_jobs`        | `id`、`user_id`、`scope` Enum `memories/conversations/knowledge/skills/automations/all_account`、`status` Enum `pending/running/completed/failed`、`progress` Integer default 0、`error` nullable、时间戳                                                                                                                                                                   |
| `data_retentions`      | `user_id` UUID PK FK、`conversations_days` nullable、`tool_log_days` nullable、`artifact_days` nullable、时间戳（artifact 默认沿用现有 TTL 配置）                                                                                                                                                                                                                           |

### 4.2 列变更

| 变更                                                                                                                | 说明                                                                                           |
| ------------------------------------------------------------------------------------------------------------------- | ---------------------------------------------------------------------------------------------- |
| `users.role` String(32) default `user`（7 枚举值白名单校验在应用层）                                                | 7 角色：`user/support/operator/security_admin/platform_admin/workspace_member/workspace_admin` |
| `users.tenant_id` FK → tenants                                                                                      | 每用户一个 personal tenant                                                                     |
| `users.is_active` Boolean default True                                                                              | 运营可停用；`get_current_user` 拒绝 inactive                                                   |
| `users.mfa_enabled` Boolean default False；MFA 密文存 `TenantSecretStore`，库里只有引用列 `mfa_secret_ref`          | 不新增加密实现                                                                                 |
| `users.agent_paused` Boolean default False                                                                          | 「暂停全部 Agent 执行」的落点，改动走审计                                                      |
| `agent_runs.tenant_id`、`requested_model`、`estimated_cost_cny`、`policy_version_ids` JSON、状态加 `waiting_budget` | `waiting_budget` 由恢复逻辑在预算窗口重置后自动转回                                            |
| `automations.budget_per_run_cny` / `budget_daily_cny` / `budget_monthly_cny` nullable                               | 每自动化独立预算                                                                               |
| `tool_executions.policy_version_id` nullable                                                                        | §6.2「每次 ToolExecution 保存生效策略版本」                                                    |
| `knowledge_sources.max_data_classification` String(16) default `sensitive`                                          | §10 数据分级声明                                                                               |
| `mcp_servers.max_data_classification` String(16) default `personal`                                                 | §10 Connector 分级声明（外部 MCP 保守取 personal）                                             |

### 4.3 多租户改造（D2）

- 建表回填迁移：为每个存量用户建 personal tenant（复用懒建思路，一次性 SQL 回填），
  再给下列表加 `tenant_id` 并回填：`conversations`、`files`、`agent_runs`、
  `tool_executions`、`artifacts`、`approval_requests`、`memories`、
  `knowledge_bases`、`knowledge_sources`、`skills`、`automations`、`automation_runs`、
  `webhook_endpoints`、`assistants`、`assistant_personas`、`persona_candidates`、
  `media_generation_tasks`、`execution_nodes`。
  子表（`messages`、`agent_steps`、`knowledge_documents`、`knowledge_chunks`、
  `automation_triggers` 等）经父表外键派生租户边界，不加冗余列——隔离测试两条路都要覆盖
- 新写入路径统一从 `TenantContext` 取 `tenant_id`；`TenantContext` 是 FastAPI 依赖
  （由 `get_current_user` 派生：`(tenant_id, user_id, role)`），service 层签名显式收它
- 对象存储新上传 key 前缀 `tenant/{namespace}/…`（存量 key 不迁移，读取路径兼容两种前缀）
- Redis 治理键统一 `gov:{namespace}:…` 前缀；既有队列键已按 user 命名空间，不改
- trace attribute 带 `tenant.namespace`（不带 user_id 原文，与现指标口径一致）
- **RLS 只评估**：结论写入 `docs/adr/0001-tenant-isolation-app-layer.md`
  （为什么应用层隔离 + 触发器式守护而不是 RLS：asyncpg 连接池下每事务 `SET LOCAL`
  的改造成本与现有 `get_db` 事务边界冲突，且应用层测试已全覆盖）

### 4.4 测试库清理

`_TRUNCATE_SQL` 同步补齐全部新表（沿用 §2.14 修 S27 的教训）。

## 5. RBAC 与认证

### 5.1 权限模型（resource + action，不散落 is_admin）

`services/governance/rbac_service.py` 定义权限点常量与 `ROLE_PERMISSIONS` 矩阵：

- 权限点形如 `admin.users:read` / `admin.users:write` / `admin.runs:read` /
  `admin.audit:read` / `admin.models:write` / `admin.flags:write` /
  `admin.policies:write` / `admin.break_glass:request` / `admin.break_glass:approve` /
  `admin.dlq:operate` / `diag.run:read`（support 也有，但内容脱敏）
- 角色权限：`platform_admin` 全量；`security_admin` 审计/策略/break-glass/安全事件；
  `operator` 模型/开关/队列/用量/用户只读；`support` 仅脱敏诊断；
  `workspace_*` 本轮**无任何权限点**（占位）；`user` 无 admin 权限点
- FastAPI 依赖工厂 `require_permission(perm)`；`get_current_user` 同时校验 `is_active`
- **引导**：`PLATFORM_ADMIN_USER_IDS` 环境变量（取代 `AGENT_ADMIN_USER_IDS`，登录时
  ensure 角色）；存量 `admin_agent.py` 的白名单门禁改为 `require_permission('admin.runs:read')`

### 5.2 TOTP MFA（D8）

- 依赖 `pyotp`；`POST /auth/mfa/setup`（返回 otpauth URI，密文入 SecretStore）、
  `POST /auth/mfa/verify`（启用 + 发放哈希过的恢复码）、`DELETE /auth/mfa`（关闭）
- 登录两步：管理员角色（operator/security_admin/platform_admin）密码通过后返回
  `mfa_required` + 短时 `mfa_token`，`POST /auth/mfa/challenge` 验 TOTP 码才发 JWT
- 防重放：记录上次接受的时间片，拒绝同片复用；恢复码一次性
- break-glass 批准请求体必须带有效 TOTP 码（§2.3「二次认证」）

### 5.3 break-glass

`POST /admin/break-glass`（operator/platform_admin 发起：目标用户、工单号、原因、
限定字段、时限）→ `pending`；security_admin 带 TOTP 批准 → 生效窗口。
Run 诊断端点（`GET /admin/agent-runs/{id}/diagnostic`）在窗口内且字段在 `fields`
清单内才返回对应内容字段，其余恒为哈希。开始/结束/字段/导出全部进审计并通知目标用户
（复用现有 notification_service）。

**默认路径是用户主动授权，不是 break-glass**（phase-8 §2.3「默认只允许用户主动提交的
诊断包」）：用户侧提供 `POST /me/diagnostics/grant`（限定字段 + 时限，一次一 Run），
诊断端点同等消费；break-glass 是该路径不可用时（用户失联）的例外通道，两者都写审计。

## 6. Policy、预算与模型控制面

### 6.1 Policy 层级与合并

`services/governance/policy_service.py`：

```
resolve(tenant_id, user_id, assistant_id) -> EffectivePolicy(rules, source_version_ids)
```

- 合并顺序 platform → tenant → user → assistant；数值取 min、允许列表取交集、
  拒绝列表取并集（**下层只能收紧**）；Run 级临时授权由既有审批流表达，不进层级表
- rules JSON 键：`allowed_tools`/`denied_tools`、`max_risk_without_approval`、
  `data_classification_ceiling`、`allowed_data_regions`（默认 `["local"]` 单区域；
  fallback 涉及数据区域变化时必须用户策略允许，phase-8 §5.1）、`allowed_domains`、
  `budgets{max_tokens_per_run,max_cost_cny_per_run}`、
  `limits{max_steps,max_duration_seconds,max_concurrency}`、
  `retention`、`trace_content_level`
- 写入即新版本（不可变）；`agent_runs.policy_version_ids` 在 Run 启动时钉住，
  运行中 Step 不受版本切换影响（§13.2 一致性）
- 执行点：扩展既有 `services/agent/policy.py`（Phase 5 的策略评估唯一出口），
  把 governance rules 并入工具风险/数据分级/域名校验

### 6.2 预算与成本（S1 + M7 关闭）

- `budget_service`：`effective_budgets(user, automation)` = policy ∩ user_budgets ∩
  automation budgets ∩ config 默认（新增 `AGENT_DEFAULT_MAX_TOKENS`/
  `AGENT_DEFAULT_MAX_COST_CNY`/`AGENT_DEFAULT_MAX_DURATION_SECONDS`）
- **S1 接线**：`agent_worker` 构造 Coordinator 时传
  `budget=CoordinatorBudget(max_tokens, max_cost_usd=cny/fx, max_duration_seconds)`
- 硬上限：Coordinator 每 Step 前查当期累计（并发 Run 用 `SELECT ... FOR UPDATE`
  行锁预算行原子判定）；超限 → Run 进 `waiting_budget`，预算窗口重置后由恢复逻辑转回
  queued。软提醒达阈值发通知。**绝不静默换便宜模型**
- 成本核算：`model_prices` 当前价 × `agent_runs` token 数 → `estimated_cost_cny`
  随片段增量累加（coordinator 内）；`agent_estimated_cost_usd` 指标改为
  `cny增量 / settings.FX_CNY_PER_USD`（默认 7.2）上报 — M7 的恒 0 序列从此有数据源
- 工具/沙箱成本本轮只按**调用次数**归集（无第三方单价表，登记为债）

### 6.3 模型控制面（D9 半迁移）

- `model_registry_service.effective_catalog()` = 代码目录（能力/adapter 真源）⨝
  `model_configs`（启停/展示名/限额/灰度）⨝ `model_prices`（当前价）
- `GET /models` 与 chat/run 的模型解析全部走 effective catalog：disabled 或
  circuit open → 409 `MODEL_DISABLED` / `MODEL_CIRCUIT_OPEN`（SSE 走 error 事件）；
  fallback 模型记录 `agent_runs.requested_model` ≠ `model` 与原因
- 熔断：管理员 `POST /admin/models/{key}/circuit`（open/closed + 原因）→ 新 Run 停用，
  运行中请求按既有策略收尾；fallback 只在同能力模型间选（能力约束优先于价格）
- 价格管理：`POST /admin/models/{key}/prices`（新版本即插即生效）；
  历史 Run 复盘用**当时**价格（`effective_from` 版本化保证）

## 7. 审计、安全事件与 Feature Flags

### 7.1 audit_service（D5 哈希链）

- `record(action, actor, resource, outcome, detail)`：同一事务内
  `SELECT hash FROM audit_events ORDER BY id DESC LIMIT 1 FOR UPDATE` 取 `prev_hash`，
  `hash = sha256(prev_hash + 规范化行字段)`；append-only，无任何 UPDATE/DELETE 代码路径
- 迁移里建触发器 `audit_events_immutable`：`BEFORE UPDATE OR DELETE` 抛异常
- `verify_chain(limit)` 供演练与测试调用（重算整链比对）
- 埋点清单（§7.1 全量）：登录/注册/刷新/登出/MFA 绑定与校验失败、设备配对与撤销、
  Secret/Webhook 创建轮换删除、审批创建与决定、高风险（≥high）工具调用（参数摘要哈希，
  复用 `tool_executions.arguments_hash`）、管理员全部写操作、策略/模型/开关变更、
  数据导出与删除、break-glass 全生命周期。**detail 最小化，不复制正文**

### 7.2 safety_events

策略拒绝、限流触发、注入疑似（复用 Phase 6 围栏检测）、kill switch 动作、DLQ 入队、
预算超限统一落表；admin 页按 kind/severity 过滤。

### 7.3 feature_flags 与 kill switch（§11）

- `flag_service.enabled(key, user, client_version)`：全局 → tenant allowlist →
  user allowlist → 客户端版本区间（`client_versions` semver 匹配）→
  百分比（user_id 稳定哈希分桶）；进程内 30s 缓存 + Redis 版本键失效
- kill switch 语义：`tool.<name>.disabled` / `model.<key>.disabled` /
  `node.<id>.disabled` / `agent.paused`（全局）/ `users.<id>.agent_paused`（个人）
- **Coordinator 每个 Step 前检查**（与策略版本同点）：工具被熔断 → Step 失败
  `TOOL_KILLED`；agent 全局/个人暂停 → Run 进 waiting。变更写审计
- 既有 `agent_enabled` 环境变量保留为**引导开关**（env && DB 双闸）
- 客户端未知 flag/事件向后兼容（前端只在明确开启时渲染新入口）

## 8. 用户控制中心（Web）

挂在既有 `(main)/agent/*` 中心体系，`agentCenters.ts` 新增四个中心（路由↔清单
双向测试自动覆盖）：

| 中心           | 内容                                                                                                                                                                                                                                       |
| -------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| 权限总览       | 聚合视图：工具授权（复用 ToolControlCenter 数据）、连接（Webhook/OAuth）、设备（执行节点：在线状态/版本/最近使用）、记忆与自动化状态、每项**最近使用时间与对应 Run**；按钮：暂停全部 Agent、撤销全部连接、撤销全部设备（各带确认，走审计） |
| 用量与预算     | 今日/本月 token、工具调用次数、存储占用、成本（CNY）；按助理/自动化/模型拆分；用户级软提醒与硬上限设置表单；每个自动化的单次/日/月预算编辑（S47 的保存落地在同一页修复）                                                                   |
| 数据导出与删除 | 导出包（会话/Run 元数据/记忆/知识元数据/Skills/自动化/审计摘要，异步生成后下载 JSON）；按类型或全部删除（`deletion_jobs` 进度条）；保留策略（会话/工具日志/Artifact 天数）；本地数据：列出节点 + 远程清除（等待节点确认）                  |
| 设备与本机执行 | 执行节点列表、配对状态、协议版本、撤销/重连；本地记忆占用与清除入口（与数据权利页共用 API）                                                                                                                                                |

通知中心不新建：现有 SettingsModal 通知分区 + notifications API 已覆盖偏好，
权限总览页给一个跳转。

API 前缀：`GET /me/permissions`、`POST /me/agent-pause`、`POST /me/revoke-all/{connections|devices}`、
`GET /me/usage?group_by=…`、`GET/PUT /me/budgets`、`POST /me/data/export`、
`GET /me/data/export/{job}`、`POST /me/data/delete`、`GET /me/data/jobs/{id}`、
`PUT /me/retention`、`GET /me/nodes`、`POST /me/nodes/{id}/purge-local`。

## 9. 运营管理后台（独立 `apps/admin` 应用）

新建 `apps/admin`，复用当前 Next.js 技术栈，拥有独立 package、路由、布局、侧栏、登录/MFA
入口和构建产物；通过 `@yuanai/types`、`@yuanai/core`、`@yuanai/ui` 复用共享能力，
不直接依赖 `apps/web` 的内部源码。开发入口为 `pnpm dev:admin`（默认端口 3004），
根路径进入 `/overview`，15 个管理页面位于该应用自己的根路由下。

角色与权限点来自现有后端认证服务，非授权角色显示 403；API 的 `require_permission`
仍是真门禁。后台登录也消费同一 MFA 合同，独立浏览器源不通过 URL 传 token。已有用户 Web
中的管理页面迁出，旧地址如保留跳转，仅跳至配置好的后台地址。用户中心仍位于 `apps/web`。
后台自有双语资源、主题和组件测试，独立应用需纳入工作区类型/lint/单测/构建及真实 E2E。
后台 API 前缀保持 `/api/v1/admin`，15 页对应下表中的 API。

路由文件按 phase-8 §12 命名：`api/v1/admin/{users,runs,models,costs,policies,audit,
system}.py` + 追加 `{tenants,tools,queues,flags,safety,break_glass}.py`；
服务层 `services/governance/{rbac,policy,audit,budget,retention,break_glass,
flag,model_registry,cost,tenant,safety}_service.py`；
可观测模块 `observability/{tracing,redaction}.py`（`core/metrics.py` 原地保留，
已有测试与暴露路径不动，新增治理指标仍注册在那里——单一注册处）。

| 页面                  | 后端（`api/v1/admin/`）                                                                                                                                                                                                                    |
| --------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| overview              | `GET /admin/overview`：Run 成功率、P50/P95 时长（直方图分桶估算）、排队时长、活跃用户、工具成功率、审批等待、节点在线率、成本汇总 — 全聚合值，无 prompt 正文                                                                               |
| users / tenants       | `GET /admin/users`（搜索/分页）、`PATCH /admin/users/{id}`（角色/停用，审计）；`GET /admin/tenants`（用量/成员数聚合）                                                                                                                     |
| agent-runs + Run 诊断 | 既有列表迁 RBAC；`GET /admin/agent-runs/{id}/diagnostic`（状态机时间线/Step/重试/错误码；参数默认字段结构+哈希，break-glass 窗口内按字段放开）；`POST …/retry`（仅幂等条件 Step）                                                          |
| approvals             | `GET /admin/approvals`（跨用户视角，脱敏）                                                                                                                                                                                                 |
| tools-and-connectors  | `GET/PATCH /admin/tools`（平台工具启停=kill switch）、MCP：`POST /admin/mcp-servers/{id}/test                                                                                                                                              | enable | disable`、`DELETE`（关 S6）；`GET /admin/tool-executions/{id}` 快照（关 S6） |
| execution-nodes       | `GET /admin/nodes`（在线/协议版本/当前作业）、`POST /admin/nodes/{id}/revoke`                                                                                                                                                              |
| models-and-providers  | `GET/PUT /admin/models`（model_configs）、`POST /admin/models/{key}/prices`、`POST …/circuit`                                                                                                                                              |
| usage-and-cost        | `GET /admin/usage/cost?group_by=model                                                                                                                                                                                                      | user   | assistant                                                                    | automation&from&to` |
| automations           | `GET /admin/automations`（成功率/最近触发/预算消耗）                                                                                                                                                                                       |
| queues-and-dlq        | `GET /admin/queues`（深度/最老任务/消费速率/**Worker 心跳**：各 worker 周期写 `worker:heartbeat:{name}` Redis 键）、`GET /admin/dlq`、`POST /admin/dlq/{id}/retry`（仅无副作用错误码白名单）、`POST /admin/dlq/{id}/manual-reconciliation` |
| safety-events         | `GET /admin/safety-events`                                                                                                                                                                                                                 |
| audit-log             | `GET /admin/audit-log`（过滤 actor/action/时间窗）                                                                                                                                                                                         |
| feature-flags         | `GET/PUT /admin/feature-flags`（变更审计）                                                                                                                                                                                                 |
| system-health         | `GET /admin/system-health`（DB/Redis/队列/worker 心跳/磁盘）                                                                                                                                                                               |

DLQ 实现：`recovery_worker` 对同一 Run 重投超过 `AGENT_MAX_REENQUEUE`（新配置，默认 3）
后置 `failed` + 推 `agent:dlq` Redis 列表 + safety_event；副作用未知的失败标
`manual_reconciliation`（agent_runs 加列 `dlq_note`），禁止自动重放。
「强制标记成功」无任何端点（§4.3 红线）。

## 10. 可观测性（D4 全家桶）

### 10.1 组成

| 组件              | 形态                                                                                                            |
| ----------------- | --------------------------------------------------------------------------------------------------------------- |
| OTel SDK（后端）  | `opentelemetry-sdk` + fastapi/sqlalchemy/redis/httpx instrumentation；**无 Collector 时自动 no-op**（env 开关） |
| OTel Collector    | 容器；OTLP 接收 → traces 转 Langfuse OTLP、自身指标给 Prometheus scrape                                         |
| Langfuse v3       | `langfuse-web` + `langfuse-worker` + `clickhouse`（复用现有 postgres/redis/minio）；绑定 127.0.0.1:3001         |
| Prometheus        | 容器；scrape API `/metrics` + collector；保留现有 8 个 Agent 指标，新增治理指标（见 10.3）                      |
| PG/Redis exporter | `postgres-exporter` + `redis-exporter` 容器（钉版），基础设施健康进 Grafana（phase-8 §8.1 明列）                |
| Grafana           | 容器；**provisioned** datasource + 仪表盘 + 告警规则（JSON 进仓，`observability/grafana/`）                     |
| GlitchTip         | 容器（Sentry 协议兼容）；后端 `sentry-sdk` 与 Web `@sentry/nextjs` 走 DSN env，**未配置即 no-op**               |

全部容器进 `docker-compose.observability.yml`，**tag + sha256 digest 双钉**；
`pnpm dev:observability` 启停。`dev:real` 不拉起（启动重量），OTel/Sentry SDK
的 no-op 语义保证主链路零影响 — 这一点写进 dev-guide 的「能力依赖」表。

### 10.2 Trace 结构与脱敏（§8.2）

Span 树按阶段文档字面：`agent.run` → `context.build` / `model.call` / `policy.evaluate` /
`approval.wait` / `tool.execute`（子 `sandbox.start`、`artifact.store`）/ `memory.extract`。
Worker 跨进程：`QueueItem` 带 `trace_context`（W3C traceparent），worker 侧续链，
Run/Step/审批 ID 全程贯通 — 满足验收 7。
attribute 白名单：`run_id/step_id/tenant.namespace/model/tool/status/error_code/时长`；
**禁止** token/Authorization/正文/健康财务数据（`observability/redaction.py`
集中过滤，违规键直接丢弃并计数）。

### 10.3 新增指标

`gov_audit_events_total{action,outcome}`、`gov_policy_denies_total{rule}`、
`gov_budget_blocks_total{scope}`、`gov_kill_switch_actions_total{target}`、
`gov_rate_limited_total{surface}`、`http_server_*`（OTel FastAPI instrumentation）。
`/health` 增强：`{status, components: {db, redis}}`，失败组件如实标出（测试断言）。

### 10.4 SLO、告警与 Runbook

`docs/slo.md` 固化 §8.3 七项目标与测量方法（本地仪表盘可测的：API 延迟、Run 成功率/
时长、工具成功率、审批等待、恢复时长；SSE 可用性与事件丢失率登记为需生产环境的项）。
Grafana 告警规则覆盖：Run 失败率、P95 时长、审批等待、恢复次数、预算拦截数。
Runbook：`docs/runbooks/`（告警 → 诊断路径 → 处置动作，指回 admin 页面）。

## 11. 安全工程（§9）

- **Threat model**：`docs/security/threat-model.md`，按 §9.1 清单逐威胁建模
  （STRIDE），每项标注现有缓解与残余风险；不存真实密钥/基础设施细节
- **SBOM**：`scripts/generate-sbom.mjs` 离线解析 `pnpm-lock.yaml` + `uv.lock` 生成
  CycloneDX JSON（`pnpm sbom:generate`）；漏洞扫描登记为债（需 CVE 数据源）
- **SecretStore key rotation**：`scripts/rotate-secret-key.mjs`（配后端管理命令）用
  新主密钥重加密全部密文（读旧写新，双密钥过渡窗口），轮换动作进审计；
  envelope 加密结构沿用既有 `TenantSecretStore`，不新造加密实现
- **限流分流**：把 WebhookGuard 的分钟桶抽成 `services/rate_limit.py` 共用工具，
  应用到：chat stream 发送、agent run 创建、SSE 连接、admin 写接口；触发进
  `gov_rate_limited_total` + safety_event（§9.2 四面限流中的 API/SSE/Webhook 三面；
  WSS 网关沿用节点协议既有约束）
- **kill switch**：§7.3 已覆盖工具/模型/节点/全局
- 桌面签名/最低协议版本：桌面端不动 → 登记（与 M8 同簇）
- §9.3 内容安全：策略层独立于模型（policy_service 拒绝路径 + 工具执行前二次检查
  目标/参数/数据流向），不依赖模型自觉

## 12. 测试与演练（§13 全量本地化）

| 类别            | 覆盖                                                                                                                                                                                                                                            |
| --------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| 权限矩阵        | 参数化集成测试：每个 admin 端点 × 7 角色 → 期望 200/403；support/operator 断言拿不到正文与 Secret                                                                                                                                               |
| 租户隔离        | 跨租户访问（normal + admin 路径）403/404；存储 key 前缀；Redis 键命名空间；trace attribute 不含 user_id 原文                                                                                                                                    |
| 审计            | 哈希链重算校验；触发器拒改删；埋点动作齐全性（每类事件至少一例）；detail 不含正文                                                                                                                                                               |
| 预算与成本      | 并发 Run 原子判定；软提醒阈值；硬上限 → waiting → 窗口重置恢复；自动化独立预算；价格版本化取当时价；USD 指标 = CNY/汇率                                                                                                                         |
| 模型路由        | disabled/circuit open 拒新 Run；fallback 能力约束与原因记录；灰度 allowlist                                                                                                                                                                     |
| 策略            | 层级合并只紧不松；版本钉住（运行中 Step 不受切换影响）；ToolExecution 记版本                                                                                                                                                                    |
| MFA/break-glass | 管理员无 MFA 登不进；同时间片重放拒绝；break-glass 过期/撤销/无 TOTP 批准拒绝/通知落库                                                                                                                                                          |
| 安全演练        | 恶意网页诱导发信（策略拒绝外发未审批）；MCP schema 替换（工具契约校验拒绝）；已撤销节点密钥重放 Job（拒）；Worker 重复执行副作用（幂等既有用例复跑）；管理员账户泄漏最小影响（矩阵+MFA+审计链）；Provider 熔断演练（kill switch 后新 Run 阻断） |
| 灾备演练        | PITR（compose postgres 开 WAL 归档，脚本做 base backup + 时间点恢复 + 审计行校验）；Redis 全丢后从 DB 恢复 Run（既有恢复路径脚本化复跑）；MinIO 对象版本恢复（开桶版本化 + 恢复上一版演练）；审计链 verify；RPO/RTO 结果记 `docs/dr-drills.md`  |
| 前端            | 新中心与 admin 页组件测试（MSW 打 HTTP 边界）；i18n 双语键；admin 守卫 403 屏                                                                                                                                                                   |
| E2E/真机        | 独立 Admin Web（playwright）：管理员登录（MFA）→ overview → kill switch 一个工具 → 审计可见；用户 Web：设预算上限 → 超限 Run waiting → 权限总览撤销设备。桌面/Android 只做回归冒烟                                                              |

## 13. 顺带小任务

| ID  | 做什么                                                                                 |
| --- | -------------------------------------------------------------------------------------- |
| S1  | `agent_worker` 传 `budget=` + config 键（本 spec §6.2）                                |
| S6  | `GET /tool-executions/{id}` 快照 + MCP 测试/启停/删除（§9 admin tools 页）             |
| S47 | 用量与预算页的助理/自动化设置走真实 `updateAssistant`/`updateAutomation`，不做装饰下拉 |
| M7  | `agent_estimated_cost_usd` 接真实数据源（§6.2），§2.4 的 🟡 关闭                       |

## 14. 已知取舍（将登记进 master-plan）

| 取舍                                                      | 升级路径                                   |
| --------------------------------------------------------- | ------------------------------------------ |
| 审计哈希链单行锁串行写                                    | 高吞吐时改批量链/分区链                    |
| 工具与沙箱成本只按次数归集，无第三方单价表                | 补 per-tool 计价表                         |
| RLS 不落地（ADR 记录评估）                                | 公开 Beta 前按 ADR 结论再评估              |
| worker 指标不进 Prometheus（维持结构化日志）              | 需要 PushGateway 或 worker HTTP 端口时再上 |
| 依赖漏洞扫描不落地（离线约束），SBOM 已生成               | CI 接 CVE 数据源                           |
| 桌面签名/最低安全协议版本/自动更新不动（与 M8 同簇）      | 桌面端专项                                 |
| SSE 可用性与事件丢失率 SLO 无法本地测量，文档标注         | 生产环境接入后补                           |
| 存量对象存储 key 不迁移到 tenant 前缀（读取兼容两种前缀） | 惰性迁移                                   |
| `workspace_*` 角色占位无权限点                            | Phase 9 空间落地时启用                     |
| 移动/桌面端无新治理入口（紧急暂停等）                     | 下轮补（并入 S14 簇）                      |
