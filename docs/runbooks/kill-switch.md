# Runbook — kill switch 紧急停止（kill-switch）

**场景**：需要立即停止某工具 / 模型 / 执行节点 / 全部 Agent 执行。

## 动作（feature-flags 页或 admin API）

| 目标         | flag 键                           | 生效语义                                             |
| ------------ | --------------------------------- | ---------------------------------------------------- |
| 单个工具     | `tool.<name>.disabled`            | Coordinator 每 Step 前检查 → Step 失败 `TOOL_KILLED` |
| 单个模型     | `model.<key>.disabled` 或 circuit | 新 Run/请求拒 `MODEL_DISABLED`；运行中按策略收尾     |
| 执行节点     | `node.<id>.disabled`              | 该节点不再接 Job                                     |
| 全部 Agent   | `agent.paused`                    | 新 Run 拒创建；现有 Run 进 waiting                   |
| 单用户 Agent | 用户控制中心「暂停」              | 同上，范围限该用户                                   |

**生效时间**：写路径 bump Redis 版本键，评估路径每次比对 → **无 30s 缓存延迟**；
进程内缓存仅兜底 Redis 不可用。

## 验证

1. 置 flag 后立即创建一个目标 Run/调用 → 应被拒（错误码见上表）
2. safety-events 页应出现 `kill_switch` 事件，audit-log 页有对应变更记录
3. 恢复：删/关 flag，`waiting` 的 Run 由恢复逻辑转回 queued

**预算异常拦截告警**（budget blocks > 10/h）也走本页：先在 usage-and-cost 确认是
真实用量激增还是单价配错（models-and-providers 查价格版本），再决定是否全局暂停。
