# Phase 8 安全评审记录（本地验收）

> 日期：2026-12-31 · 分支：`feature/phase-8-governance`
> 结论：**本地验收范围内未发现未处理的高危问题；Phase 9 本地启动前提已满足。**
> 生产部署、Windows/macOS 签名、外部 OAuth/Provider/MCP 实测等仍按 master-plan 的
> 「本轮不做」与残余风险单独管理，不因本记录自动放行。

## 1. 评审范围

- 治理与运营：RBAC、管理员 MFA、租户隔离、哈希链审计、策略版本、预算硬限、模型/工具/节点
  kill switch、break-glass 与诊断授权、队列与 DLQ、数据导出/删除/保留。
- 用户控制中心：权限总览与撤销、用量与预算、数据权利、设备与本机清除。
- 安全工程：Threat Model、SecretStore 双密钥轮换、SSRF/URL 策略、MCP schema 变更、
  节点撤销与重放、Worker 副作用幂等、Prompt injection 边界、安全事件与审计。
- 可观测性与灾备：OTel/Langfuse、Prometheus、Grafana 仪表盘/告警/Runbook、GlitchTip、
  本地 webhook 投递、隔离 PostgreSQL PITR / Redis 丢失 / 对象版本 / 审计归档演练。

## 2. 评审方法与证据

1. 复核 [Threat Model](threat-model.md) 的信任边界、STRIDE 威胁与残余风险。
2. 复核此前独立治理复审记录的 R1–R4 问题与修复结论：
   - 临时聊天绕过模型治理；
   - 首问自动标题绕过模型治理；
   - 共享工具执行边界未校验连接授权；
   - 聊天未消费有效地区策略。
     四项均已由后续提交修复并由定向回归覆盖，当前代码无未关闭的 P0/P1。
3. 新增并运行常驻安全演练
   [test_security_drills.py](../../backend/tests/integration/test_security_drills.py)：
   - 恶意网页内容诱导外发：内容仅进入 user 上下文，外发工具必须审批，handler 未执行；
   - MCP schema 替换：服务暂停、已启用工具清空，后续调用被拒；
   - 已撤销节点重放旧 Job：旧令牌认证失败，待执行任务取消，新任务拒绝；
   - Worker 崩溃后恢复：幂等账本保证外部副作用只发生一次；
   - 管理员凭据泄漏：无 MFA 证明的管理员令牌被拒，support/operator 仅见哈希，管理员写操作进审计链；
   - Provider/模型熔断：新 Run 返回 `MODEL_CIRCUIT_OPEN` 且不产生运行记录。
4. 运行真实本地栈验证：
   - `pnpm observability:probe`：API/Worker 真实进程、隔离数据库/Redis、Langfuse trace、
     Prometheus 指标、Grafana 5 仪表盘/5 告警、GlitchTip 脱敏异常、本地 webhook 接收器测试投递。
   - Playwright/Chrome：Admin 15 页导航与 MFA 登录、kill switch 停用工具后审计页可见、
     用户权限中心暂停/恢复/撤销、用量预算保存/清空/刷新持久化。
   - 灾备演练记录见 [dr-drills.md](../dr-drills.md)；护栏测试 `pnpm test:dr` 通过。
5. 复核 SecretStore 双密钥轮换、工具授权、数据权利和恢复队列/审批的既有回归与独立复核证据。

## 3. 发现与处置

| 级别 | 发现                                                              | 状态                 |
| ---- | ----------------------------------------------------------------- | -------------------- |
| P1   | 临时聊天绕过模型禁用/熔断/地区治理                                | 已修复并回归通过     |
| P1   | 首问自动标题绕过模型治理                                          | 已修复并回归通过     |
| P1   | 共享工具执行未校验连接授权与撤销状态                              | 已修复并回归通过     |
| P1   | 持久/临时聊天忽略平台、租户、用户、助理有效策略                   | 已修复并回归通过     |
| —    | 本轮新增安全演练、管理后台 kill switch/审计 E2E、webhook 告警投递 | 通过，无新增高危问题 |

未关闭高危问题：**0**。

## 4. Phase 9 本地启动前提核对

| 前提                     | 状态 | 证据                                                                                                                   |
| ------------------------ | ---- | ---------------------------------------------------------------------------------------------------------------------- |
| 安全评审无未处理高危问题 | ✅   | 本记录；R1–R4 关闭；安全演练常驻回归                                                                                   |
| 租户隔离                 | ✅   | `test_tenant_isolation.py`、`test_identity_tenant.py`、`test_security_drills.py`、管理端跨租户回归                     |
| 预算硬限                 | ✅   | `test_budget_enforcement.py`、`test_tool_step_budget_gate.py`、`test_runtime_budget_recovery.py`、真实栈零预算等待探针 |
| break-glass              | ✅   | `test_break_glass_service.py`、`test_run_diagnostics.py`、真实 HTTP 授权/撤销/自然到期/逐次审计                        |
| kill switch              | ✅   | `test_kill_switch.py`、`test_versioned_kill_switch.py`、`test_runtime_tool_governance.py`、Admin 真实 E2E              |
| 恢复演练                 | ✅   | [dr-drills.md](../dr-drills.md)、`pnpm test:dr`、`test_agent_runtime_drills.py`                                        |

## 5. 明确边界与残余风险

- 本记录是本地验收安全评审，不是生产环境渗透测试或外部合规审计。
- 生产部署环境、生产 SLO 数据、生产告警网关、Windows/macOS 安装包签名/自动更新、
  WORM/Merkle 审计归档、PostgreSQL RLS 落地、离线依赖漏洞扫描、真实外部 OAuth/MCP/付费 Provider
  实测、Browser Worker 完整安全灰度仍按 master-plan 的「本轮不做」与 §3.1 跟踪。
- 上述边界不阻塞 Phase 9 的本地阶段启动；进入生产发布仍需独立放行。
