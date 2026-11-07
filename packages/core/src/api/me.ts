/** 用户控制中心 API client：权限总览、预算、数据权利与设备。 */

import type {
  DataJob,
  DataRetention,
  DiagnosticsGrant,
  MePermissionKind,
  MePermissions,
  MeUsage,
  UsageGroup,
  UsagePeriod,
  UserBudget,
} from '@yuanai/types'

import { apiClient } from './client'

/** 为一个自有运行主动授权限定字段和时限的诊断访问。 */
export async function grantMyDiagnostics(body: {
  runId: string
  fields: string[]
  durationMinutes: number
}): Promise<DiagnosticsGrant> {
  const { data } = await apiClient.post<DiagnosticsGrant>('/me/diagnostics/grant', body)
  return data
}

/** 用户即时撤销自己的诊断授权。 */
export async function revokeMyDiagnostics(id: string): Promise<DiagnosticsGrant> {
  const { data } = await apiClient.post<DiagnosticsGrant>(`/me/diagnostics/${id}/revoke`)
  return data
}

/** 权限总览（工具/连接/设备/自动化 + 最近使用）。 */
export async function getMyPermissions(
  kind?: MePermissionKind,
  limit = 20,
  offset = 0
): Promise<MePermissions> {
  const { data } = await apiClient.get<MePermissions>('/me/permissions', {
    params: { kind, limit, offset },
  })
  return data
}

/**
 * 暂停或恢复自己的全部 Agent 执行
 * @param paused true = 新 Run 一律拒绝
 */
export async function setAgentPaused(paused: boolean): Promise<void> {
  await apiClient.post('/me/agent-pause', { paused })
}

/**
 * 批量撤销连接或设备
 * @param kind connections | devices
 */
export async function revokeAll(kind: 'connections' | 'devices'): Promise<{ revoked: number }> {
  const { data } = await apiClient.post<{ revoked: number }>(`/me/revoke-all/${kind}`)
  return data
}

/**
 * 自己的用量聚合
 * @param period today | month
 */
export async function getMyUsage(
  period: UsagePeriod = 'month',
  groupBy: UsageGroup = 'model',
  limit = 20,
  offset = 0
): Promise<MeUsage> {
  const { data } = await apiClient.get<MeUsage>('/me/usage', {
    params: { period, group_by: groupBy, limit, offset },
  })
  return data
}

/** 当前预算设置。 */
export async function getMyBudgets(): Promise<UserBudget> {
  const { data } = await apiClient.get<UserBudget>('/me/budgets')
  return data
}

/**
 * 更新预算上限
 * @param budgets null 清空、0 保留；只更新给出的维度，金额不转为浮点数
 */
export async function putMyBudgets(budgets: Partial<UserBudget>): Promise<UserBudget> {
  const { data } = await apiClient.put<UserBudget>('/me/budgets', budgets)
  return data
}

/**
 * 发起数据导出（异步任务）
 * @returns 任务 id，轮询 getExportJob 取下载
 */
export async function requestDataExport(): Promise<{ jobId: string }> {
  const { data } = await apiClient.post('/me/data/export')
  return data
}

/**
 * 查询导出任务状态
 * @param jobId requestDataExport 返回值
 */
export async function getExportJob(jobId: string): Promise<DataJob> {
  const { data } = await apiClient.get<DataJob>(`/me/data/export/${jobId}`)
  return data
}

/**
 * 发起异步删除
 * @param scope 数据类型或 all_account
 */
export async function requestDataDelete(scope: string): Promise<{ jobId: string }> {
  const { data } = await apiClient.post('/me/data/delete', { scope })
  return data
}

/**
 * 查询数据任务进度
 * @param jobId 删除/导出任务 id
 */
export async function getDataJob(jobId: string): Promise<DataJob> {
  const { data } = await apiClient.get<DataJob>(`/me/data/jobs/${jobId}`)
  return data
}

/**
 * 更新保留策略
 * @param retention 天数；空 = 永久
 */
export async function putRetention(retention: DataRetention): Promise<DataRetention> {
  const { data } = await apiClient.put<DataRetention>('/me/retention', retention)
  return data
}

/** 自己的执行节点列表。 */
export async function getMyNodes(): Promise<{
  nodes: Array<{ id: string; name?: string; status: string; lastSeenAt?: string }>
}> {
  const { data } = await apiClient.get('/me/nodes')
  return data
}

/**
 * 远程清除节点本地数据（节点须在线确认）
 * @param nodeId 目标节点
 */
export async function purgeLocalData(nodeId: string): Promise<void> {
  await apiClient.post(`/me/nodes/${nodeId}/purge-local`)
}
