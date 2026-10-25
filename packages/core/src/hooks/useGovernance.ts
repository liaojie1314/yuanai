/** 治理与运营后台 TanStack Query hooks。 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'

import { useAuthStore } from '../stores/auth.store'
import * as adminApi from '../api/admin'
import * as meApi from '../api/me'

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
export function useMyPermissions() {
  const accessToken = useAuthStore((s) => s.accessToken)
  return useQuery({
    queryKey: ['me', 'permissions'],
    queryFn: () => meApi.getMyPermissions(),
    enabled: Boolean(accessToken),
  })
}

/**
 * 切换全部 Agent 执行的暂停状态
 * @returns 暂停/恢复后自动刷新总览
 */
export function useAgentPauseToggle() {
  const client = useQueryClient()
  return useMutation({
    mutationFn: (paused: boolean) => meApi.setAgentPaused(paused),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ['me', 'permissions'] })
    },
  })
}

/**
 * 读取自己的用量
 * @param period today | month
 */
export function useMyUsage(period: 'today' | 'month' = 'month') {
  const accessToken = useAuthStore((s) => s.accessToken)
  return useQuery({
    queryKey: ['me', 'usage', period],
    queryFn: () => meApi.getMyUsage(period),
    enabled: Boolean(accessToken),
  })
}

/** 读取/保存预算设置。 */
export function useMyBudgets() {
  const accessToken = useAuthStore((s) => s.accessToken)
  const client = useQueryClient()
  const query = useQuery({
    queryKey: ['me', 'budgets'],
    queryFn: () => meApi.getMyBudgets(),
    enabled: Boolean(accessToken),
  })
  const save = useMutation({
    mutationFn: (budgets: Parameters<typeof meApi.putMyBudgets>[0]) => meApi.putMyBudgets(budgets),
    onSuccess: () => {
      void client.invalidateQueries({ queryKey: ['me', 'budgets'] })
    },
  })
  return { query, save }
}
