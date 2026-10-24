# Runbook — Provider 熔断与恢复（provider-circuit）

**场景**：某 AI Provider/模型故障（超时、配额、内容策略误杀）需要快速切流。

## 熔断

1. models-and-providers 页选目标模型 → **熔断**（open + 原因必填）
2. 确认 fallback：`model_configs.fallback_model_key` 已配且**能力对齐**
   （vision/tools 不降级；能力不满足则不 fallback，直接拒绝并记原因）
3. 验证：新 Run 的 `requested_model != model` 且原因落库；用户请求的模型与实际
   路由模型都在 Run 记录里

## 恢复

1. Provider 恢复后**先灰度**：gray_tenant_ids 填入测试租户放小流量
2. 观察 usage-and-cost 的错误率与延迟 15 分钟
3. 全量恢复：circuit closed + 清空灰度
4. 熔断与恢复全动作在 audit-log 可查（`admin.model.circuit`）

## 红线

- fallback **不得**跨数据区域（policy `allowed_data_regions` 拦截）
- fallback **不得**用于绕过预算（预算按用户计，不按模型计）
