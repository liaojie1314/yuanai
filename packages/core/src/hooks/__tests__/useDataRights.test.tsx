import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, renderHook, waitFor } from '@testing-library/react'
import { HttpResponse, http } from 'msw'
import { expect, it } from 'vitest'
import type { ReactNode } from 'react'

import { server } from '../../../tests/mocks/server'
import { API_BASE_URL, setTokenGetter } from '../../api/client'
import { downloadMyData, getDeletionReceipt } from '../../api/me'
import { useAuthStore } from '../../stores/auth.store'
import {
  useDataJobs,
  useDataRetention,
  usePurgeLocalData,
  useRequestDataDelete,
} from '../useDataRights'

const USER = {
  id: 'one',
  username: 'one',
  email: 'one@example.test',
  avatarUrl: null,
  createdAt: '',
}
const JOB = {
  id: 'job-one',
  scope: 'memories',
  operation: 'delete',
  status: 'pending',
  progress: 0,
  completedItems: 0,
  totalItems: 1,
  nodeId: null,
  error: null,
  createdAt: '2026-11-07T00:00:00Z',
  finishedAt: null,
  expiresAt: null,
  downloadAvailable: false,
  receiptToken: null,
}

function setup() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  setTokenGetter(() => useAuthStore.getState().accessToken)
  const wrapper = ({ children }: { children: ReactNode }): ReactNode => (
    <QueryClientProvider client={client}>{children}</QueryClientProvider>
  )
  return { client, wrapper }
}

it('任务按用户隔离缓存；未登录不请求', async () => {
  const { client, wrapper } = setup()
  let calls = 0
  server.use(
    http.get(`${API_BASE_URL}/me/data/jobs`, ({ request }) => {
      calls += 1
      return HttpResponse.json({
        jobs: [{ ...JOB, id: request.headers.get('Authorization') }],
        total: 1,
      })
    })
  )
  useAuthStore.getState().clearAuth()
  const { result } = renderHook(() => useDataJobs(), { wrapper })
  expect(result.current.fetchStatus).toBe('idle')
  expect(calls).toBe(0)
  act(() => useAuthStore.getState().setAuth(USER, 'one', 'refresh'))
  await waitFor(() => expect(result.current.data?.jobs[0]?.id).toBe('Bearer one'))
  act(() => useAuthStore.getState().setAuth({ ...USER, id: 'two' }, 'two', 'refresh'))
  expect(result.current.data).toBeUndefined()
  await waitFor(() => expect(result.current.data?.jobs[0]?.id).toBe('Bearer two'))
  client.clear()
})

it('保留策略的显式null被传递，保存后回读实际结果', async () => {
  const { client, wrapper } = setup()
  useAuthStore.getState().setAuth(USER, 'one', 'refresh')
  let days: number | null = 7
  server.use(
    http.get(`${API_BASE_URL}/me/retention`, () =>
      HttpResponse.json({
        conversationsDays: days,
        screenshotDays: null,
        toolLogDays: null,
        artifactDays: null,
        defaultArtifactDays: null,
        lastSweptAt: null,
        lastError: null,
      })
    ),
    http.put(`${API_BASE_URL}/me/retention`, async ({ request }) => {
      expect(await request.json()).toEqual({ conversationsDays: null })
      days = null
      return HttpResponse.json({ conversationsDays: days })
    })
  )
  const { result } = renderHook(() => useDataRetention(), { wrapper })
  await waitFor(() => expect(result.current.query.data?.conversationsDays).toBe(7))
  await act(async () => {
    await result.current.save.mutateAsync({ conversationsDays: null })
  })
  await waitFor(() => expect(result.current.query.data?.conversationsDays).toBeNull())
  client.clear()
})

it('删除与清除明确确认范围，节点清除返回可追踪任务', async () => {
  const { client, wrapper } = setup()
  server.use(
    http.post(`${API_BASE_URL}/me/data/delete`, async ({ request }) => {
      expect(await request.json()).toEqual({ scope: 'memories', confirmed: true })
      return HttpResponse.json(JOB)
    }),
    http.post(`${API_BASE_URL}/me/nodes/owned-node/purge-local`, async ({ request }) => {
      expect(await request.json()).toEqual({ confirmed: true })
      return HttpResponse.json({ ...JOB, operation: 'purge_local', nodeId: 'owned-node' })
    })
  )
  const { result } = renderHook(
    () => ({ remove: useRequestDataDelete(), purge: usePurgeLocalData() }),
    { wrapper }
  )
  await act(async () => {
    expect((await result.current.remove.mutateAsync('memories')).id).toBe('job-one')
    expect((await result.current.purge.mutateAsync('owned-node')).nodeId).toBe('owned-node')
  })
  client.clear()
})

it('导出经所有者下载端点，注销回执凭据只放请求头', async () => {
  server.use(
    http.get(`${API_BASE_URL}/me/data/export/owned-job/download`, () =>
      HttpResponse.json({ conversations: { messages: [] }, local_bodies_included: false })
    ),
    http.get(`${API_BASE_URL}/me/data/jobs/owned-job/receipt`, ({ request }) => {
      expect(request.headers.get('X-Data-Receipt')).toBe('scoped-receipt')
      expect(request.headers.has('Authorization')).toBe(false)
      expect(new URL(request.url).search).toBe('')
      return HttpResponse.json({ ...JOB, status: 'completed', progress: 100 })
    })
  )
  expect((await downloadMyData('owned-job'))['local_bodies_included']).toBe(false)
  expect((await getDeletionReceipt('owned-job', 'scoped-receipt')).progress).toBe(100)
})
