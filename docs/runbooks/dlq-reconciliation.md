# Runbook — DLQ 与人工对账（dlq-reconciliation）

**场景**：Run 重投超过上限（`AGENT_MAX_REENQUEUE`，默认 3）进入死信，或副作用
状态未知的失败进入 `manual_reconciliation`。

## 诊断

1. queues-and-dlq 页：DLQ 列表（错误分类、重试次数、`dlq_note`）
2. 对应 Run 诊断看最后一步：工具是否已产生外部副作用（发信/写文件/生成产物）

## 处置

| 分类                                            | 允许的动作                                                                      |
| ----------------------------------------------- | ------------------------------------------------------------------------------- |
| 无副作用错误（白名单错误码，如 `MODEL_FAILED`） | **批量重试**（`POST /admin/dlq/{id}/retry`）                                    |
| 副作用状态未知                                  | `manual_reconciliation`：人工到目标系统核实后再决定重放或放弃，**禁止自动重放** |
| 副作用已确认发生                                | 放弃重试；如需补救，发起新 Run（禁止改判旧 Run）                                |

## 对账记录

人工核实结论写进 safety-events（`dlq` 事件 detail）+ 审计；`docs/dr-drills.md`
的演练含「Worker 重复执行外部副作用」用例，改动重试逻辑前先复跑该用例。
