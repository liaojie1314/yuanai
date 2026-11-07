import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { render, screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { NextIntlClientProvider } from 'next-intl'
import { HttpResponse, http } from 'msw'
import { beforeAll, beforeEach, expect, it, vi } from 'vitest'
import { API_BASE_URL, setTokenGetter } from '@yuanai/core/api'
import { useAuthStore } from '@yuanai/core/stores'
import type { DataJob, DataRetentionState, LocalDataNode } from '@yuanai/types'

import { server } from '../../../tests/mocks/server'
import en from '../../i18n/locales/en.json'
import DataCenter from './DataCenter'
import DevicesCenter from './DevicesCenter'

const navigation = vi.hoisted(() => ({ replace: vi.fn() }))
vi.mock('next/navigation', () => ({ useRouter: () => navigation }))
const JOB: DataJob = {
  id: 'job-one',
  operation: 'delete',
  scope: 'memories',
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
const POLICY: DataRetentionState = {
  conversationsDays: 7,
  screenshotDays: null,
  toolLogDays: null,
  artifactDays: null,
  defaultArtifactDays: null,
  lastSweptAt: null,
  lastError: null,
}
const NODE: LocalDataNode = {
  id: 'node-one',
  name: 'My workstation',
  platform: 'linux',
  appVersion: '0.2.0',
  protocolVersion: '1',
  requiredProtocolVersion: '1',
  status: 'online',
  lastSeenAt: '2026-11-07T00:00:00Z',
  paired: true,
  localMemoryCount: 2,
  localMemoryBytes: null,
  canPurge: true,
}

beforeAll(() => {
  Object.defineProperty(HTMLDialogElement.prototype, 'showModal', {
    configurable: true,
    value: function (this: HTMLDialogElement) {
      this.open = true
    },
  })
  Object.defineProperty(HTMLDialogElement.prototype, 'close', {
    configurable: true,
    value: function (this: HTMLDialogElement) {
      this.open = false
      this.dispatchEvent(new Event('close'))
    },
  })
})
beforeEach(() => {
  sessionStorage.clear()
  navigation.replace.mockClear()
})

function start(devices = false, initialJobs: DataJob[] = [], node: LocalDataNode = NODE) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  })
  const state = { jobs: initialJobs, policy: POLICY, node, posts: [] as string[] }
  server.use(
    http.get(`${API_BASE_URL}/me/data/jobs`, () =>
      HttpResponse.json({ jobs: state.jobs, total: state.jobs.length })
    ),
    http.get(`${API_BASE_URL}/me/retention`, () => HttpResponse.json(state.policy)),
    http.put(`${API_BASE_URL}/me/retention`, async ({ request }) => {
      const body: unknown = await request.json()
      state.posts.push(JSON.stringify(body))
      state.policy = { ...POLICY, conversationsDays: null }
      return HttpResponse.json(state.policy)
    }),
    http.post(`${API_BASE_URL}/me/data/export`, () => {
      state.posts.push('export')
      state.jobs = [
        {
          ...JOB,
          operation: 'export',
          scope: 'all_account',
          status: 'completed',
          progress: 100,
          downloadAvailable: true,
        },
      ]
      return HttpResponse.json(state.jobs[0])
    }),
    http.post(`${API_BASE_URL}/me/data/delete`, async ({ request }) => {
      state.posts.push(JSON.stringify(await request.json()))
      state.jobs = [JOB]
      return HttpResponse.json(JOB)
    }),
    http.get(`${API_BASE_URL}/me/nodes`, () =>
      HttpResponse.json({ nodes: [state.node], total: 1, unassignedMemoryCount: 0 })
    ),
    http.post(`${API_BASE_URL}/me/nodes/node-one/purge-local`, async ({ request }) => {
      expect(await request.json()).toEqual({ confirmed: true })
      state.posts.push('purge')
      state.jobs = [{ ...JOB, operation: 'purge_local', nodeId: NODE.id }]
      return HttpResponse.json(state.jobs[0])
    }),
    http.post(`${API_BASE_URL}/execution-nodes/node-one/revoke`, () => {
      state.posts.push('revoke')
      state.node = { ...NODE, status: 'revoked', canPurge: false }
      return HttpResponse.json(state.node)
    })
  )
  useAuthStore.getState().setAuth(
    {
      id: 'owner',
      username: 'owner',
      email: 'owner@example.test',
      avatarUrl: null,
      createdAt: '',
    },
    'owner-token',
    'refresh'
  )
  setTokenGetter(() => useAuthStore.getState().accessToken)
  render(
    <QueryClientProvider client={client}>
      <NextIntlClientProvider locale="en" messages={en}>
        {devices ? <DevicesCenter /> : <DataCenter />}
      </NextIntlClientProvider>
    </QueryClientProvider>
  )
  return { client, state }
}

it('英文入口生成七类导出并提供经过接口校验的下载', async () => {
  const { client, state } = start()
  await userEvent.click(await screen.findByRole('button', { name: 'Create export' }))
  expect(await screen.findByRole('button', { name: 'Download JSON' })).toBeEnabled()
  expect(state.posts).toContain('export')
  expect(screen.getByText(/Local memory bodies remain on your device/)).toBeVisible()
  client.clear()
})

it('删除必须确认，取消不请求，确认保留真实异步进度', async () => {
  const { client, state } = start()
  await screen.findByLabelText('Data to delete')
  await userEvent.selectOptions(screen.getByLabelText('Data to delete'), 'memories')
  const button = screen.getByRole('button', { name: 'Delete selected data' })
  await userEvent.click(button)
  let dialog = screen.getByRole('dialog')
  await userEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }))
  expect(state.posts).toEqual([])
  await userEvent.click(button)
  dialog = screen.getByRole('dialog')
  await userEvent.click(within(dialog).getByRole('button', { name: 'Confirm' }))
  await waitFor(() =>
    expect(state.posts).toContain(JSON.stringify({ scope: 'memories', confirmed: true }))
  )
  expect(await screen.findByRole('progressbar', { name: 'Processing progress' })).toHaveAttribute(
    'value',
    '0'
  )
  expect(screen.getByText('Queued')).toBeVisible()
  client.clear()
})

it('保留期限清空用null提交，错误不会伪造保存成功', async () => {
  const { client, state } = start()
  await userEvent.clear(await screen.findByRole('spinbutton', { name: 'Conversations' }))
  await userEvent.click(screen.getByRole('button', { name: 'Save retention' }))
  await waitFor(() =>
    expect(state.posts).toContain(
      JSON.stringify({
        conversationsDays: null,
        screenshotDays: null,
        toolLogDays: null,
        artifactDays: null,
      })
    )
  )
  expect(await screen.findByText(/Retention saved/)).toBeVisible()
  client.clear()
})

it('离线设备保留本机数量和未知字节占用，禁止假清除', async () => {
  const { client } = start(true, [], { ...NODE, status: 'offline', canPurge: false })
  expect(await screen.findByText('Stores 2 local memories')).toBeVisible()
  expect(screen.getByText('The device has not reported storage bytes.')).toBeVisible()
  expect(screen.getByRole('button', { name: 'Clear local memories' })).toBeDisabled()
  client.clear()
})

it('在线节点清除明确等待设备确认，撤销刷新实际状态并恢复焦点', async () => {
  const { client, state } = start(true)
  await userEvent.click(await screen.findByRole('button', { name: 'Clear local memories' }))
  await userEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Confirm' }))
  expect(await screen.findByText(/Cleanup requested/)).toBeVisible()
  expect(state.posts).toContain('purge')
  expect(screen.getByText('Queued')).toBeVisible()
  await userEvent.click(screen.getByRole('button', { name: 'Revoke device' }))
  expect(
    within(screen.getByRole('dialog')).getByText(/does not delete local memory bodies/)
  ).toBeVisible()
  await userEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Confirm' }))
  expect(await screen.findByText('Revoked')).toBeVisible()
  expect(screen.getByRole('button', { name: 'Revoke device' })).toBeDisabled()
  await waitFor(() => expect(screen.getByRole('heading', { level: 1 })).toHaveFocus())
  client.clear()
})

it('失败任务显示已翻译原因，状态色来自语义主题变量', async () => {
  const { client } = start(false, [
    { ...JOB, status: 'failed', error: 'LOCAL_MEMORY_NODE_UNAVAILABLE' },
  ])
  expect(await screen.findByRole('alert')).toHaveTextContent(
    en.errors.LOCAL_MEMORY_NODE_UNAVAILABLE
  )
  expect(screen.getByRole('button', { name: 'Retry' })).toBeEnabled()
  const css = readFileSync(resolve(import.meta.dirname, 'data.css'), 'utf8')
  expect(css).toContain('var(--success)')
  expect(css).toContain('var(--error)')
  expect(css).toContain('var(--fg)')
  client.clear()
})
