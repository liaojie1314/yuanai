import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, renderHook, waitFor } from '@testing-library/react'
import { HttpResponse, http } from 'msw'
import { expect, it } from 'vitest'
import type { ReactNode } from 'react'

import { server } from '../../../tests/mocks/server'
import { API_BASE_URL, setTokenGetter } from '../../api/client'
import { useAuthStore } from '../../stores/auth.store'
import { useAgentPauseToggle, useMyPermissions, useRevokeAll } from '../useGovernance'

const USER = {
  id: 'one',
  username: 'one',
  email: 'one@example.test',
  avatarUrl: null,
  createdAt: '',
}
const COUNTS = { tool: 0, connection: 0, device: 0, memory: 0, automation: 0 }

it('换号不展示前一个账户的授权；未登录不发请求', async () => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const wrapper = ({ children }: { children: ReactNode }): ReactNode => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  )
  let calls = 0
  server.use(
    http.get(`${API_BASE_URL}/me/permissions`, ({ request }) => {
      calls += 1
      return HttpResponse.json({
        items: [],
        counts: COUNTS,
        total: request.headers.get('Authorization') === 'Bearer one' ? 1 : 2,
        agentPaused: false,
      })
    })
  )
  setTokenGetter(() => useAuthStore.getState().accessToken)
  useAuthStore.getState().clearAuth()
  const { result } = renderHook(() => useMyPermissions(), { wrapper })
  expect(result.current.fetchStatus).toBe('idle')
  expect(calls).toBe(0)
  act(() => useAuthStore.getState().setAuth(USER, 'one', 'refresh'))
  await waitFor(() => expect(result.current.data?.total).toBe(1))
  act(() => useAuthStore.getState().setAuth({ ...USER, id: 'two' }, 'two', 'refresh'))
  expect(result.current.data).toBeUndefined()
  await waitFor(() => expect(result.current.data?.total).toBe(2))
  client.clear()
})

it('暂停保存真实状态并刷新权限总览', async () => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } })
  const wrapper = ({ children }: { children: ReactNode }): ReactNode => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  )
  let paused = false
  server.use(
    http.get(`${API_BASE_URL}/me/permissions`, () =>
      HttpResponse.json({ items: [], counts: COUNTS, total: 0, agentPaused: paused })
    ),
    http.post(`${API_BASE_URL}/me/agent-pause`, async ({ request }) => {
      expect(await request.json()).toEqual({ paused: true })
      paused = true
      return HttpResponse.json({ agentPaused: true })
    })
  )
  useAuthStore.getState().setAuth(USER, 'one', 'refresh')
  const { result } = renderHook(
    () => ({ query: useMyPermissions(), pause: useAgentPauseToggle() }),
    { wrapper }
  )
  await waitFor(() => expect(result.current.query.data?.agentPaused).toBe(false))
  await act(async () => {
    await result.current.pause.mutateAsync(true)
  })
  await waitFor(() => expect(result.current.query.data?.agentPaused).toBe(true))
  client.clear()
})

it('撤销失败也使原连接、节点与权限缓存失效', async () => {
  const client = new QueryClient({ defaultOptions: { mutations: { retry: false } } })
  const wrapper = ({ children }: { children: ReactNode }): ReactNode => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  )
  server.use(
    http.post(
      `${API_BASE_URL}/me/revoke-all/devices`,
      () => new HttpResponse(null, { status: 503 })
    )
  )
  for (const key of ['me', 'tool-connections', 'execution-nodes', 'resource-grants', 'mcp-servers'])
    client.setQueryData([key, 'existing'], ['old'])
  const { result } = renderHook(() => useRevokeAll(), { wrapper })
  await act(async () => {
    await expect(result.current.mutateAsync('devices')).rejects.toThrow()
  })
  for (const key of ['me', 'tool-connections', 'execution-nodes', 'resource-grants', 'mcp-servers'])
    expect(client.getQueryState([key, 'existing'])?.isInvalidated).toBe(true)
  client.clear()
})
