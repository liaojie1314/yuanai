/** 用户控制中心 API client：权限总览、预算、数据权利与设备。 */

import type {
  DataJob,
  DataJobPage,
  DataRetention,
  DataRetentionState,
  DataScope,
  DiagnosticsGrant,
  MePermissionKind,
  MePermissions,
  MeUsage,
  LocalDataNodePage,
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
 * @returns 数据任务摘要，使用其 id 查询进度并下载导出包
 */
export async function requestDataExport(): Promise<DataJob> {
  const { data } = await apiClient.post<DataJob>('/me/data/export')
  return data
}

/**
 * 查询导出任务状态
 * @param jobId requestDataExport 返回任务的 id
 */
export async function getExportJob(jobId: string): Promise<DataJob> {
  const { data } = await apiClient.get<DataJob>(`/me/data/export/${jobId}`)
  return data
}

/**
 * 发起异步删除
 * @param scope 数据类型或 all_account
 */
export async function requestDataDelete(scope: DataScope): Promise<DataJob> {
  const { data } = await apiClient.post<DataJob>('/me/data/delete', { scope, confirmed: true })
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
 * @param retention 天数；null 清除用户期限，默认规则仍生效
 */
export async function putRetention(retention: Partial<DataRetention>): Promise<DataRetentionState> {
  const { data } = await apiClient.put<DataRetentionState>('/me/retention', retention)
  return data
}

/** 自己的执行节点列表。 */
export async function getMyNodes(page = 0): Promise<LocalDataNodePage> {
  const { data } = await apiClient.get<LocalDataNodePage>('/me/nodes', {
    params: { limit: 20, offset: page * 20 },
  })
  return data
}

/**
 * 远程清除节点本地数据（节点须在线确认）
 * @param nodeId 目标节点
 */
export async function purgeLocalData(nodeId: string): Promise<DataJob> {
  const { data } = await apiClient.post<DataJob>(`/me/nodes/${nodeId}/purge-local`, {
    confirmed: true,
  })
  return data
}

/** 读取本人数据任务历史，刷新后仍可继续查看进度。 */
export async function getMyDataJobs(page = 0): Promise<DataJobPage> {
  const { data } = await apiClient.get<DataJobPage>('/me/data/jobs', {
    params: { limit: 20, offset: page * 20 },
  })
  return data
}

/** 下载经过所有者校验的七类导出包。 */
export async function downloadMyData(jobId: string): Promise<Record<string, unknown>> {
  const { data } = await apiClient.get<Record<string, unknown>>(`/me/data/export/${jobId}/download`)
  return data
}

/** 重试失败的数据任务，保留已完成进度。 */
export async function retryDataJob(jobId: string): Promise<DataJob> {
  const { data } = await apiClient.post<DataJob>(`/me/data/jobs/${jobId}/retry`)
  return data
}

/** 注销后只使用专用凭据读取本次任务摘要，凭据不放入 URL。 */
export async function getDeletionReceipt(jobId: string, token: string): Promise<DataJob> {
  const { data } = await apiClient.get<DataJob>(`/me/data/jobs/${jobId}/receipt`, {
    headers: { Authorization: false, 'X-Data-Receipt': token },
  })
  return data
}

/** 读取保留策略与周期清理结果。 */
export async function getRetention(): Promise<DataRetentionState> {
  const { data } = await apiClient.get<DataRetentionState>('/me/retention')
  return data
}
