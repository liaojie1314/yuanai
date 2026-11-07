/** 治理与运营后台 TanStack Query hooks。 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import type { UseMutationResult, UseQueryResult } from '@tanstack/react-query'
import type {
  DiagnosticRetry,
  DiagnosticsGrant,
  MePermissionKind,
  MePermissions,
  MeUsage,
  RunDiagnostic,
  UsageGroup,
  UsagePeriod,
  UserBudget,
} from '@yuanai/types'

import { useAuthStore } from '../stores/auth.store'
import * as adminApi from '../api/admin'
import * as meApi from '../api/me'

/** 读取当前允许的诊断快照；离开页面立即释放可能含授权内容的缓存。 */
export function useRunDiagnostic(runId: string | null): UseQueryResult<RunDiagnostic, Error> {
  const accessToken = useAuthStore((s) => s.accessToken)
  return useQuery({
    queryKey: ['admin', 'diagnostic', runId],
    queryFn: () => adminApi.getRunDiagnostic(runId ?? ''),
    enabled: Boolean(accessToken && runId),
    staleTime: 0,
    gcTime: 0,
  })
}

/** 安全重试后刷新原诊断与运行列表；结果指向新运行。 */
export function useRetryRunStep(runId: string): UseMutationResult<DiagnosticRetry, Error, number> {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (sequence: number) => adminApi.retryRunStep(runId, sequence),
    onSuccess: async () => {
      await client.invalidateQueries({ queryKey: ['admin'] })
    },
  })
}

/** 用户主动授权后刷新诊断缓存。 */
export function useGrantMyDiagnostics(): UseMutationResult<
  DiagnosticsGrant,
  Error,
  Parameters<typeof meApi.grantMyDiagnostics>[0]
> {
  const client = useQueryClient()
  return useMutation({
    mutationFn: meApi.grantMyDiagnostics,
    onSuccess: async () => {
      await client.invalidateQueries({ queryKey: ['admin', 'diagnostic'] })
    },
  })
}

/** 撤销授权时移除缓存中的内容，下一次读取重新校验。 */
export function useRevokeMyDiagnostics(): UseMutationResult<DiagnosticsGrant, Error, string> {
  const client = useQueryClient()
  return useMutation({
    mutationFn: meApi.revokeMyDiagnostics,
    onSuccess: () => {
      client.removeQueries({ queryKey: ['admin', 'diagnostic'] })
    },
  })
}

/**
 * 读取运营一屏聚合
 * @param hours 统计窗口
 */
export function useAdminOverview(hours = 24) {
  const accessToken = useAuthStore((s) => s.accessToken)
  return useQuery({
    queryKey: ['admin', 'overview', hours],
    queryFn: () => adminApi.getAdminOverview(hours),
    enabled: Boolean(accessToken),
  })
}

/** 读取审计链。 */
export function useAuditEvents(action = '', limit = 100) {
  const accessToken = useAuthStore((s) => s.accessToken)
  return useQuery({
    queryKey: ['admin', 'audit', action, limit],
    queryFn: () => adminApi.listAuditEvents(action, limit),
    enabled: Boolean(accessToken),
  })
}

/** 读取治理开关列表。 */
export function useFeatureFlags() {
  const accessToken = useAuthStore((s) => s.accessToken)
  return useQuery({
    queryKey: ['admin', 'flags'],
    queryFn: () => adminApi.listFeatureFlags(),
    enabled: Boolean(accessToken),
  })
}

/**
 * 更新治理开关并失效列表缓存（kill switch 即时生效的客户端面）
 * @param key 开关键名
 */
export function useUpdateFeatureFlag(key: string) {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (patch: Parameters<typeof adminApi.updateFeatureFlag>[1]) =>
      adminApi.updateFeatureFlag(key, patch),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ['admin', 'flags'] })
    },
  })
}

/** 读取模型治理配置。 */
export function useModelConfigs() {
  const accessToken = useAuthStore((s) => s.accessToken)
  return useQuery({
    queryKey: ['admin', 'models'],
    queryFn: () => adminApi.listModelConfigs(),
    enabled: Boolean(accessToken),
  })
}

/** 读取队列与心跳。 */
export function useQueueStats() {
  const accessToken = useAuthStore((s) => s.accessToken)
  return useQuery({
    queryKey: ['admin', 'queues'],
    queryFn: () => adminApi.getQueueStats(),
    enabled: Boolean(accessToken),
    refetchInterval: 15_000,
  })
}

/** 读取安全事件流。 */
export function useSafetyEvents(kind = '') {
  const accessToken = useAuthStore((s) => s.accessToken)
  return useQuery({
    queryKey: ['admin', 'safety', kind],
    queryFn: () => adminApi.listSafetyEvents(kind),
    enabled: Boolean(accessToken),
  })
}

/** 读取权限总览。 */
export function useMyPermissions(
  kind?: MePermissionKind,
  page = 0
): UseQueryResult<MePermissions, Error> {
  const accessToken = useAuthStore((s) => s.accessToken)
  const userId = useAuthStore((s) => s.user?.id)
  return useQuery({
    queryKey: ['me', 'permissions', userId, kind ?? 'all', page],
    queryFn: () => meApi.getMyPermissions(kind, 20, page * 20),
    enabled: Boolean(accessToken && userId),
    retry: false,
  })
}

/**
 * 切换全部 Agent 执行的暂停状态
 * @returns 暂停/恢复后自动刷新总览
 */
export function useAgentPauseToggle(): UseMutationResult<void, Error, boolean> {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (paused: boolean) => meApi.setAgentPaused(paused),
    onSuccess: async () => {
      await client.invalidateQueries({ queryKey: ['me', 'permissions'] })
    },
  })
}

/** 批量撤销后刷新权限及原管理页缓存，失败时也重新读取实际状态。 */
export function useRevokeAll(): UseMutationResult<
  { revoked: number },
  Error,
  'connections' | 'devices'
> {
  const client = useQueryClient()
  return useMutation({
    mutationFn: meApi.revokeAll,
    onSettled: async () => {
      await Promise.all(
        ['me', 'tool-connections', 'execution-nodes', 'resource-grants', 'mcp-servers'].map((key) =>
          client.invalidateQueries({ queryKey: [key] })
        )
      )
    },
  })
}

/**
 * 读取自己的用量
 * @param period today | month
 */
export function useMyUsage(
  period: UsagePeriod = 'month',
  groupBy: UsageGroup = 'model',
  page = 0
): UseQueryResult<MeUsage, Error> {
  const accessToken = useAuthStore((s) => s.accessToken)
  const userId = useAuthStore((s) => s.user?.id)
  return useQuery({
    queryKey: ['me', 'usage', userId, period, groupBy, page],
    queryFn: () => meApi.getMyUsage(period, groupBy, 20, page * 20),
    enabled: Boolean(accessToken && userId),
    retry: false,
  })
}

/** 读取/保存预算设置。 */
export function useMyBudgets(): {
  query: UseQueryResult<UserBudget, Error>
  save: UseMutationResult<UserBudget, Error, Partial<UserBudget>>
} {
  const accessToken = useAuthStore((s) => s.accessToken)
  const userId = useAuthStore((s) => s.user?.id)
  const client = useQueryClient()
  const query = useQuery({
    queryKey: ['me', 'budgets', userId],
    queryFn: () => meApi.getMyBudgets(),
    enabled: Boolean(accessToken && userId),
    retry: false,
  })
  const save = useMutation({
    mutationFn: (budgets: Parameters<typeof meApi.putMyBudgets>[0]) => meApi.putMyBudgets(budgets),
    onSettled: async () => {
      await Promise.all([
        client.invalidateQueries({ queryKey: ['me', 'budgets'] }),
        client.invalidateQueries({ queryKey: ['me', 'usage'] }),
      ])
    },
  })
  return { query, save }
}
