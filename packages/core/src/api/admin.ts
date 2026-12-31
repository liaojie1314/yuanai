/** 运营后台与治理 API client：全部经 apiClient，不直接 fetch。 */

import type {
  AdminOverview,
  AdminSession,
  AdminPolicyInput,
  AdminPolicyVersion,
  AdminRunSummary,
  AdminSystemHealth,
  AdminTool,
  AdminMcpServer,
  AdminExecutionSnapshot,
  AdminUser,
  AuditLogPage,
  BreakGlassRequest,
  DiagnosticRetry,
  DlqEntry,
  FeatureFlag,
  ModelConfig,
  ModelPriceInput,
  NodeItem,
  QueueStats,
  RunDiagnostic,
  SafetyEvent,
  TenantItem,
  UsageCostRow,
} from '@yuanai/types'

import { apiClient } from './client'

/** 治理面响应统一 camelCase；后端 schema 已按 alias 输出。 */
interface AdminApprovalsPage {
  approvals: Array<{
    id: string
    userId: string
    toolName: string
    riskLevel: string
    status: string
    createdAt: string
    decidedAt?: string
  }>
  total: number
}

interface AdminAutomationsPage {
  automations: Array<{
    id: string
    userId: string
    name: string
    status: string
    runs: number
    succeeded: number
    lastTriggeredAt: string | null
    costCny: number
  }>
}

/**
 * 拉取运营一屏聚合
 * @param hours 统计窗口小时数（1-720）
 */
export async function getAdminOverview(hours = 24): Promise<AdminOverview> {
  const { data } = await apiClient.get<{ data: AdminOverview }>('/admin/overview', {
    params: { hours },
  })
  return data.data
}

/**
 * 检索用户列表
 * @param q 邮箱/用户名模糊串
 */
export async function listAdminUsers(
  q = '',
  limit = 50,
  offset = 0
): Promise<{ users: AdminUser[]; total: number }> {
  const { data } = await apiClient.get('/admin/users', { params: { q, limit, offset } })
  return data
}

/**
 * 变更用户角色或停用状态
 * @param patch role 须在角色白名单内
 */
export async function patchAdminUser(
  userId: string,
  patch: { role?: string; isActive?: boolean }
): Promise<void> {
  await apiClient.patch(`/admin/users/${userId}`, patch)
}

/** 租户列表（含成员数）。 */
export async function listTenants(limit = 100, offset = 0): Promise<{ tenants: TenantItem[] }> {
  const { data } = await apiClient.get('/admin/tenants', { params: { limit, offset } })
  return data
}

/**
 * 查询审计链
 * @param action 动作前缀过滤
 */
export async function listAuditEvents(
  action = '',
  limit = 100,
  offset = 0,
  filters: { actorUserId?: string; since?: string; until?: string } = {}
): Promise<AuditLogPage> {
  const { data } = await apiClient.get('/admin/audit-log', {
    params: {
      action,
      limit,
      offset,
      actor_user_id: filters.actorUserId,
      since: filters.since,
      until: filters.until,
    },
  })
  return data
}

/** 全部治理开关。 */
export async function listFeatureFlags(): Promise<{ flags: FeatureFlag[] }> {
  const { data } = await apiClient.get('/admin/feature-flags')
  return data
}

/**
 * 更新治理开关（kill switch 写路径，即时生效）
 * @param patch 只更新给出的字段
 */
export async function updateFeatureFlag(key: string, patch: Partial<FeatureFlag>): Promise<void> {
  await apiClient.put(`/admin/feature-flags/${key}`, patch)
}

/** 模型配置列表与当前可用目录。 */
export async function listModelConfigs(): Promise<{ configs: ModelConfig[]; catalog: unknown[] }> {
  const { data } = await apiClient.get('/admin/models')
  return data
}

/**
 * 更新模型治理配置
 * @param patch 启停/展示名/限额/灰度/fallback
 */
export async function updateModelConfig(
  modelKey: string,
  patch: Partial<ModelConfig>
): Promise<void> {
  await apiClient.put(`/admin/models/${modelKey}`, patch)
}

/**
 * 落一条新价格版本（立即生效）
 * @param prices CNY 单价；input/output 必填
 */
export async function putModelPrice(modelKey: string, prices: ModelPriceInput): Promise<void> {
  await apiClient.post(`/admin/models/${modelKey}/prices`, prices)
}

/**
 * 熔断或恢复模型
 * @param state open 必须带 reason
 */
export async function setModelCircuit(
  modelKey: string,
  state: 'open' | 'closed',
  reason = ''
): Promise<void> {
  await apiClient.post(`/admin/models/${modelKey}/circuit`, { state, reason })
}

/**
 * 成本拆分
 * @param groupBy model | user | assistant | automation
 */
export async function getUsageCost(
  groupBy = 'model',
  days = 30
): Promise<{ groupBy: string; since: string; rows: UsageCostRow[] }> {
  const { data } = await apiClient.get('/admin/usage/cost', { params: { group_by: groupBy, days } })
  return data
}

/** 队列与心跳快照。 */
export async function getQueueStats(): Promise<QueueStats> {
  const { data } = await apiClient.get<{ data: QueueStats }>('/admin/queues')
  return data.data
}

/** 死信列表（前 200 条）。 */
export async function listDlq(): Promise<{ items: DlqEntry[] }> {
  const { data } = await apiClient.get('/admin/queues/dlq')
  return data
}

/** 重试指定死信；省略标识时保留首条重试的旧入口。 */
export async function retryDlq(identifier?: string): Promise<{ retried: string }> {
  const path = identifier
    ? `/admin/dlq/${encodeURIComponent(identifier)}/retry`
    : '/admin/queues/dlq/retry'
  const { data } = await apiClient.post<{ retried: string }>(path)
  return data
}

/** 登记人工对账；不会把原失败运行改成成功或自动重放。 */
export async function reconcileDlq(
  identifier: string,
  note: string
): Promise<{ runId: string; status: string }> {
  const { data } = await apiClient.post<{ runId: string; status: string }>(
    `/admin/dlq/${encodeURIComponent(identifier)}/manual-reconciliation`,
    { note }
  )
  return data
}

/**
 * 安全事件流
 * @param kind 精确过滤
 */
export async function listSafetyEvents(
  kind = '',
  severity = '',
  limit = 100,
  offset = 0
): Promise<{ events: SafetyEvent[] }> {
  const { data } = await apiClient.get('/admin/safety-events', {
    params: { kind, severity, limit, offset },
  })
  return data
}

/** 执行节点列表。 */
export async function listNodes(limit = 100, offset = 0): Promise<{ nodes: NodeItem[] }> {
  const { data } = await apiClient.get('/admin/nodes', { params: { limit, offset } })
  return data
}

/** 撤销执行节点。 */
export async function revokeNode(nodeId: string): Promise<void> {
  await apiClient.post(`/admin/nodes/${nodeId}/revoke`)
}

/** 系统健康快照。 */
export async function getSystemHealth(): Promise<AdminSystemHealth> {
  const { data } = await apiClient.get<{ data: AdminSystemHealth }>('/admin/system-health')
  return data.data
}

/** 跨用户审批视图（脱敏）。 */
export async function listAdminApprovals(
  status = '',
  limit = 100,
  offset = 0
): Promise<AdminApprovalsPage> {
  const { data } = await apiClient.get('/admin/approvals', { params: { status, limit, offset } })
  return data
}

/** 自动化成功率视图。 */
export async function listAdminAutomations(limit = 100, offset = 0): Promise<AdminAutomationsPage> {
  const { data } = await apiClient.get('/admin/automations', { params: { limit, offset } })
  return data
}

/**
 * 发起 break-glass 请求
 * @param body 工单号/原因/限定字段/时限
 */
export async function requestBreakGlass(body: {
  targetUserId: string
  ticket: string
  reason: string
  fields: string[]
  durationMinutes: number
}): Promise<BreakGlassRequest> {
  const { data } = await apiClient.post('/admin/break-glass', body)
  return data
}

/**
 * 批准 break-glass（须批准权限 + 未重放 TOTP，不能自批）
 * @param totpCode 动态验证码
 */
export async function approveBreakGlass(id: string, totpCode: string): Promise<BreakGlassRequest> {
  const { data } = await apiClient.post(`/admin/break-glass/${id}/approve`, { totpCode })
  return data
}

/** 撤销 break-glass 窗口。 */
export async function revokeBreakGlass(id: string): Promise<void> {
  await apiClient.post(`/admin/break-glass/${id}/revoke`)
}

/** 拒绝待审批的紧急诊断请求。 */
export async function denyBreakGlass(id: string): Promise<BreakGlassRequest> {
  const { data } = await apiClient.post<BreakGlassRequest>(`/admin/break-glass/${id}/deny`)
  return data
}

/**
 * Run 诊断（默认脱敏；授权窗口内按 fields 放开）
 * @param runId 目标 Run
 */
export async function getRunDiagnostic(runId: string): Promise<RunDiagnostic> {
  const { data } = await apiClient.get<RunDiagnostic>(`/admin/agent-runs/${runId}/diagnostic`)
  return data
}

/**
 * 重试失败 Run 的幂等步骤
 * @param sequence 步骤序号
 */
export async function retryRunStep(runId: string, sequence: number): Promise<DiagnosticRetry> {
  const { data } = await apiClient.post<DiagnosticRetry>(
    `/admin/agent-runs/${runId}/steps/${sequence}/retry`
  )
  return data
}

/** 获取后端校验过的真实管理会话能力。 */
export async function getAdminSession(): Promise<AdminSession> {
  const { data } = await apiClient.get<AdminSession>('/admin/session')
  return data
}

/** 读取平台注册工具和 MCP 摘要。 */
export async function getAdminTools(): Promise<{ tools: AdminTool[]; servers: AdminMcpServer[] }> {
  const { data } = await apiClient.get<{ tools: AdminTool[]; servers: AdminMcpServer[] }>(
    '/admin/tools'
  )
  return data
}

/** 全局启停已注册工具，真实执行入口消费同一开关。 */
export async function setAdminToolEnabled(name: string, enabled: boolean): Promise<void> {
  await apiClient.patch(`/admin/tools/${encodeURIComponent(name)}`, { enabled })
}

/** 使用正式服务测试或暂停 MCP。 */
export async function manageAdminMcp(
  id: string,
  action: 'test' | 'disable'
): Promise<AdminMcpServer> {
  const { data } = await apiClient.post<AdminMcpServer>(`/admin/mcp-servers/${id}/${action}`)
  return data
}

/** 明确启用经过 schema 校验的 MCP 工具。 */
export async function enableAdminMcp(id: string, enabledTools: string[]): Promise<AdminMcpServer> {
  const { data } = await apiClient.post<AdminMcpServer>(`/admin/mcp-servers/${id}/enable`, {
    enabledTools,
  })
  return data
}

/** 删除 MCP 配置，保留执行历史。 */
export async function deleteAdminMcp(id: string): Promise<void> {
  await apiClient.delete(`/admin/mcp-servers/${id}`)
}

/** 读取运营可见的脱敏执行快照。 */
export async function getAdminExecution(id: string): Promise<AdminExecutionSnapshot> {
  const { data } = await apiClient.get<AdminExecutionSnapshot>(`/admin/tool-executions/${id}`)
  return data
}

/** 按真实状态和分页参数查询运行摘要。 */
export async function listAdminRuns(
  status = '',
  limit = 100,
  offset = 0
): Promise<AdminRunSummary[]> {
  const { data } = await apiClient.get<AdminRunSummary[]>('/admin/agent-runs', {
    params: { status: status || undefined, limit, offset },
  })
  return data
}

/** 查询策略历史，层级过滤与分页由服务端执行。 */
export async function listAdminPolicies(
  scope = '',
  limit = 50,
  offset = 0
): Promise<{ versions: AdminPolicyVersion[]; total: number }> {
  const { data } = await apiClient.get<{ versions: AdminPolicyVersion[]; total: number }>(
    '/admin/policies',
    {
      params: { scope: scope || undefined, limit, offset },
    }
  )
  return data
}

/** 追加经过作用域与规则校验的新策略版本。 */
export async function publishAdminPolicy(input: AdminPolicyInput): Promise<AdminPolicyVersion> {
  const { data } = await apiClient.post<AdminPolicyVersion>('/admin/policies', input)
  return data
}

/** 请求人查询自己的紧急工单，批准人查询完整审批队列。 */
export async function listBreakGlass(
  status = '',
  limit = 20,
  offset = 0
): Promise<{ requests: BreakGlassRequest[]; total: number }> {
  const { data } = await apiClient.get<{ requests: BreakGlassRequest[]; total: number }>(
    '/admin/break-glass',
    { params: { status: status || undefined, limit, offset } }
  )
  return data
}
