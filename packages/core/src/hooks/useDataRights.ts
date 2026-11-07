/** 用户数据权利查询与真实任务操作。 */

import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import type { UseMutationResult, UseQueryResult } from '@tanstack/react-query'
import type {
  DataJob,
  DataJobPage,
  DataRetention,
  DataRetentionState,
  DataScope,
  ExecutionNode,
  LocalDataNodePage,
} from '@yuanai/types'

import * as meApi from '../api/me'
import { revokeExecutionNode } from '../api/tools'
import { useAuthStore } from '../stores/auth.store'

/** 读取持久任务历史，仅有未完成任务时刷新进度。 */
export function useDataJobs(page = 0, enabled = true): UseQueryResult<DataJobPage, Error> {
  const userId = useAuthStore((s) => s.user?.id)
  const token = useAuthStore((s) => s.accessToken)
  return useQuery({
    queryKey: ['me', 'data-jobs', userId, page],
    queryFn: () => meApi.getMyDataJobs(page),
    enabled: Boolean(enabled && userId && token),
    retry: false,
    refetchInterval: (query) =>
      query.state.data?.jobs.some((job) => job.status === 'pending' || job.status === 'running')
        ? 1000
        : false,
  })
}

/** 账号注销时独立于登录会话读取最小完成回执。 */
export function useDeletionReceipt(
  id: string | null,
  token: string | null
): UseQueryResult<DataJob, Error> {
  return useQuery({
    queryKey: ['data-receipt', id],
    queryFn: () => meApi.getDeletionReceipt(id ?? '', token ?? ''),
    enabled: Boolean(id && token),
    retry: false,
    gcTime: 0,
    refetchInterval: (query) =>
      query.state.data?.status === 'completed' || query.state.data?.status === 'failed'
        ? false
        : 1000,
  })
}

/** 读取节点真实在线状态与本机占用。 */
export function useLocalDataNodes(page = 0): UseQueryResult<LocalDataNodePage, Error> {
  const userId = useAuthStore((s) => s.user?.id)
  const token = useAuthStore((s) => s.accessToken)
  return useQuery({
    queryKey: ['me', 'nodes', userId, page],
    queryFn: () => meApi.getMyNodes(page),
    enabled: Boolean(userId && token),
    retry: false,
  })
}

/** 读取并保存保留策略，null 与未提供字段分别传递。 */
export function useDataRetention(enabled = true): {
  query: UseQueryResult<DataRetentionState, Error>
  save: UseMutationResult<DataRetentionState, Error, Partial<DataRetention>>
} {
  const userId = useAuthStore((s) => s.user?.id)
  const token = useAuthStore((s) => s.accessToken)
  const client = useQueryClient()
  const query = useQuery({
    queryKey: ['me', 'retention', userId],
    queryFn: meApi.getRetention,
    enabled: Boolean(enabled && userId && token),
    retry: false,
  })
  const save = useMutation({
    mutationFn: meApi.putRetention,
    onSuccess: async () => {
      await client.invalidateQueries({ queryKey: ['me', 'retention'] })
    },
  })
  return { query, save }
}

/** 创建导出任务后刷新列表。 */
export function useRequestDataExport(): UseMutationResult<DataJob, Error, void> {
  const client = useQueryClient()
  return useMutation({
    mutationFn: meApi.requestDataExport,
    onSuccess: async () => {
      await client.invalidateQueries({ queryKey: ['me', 'data-jobs'] })
    },
  })
}

/** 注销任务用返回的回执接管进度，避免继续请求已失效的账户 API。 */
export function useRequestDataDelete(): UseMutationResult<DataJob, Error, DataScope> {
  const client = useQueryClient()
  return useMutation({
    mutationFn: meApi.requestDataDelete,
    onSuccess: async (job) => {
      if (job.scope === 'all_account') {
        await client.cancelQueries({ queryKey: ['me'] })
        return
      }
      await client.invalidateQueries({ queryKey: ['me', 'data-jobs'] })
    },
  })
}

/** 重新消费失败任务的未完成部分。 */
export function useRetryDataJob(): UseMutationResult<DataJob, Error, string> {
  const client = useQueryClient()
  return useMutation({
    mutationFn: meApi.retryDataJob,
    onSuccess: async (job) => {
      if (job.scope !== 'all_account')
        await client.invalidateQueries({ queryKey: ['me', 'data-jobs'] })
    },
  })
}

/** 远程清除返回异步任务，完成情况以节点确认后的进度为准。 */
export function usePurgeLocalData(): UseMutationResult<DataJob, Error, string> {
  const client = useQueryClient()
  return useMutation({
    mutationFn: meApi.purgeLocalData,
    onSuccess: async () => {
      await client.invalidateQueries({ queryKey: ['me'] })
    },
  })
}

/** 撤销复用节点执行面的完整服务，同时刷新设备与权限摘要。 */
export function useRevokeLocalDataNode(): UseMutationResult<ExecutionNode, Error, string> {
  const client = useQueryClient()
  return useMutation({
    mutationFn: revokeExecutionNode,
    onSettled: async () => {
      await Promise.all(
        ['me', 'execution-nodes', 'resource-grants'].map((key) =>
          client.invalidateQueries({ queryKey: [key] })
        )
      )
    },
  })
}
