# SLO — 公开 Beta 服务目标（Phase 8 §8.3）

> 目标值取自 phase-8 阶段文档。本页同时记录**每项目标怎么测**与当前本地可测性；
> 生产环境接入后按「测量方法」列接仪表盘与告警（Grafana provisioning 见
> `observability/grafana/`）。

## 1. 服务目标

| #   | SLO                          | 目标     | 测量方法                                                                  | 本地可测  |
| --- | ---------------------------- | -------- | ------------------------------------------------------------------------- | --------- |
| S1  | Agent API 创建 Run：P99 延迟 | < 500ms  | OTel http server span `POST /api/v1/agent/runs`（P99 聚合）               | ✅        |
| S2  | Event SSE 可用性             | 99.9%    | SSE 连接成功建立且存活率（网关侧统计/黑拨测）                             | ❌ 需生产 |
| S3  | 已接收事件持久化丢失率       | 0        | `agent_events` 落库成功数 vs SSE 已发送数对账（作业抽样）                 | ✅ 抽样   |
| S4  | 云端只读工具成功率           | >= 98%   | `agent_tool_calls_total{status="succeeded"} / agent_tool_calls_total`     | ✅        |
| S5  | 高风险工具未审批执行         | 0        | 审计 `tool.high_risk_call` 中无审批记录的条数（对账 `approval_requests`） | ✅        |
| S6  | Run 崩溃自动恢复 P95         | < 2 分钟 | `agent_recovery_total` 时间差分布（崩溃→恢复 worker 重投完成）            | ✅        |
| S7  | 数据删除任务 24h 内完成      | 99%      | `deletion_jobs` created_at→completed_at 分布                              | ✅        |

## 2. 告警（Grafana provisioning，`observability/grafana/provisioning/alerting/`）

| 告警         | 条件（5m 窗口）        | 对应 SLO | Runbook                       |
| ------------ | ---------------------- | -------- | ----------------------------- |
| Run 失败率高 | 失败率 > 20%           | S4 间接  | runbooks/alert-run-failure    |
| Run 时长劣化 | P95 > 300s             | S1 间接  | runbooks/alert-run-failure    |
| 审批滞留     | 等待 P95 > 600s        | —        | runbooks/alert-approval-stall |
| 恢复风暴     | recovery > 5 / 10m     | S6       | runbooks/alert-run-failure    |
| 预算异常拦截 | budget blocks > 10 / h | —        | runbooks/kill-switch          |

本地观测栈还 provisioning 了默认 webhook 接收器 `yuanai-local-webhook`（`host.docker.internal:19100/yuanai-alerts`）
及默认路由策略，供 `pnpm observability:probe` 验证接收器配置和本地投递；生产环境必须替换为真实告警网关，
该本地测试不证明告警规则实际触发或生产告警送达。

## 3. 诚实性声明

- S2（SSE 可用性）与 S3 的全量对账需要生产环境多实例与拨测，本地仅抽样验证机制存在；
  目标值保留，**当前无生产数据支撑达成情况**。
- 指标为进程内 Prometheus 文本格式，API 进程重启归零（counter 正常语义）；
  worker 进程指标走结构化日志，不进 Prometheus（ADR 见 spec §14 取舍）。
