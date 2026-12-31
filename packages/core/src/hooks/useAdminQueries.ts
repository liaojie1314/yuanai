/** 后台权限会话与操作后的统一缓存更新。 */
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import type { UseMutationResult, UseQueryResult } from '@tanstack/react-query'
import type { AdminSession } from '@yuanai/types'

import { getAdminSession } from '../api/admin'
import { useAuthStore } from '../stores/auth.store'

/** 只从经过认证的后端获取当前账户的管理权限。 */
export function useAdminSession(): UseQueryResult<AdminSession, Error> {
  const token = useAuthStore((state) => state.accessToken)
  const userId = useAuthStore((state) => state.user?.id)
  return useQuery({
    queryKey: ['admin', 'session', userId],
    queryFn: getAdminSession,
    enabled: Boolean(token),
    retry: false,
  })
}

/** 操作成功或部分失败后都刷新真实后台状态。 */
export function useAdminAction<T>(action: () => Promise<T>): UseMutationResult<T, Error, void> {
  const client = useQueryClient()
  return useMutation({
    mutationFn: action,
    onSettled: async () => {
      await client.invalidateQueries({ queryKey: ['admin'] })
    },
  })
}
