# Runbook — 审批滞留（alert-approval-stall）

**触发**：`agent_approval_wait_seconds P95 > 600s`

## 诊断路径

1. 运营后台 **approvals** 页：pending 分布（按工具/风险等级/用户脱敏）
2. 抽样 pending 请求看 `expires_at`（是否即将过期自动失效）与创建时间
3. 确认推送链路：notification（Web Push/邮件）近 10 分钟有无失败（safety-events +
   GlitchTip 异常）

## 处置动作

| 现象             | 动作                                                                |
| ---------------- | ------------------------------------------------------------------- |
| 推送通道故障     | 修 notification 依赖（SMTP/VAPID），用户仍可在 approvals 页手动处理 |
| 批量过期即将发生 | 不干预自动过期（正确行为）；如用户在等，通知其重新发起              |
| 单用户长期不响应 | 属用户行为，不代批；高风险未审批执行恒为 0（S5 红线）               |

**红线**：任何人不代用户批准；support/operator 看不到审批参数明文。
