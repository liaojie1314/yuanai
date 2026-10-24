# Runbook — Run 失败率高 / 时长劣化 / 恢复风暴

**触发**：`Run 失败率 > 20%（5m）`、`Run P95 时长 > 300s`、`agent_recovery_total > 5/10m`

## 诊断路径

1. 运营后台 **overview**（`/admin/overview`）：看失败率按 `model`/`status` 的分布、
   恢复次数、排队时长
2. **agent-runs** 页按 `status=failed` 过滤，挑最近失败样本进 **Run 诊断**
   （`/admin/agent-runs/{id}/diagnostic`）：错误码分布（`MODEL_FAILED`？
   `AGENT_STEP_LIMIT_EXCEEDED`？`BUDGET_*`？）、时间线卡在哪一步
3. **queues-and-dlq**：队列深度、最老任务年龄、worker 心跳是否停跳
4. Prometheus/Grafana「Agent 运行概览」对照历史基线

## 处置动作

| 现象                          | 动作                                                                                        |
| ----------------------------- | ------------------------------------------------------------------------------------------- |
| 单一模型 `MODEL_FAILED` 集中  | models-and-providers 页 **熔断该模型**（填原因），确认 fallback 生效与新 Run 改道           |
| Provider 超时/配额            | 同上熔断 + 检查 `docs/ai-providers.md` 该 Provider 配额页                                   |
| 队列积压、worker 心跳停       | 重启对应 worker（root package.json scripts：`agent:worker`/`agent:recovery-worker`）        |
| 恢复风暴（同一 Run 反复重投） | queues-and-dlq 看重投次数；超过上限会入 DLQ，按 `dlq_note` 判断是否 `manual_reconciliation` |
| 全局性异常（疑似坏版本）      | feature-flags 页把可疑新能力关掉（kill switch），再按 git 回溯                              |

**禁止**：把失败 Run 手工标成功（无此端点，属红线）；静默换便宜模型绕过预算。

## 升级

- 涉及数据丢失嫌疑 → security_admin 介入（safety-events 页 + 审计链复核）
- 需要查看用户内容定位问题 → break-glass 流程（工单号 + security_admin + TOTP），见 `break-glass` Runbook
