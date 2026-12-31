import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, renderHook, waitFor } from '@testing-library/react'
import { HttpResponse, http } from 'msw'
import { expect, it } from 'vitest'
import type { ReactNode } from 'react'

import { server } from '../../../tests/mocks/server'
import { API_BASE_URL, setTokenGetter } from '../../api/client'
import { useAuthStore } from '../../stores/auth.store'
import { useAdminAction, useAdminSession } from '../useAdminQueries'

it('后台权限按账号查询，换号不会复用旧管理员权限', async () => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const wrapper = ({ children }: { children: ReactNode }): ReactNode => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  )
  const user = {
    id: 'one',
    username: 'one',
    email: 'one@example.test',
    avatarUrl: null,
    createdAt: '',
  }
  setTokenGetter(() => useAuthStore.getState().accessToken)
  useAuthStore.getState().setAuth(user, 'one', 'refresh')
  server.use(
    http.get(`${API_BASE_URL}/admin/session`, ({ request }) =>
      HttpResponse.json(
        request.headers.get('Authorization') === 'Bearer one'
          ? { userId: 'one', role: 'operator', permissions: ['admin.models:write'] }
          : { userId: 'two', role: 'support', permissions: ['diag.run:read'] }
      )
    )
  )
  const { result } = renderHook(() => useAdminSession(), { wrapper })
  await waitFor(() => expect(result.current.data?.userId).toBe('one'))
  act(() => useAuthStore.getState().setAuth({ ...user, id: 'two' }, 'two', 'refresh'))
  expect(result.current.data).toBeUndefined()
  await waitFor(() => expect(result.current.data?.permissions).toEqual(['diag.run:read']))
  client.clear()
})

it('后台变更完成后使读取缓存失效，失败也重新核对服务端状态', async () => {
  const client = new QueryClient()
  const wrapper = ({ children }: { children: ReactNode }): ReactNode => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  )
  const { result } = renderHook(
    () => useAdminAction(() => Promise.reject(new Error('synthetic rejection'))),
    { wrapper }
  )
  client.setQueryData(['admin', 'list'], ['old'])
  await act(async () => {
    await expect(result.current.mutateAsync()).rejects.toThrow('synthetic rejection')
  })
  expect(client.getQueryState(['admin', 'list'])?.isInvalidated).toBe(true)
  client.clear()
})
