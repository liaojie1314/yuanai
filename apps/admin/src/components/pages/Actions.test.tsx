import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { expect, it } from 'vitest'

import { DIAGNOSTIC, QUEUE } from '../../../tests/fixtures'
import { BASE, renderAdmin } from '../../../tests/render'
import { server } from '../../../tests/setup'
import { FlagsPage, ModelsPage, ToolsPage } from './ConfigurationPages'
import { NodesPage, UsersPage } from './DirectoryPages'
import { DiagnosticPanel, QueuesPage } from './RunPages'
import { SafetyPage } from './SecurityPages'

it('编辑用户前确认目标，保存真实角色与停用状态并刷新', async () => {
  let body: unknown
  let reads = 0
  server.use(
    http.get(`${BASE}/admin/users`, () => {
      reads++
      return HttpResponse.json({
        users: [
          {
            id: 'u',
            username: 'Example',
            email: 'u@example.test',
            role: 'user',
            isActive: true,
            mfaEnabled: true,
            createdAt: '2026-11-07T00:00:00Z',
          },
        ],
        total: 1,
      })
    }),
    http.patch(`${BASE}/admin/users/u`, async ({ request }) => {
      body = await request.json()
      return new HttpResponse(null, { status: 204 })
    })
  )
  renderAdmin(<UsersPage />)
  const user = userEvent.setup()
  const edit = await screen.findByRole('button', { name: 'Edit' })
  expect(edit).toBeEnabled()
  await user.click(edit)
  expect(screen.getByRole('dialog')).toHaveAccessibleName('Edit · u@example.test')
  await user.selectOptions(screen.getByRole('combobox', { name: 'Role' }), 'support')
  await user.click(screen.getByRole('checkbox'))
  expect(body).toBeUndefined()
  await user.click(screen.getByRole('button', { name: 'Confirm action' }))
  await waitFor(() => expect(body).toEqual({ role: 'support', isActive: false }))
  await waitFor(() => expect(reads).toBeGreaterThan(1))
})

it('模型的清空字段以 null 提交，价格与熔断均通过 HTTP', async () => {
  const bodies: unknown[] = []
  server.use(
    http.get(`${BASE}/admin/models`, () =>
      HttpResponse.json({
        configs: [
          {
            modelKey: 'synthetic',
            displayName: 'Synthetic',
            enabled: true,
            dailyTokenLimit: 100,
            fallbackModelKey: null,
            circuitState: 'closed',
          },
        ],
        catalog: [],
      })
    ),
    http.put(`${BASE}/admin/models/synthetic`, async ({ request }) => {
      bodies.push(await request.json())
      return new HttpResponse(null, { status: 204 })
    }),
    http.post(`${BASE}/admin/models/synthetic/prices`, async ({ request }) => {
      bodies.push(await request.json())
      return new HttpResponse(null, { status: 204 })
    }),
    http.post(`${BASE}/admin/models/synthetic/circuit`, async ({ request }) => {
      bodies.push(await request.json())
      return new HttpResponse(null, { status: 204 })
    })
  )
  renderAdmin(<ModelsPage />)
  const user = userEvent.setup()
  await user.click(await screen.findByRole('button', { name: 'Edit' }))
  await user.clear(screen.getByRole('spinbutton', { name: 'Daily token limit' }))
  await user.click(screen.getByRole('button', { name: 'Confirm action' }))
  await waitFor(() =>
    expect(bodies[0]).toMatchObject({ dailyTokenLimit: null, fallbackModelKey: null })
  )
  await user.click(screen.getByRole('button', { name: 'Update prices' }))
  await user.type(screen.getByRole('spinbutton', { name: 'Input price / million tokens' }), '0.5')
  await user.type(screen.getByRole('spinbutton', { name: 'Output price / million tokens' }), '2')
  await user.click(screen.getByRole('button', { name: 'Confirm action' }))
  await waitFor(() => expect(bodies[1]).toMatchObject({ input: 0.5, output: 2 }))
  await user.click(screen.getByRole('button', { name: 'Open circuit' }))
  await user.type(screen.getByRole('textbox', { name: 'Reason' }), 'Synthetic incident')
  await user.click(screen.getByRole('button', { name: 'Confirm action' }))
  await waitFor(() => expect(bodies[2]).toEqual({ state: 'open', reason: 'Synthetic incident' }))
})

it('功能开关灰度条件可清空，权限不足不出现编辑', async () => {
  let body: unknown
  server.use(
    http.get(`${BASE}/admin/feature-flags`, () =>
      HttpResponse.json({
        flags: [{ key: 'test', description: 'Test flag', enabled: true, rolloutPercent: 50 }],
      })
    ),
    http.put(`${BASE}/admin/feature-flags/test`, async ({ request }) => {
      body = await request.json()
      return new HttpResponse(null, { status: 204 })
    })
  )
  const rendered = renderAdmin(<FlagsPage />)
  const user = userEvent.setup()
  await user.click(await screen.findByRole('button', { name: 'Edit' }))
  await user.clear(screen.getByRole('spinbutton', { name: 'Rollout percentage' }))
  await user.click(screen.getByRole('button', { name: 'Confirm action' }))
  await waitFor(() =>
    expect(body).toMatchObject({
      rolloutPercent: null,
      tenantIds: null,
      userIds: null,
      clientVersions: null,
    })
  )
  rendered.unmount()
  renderAdmin(<FlagsPage />, 'en', [])
  await screen.findByText('Test flag')
  expect(screen.queryByRole('button', { name: 'Edit' })).not.toBeInTheDocument()
})

it('工具开关与 MCP 显式选工具、测试、停用、删除都有真实消费者', async () => {
  const calls: string[] = []
  let enabled: unknown
  const connector = {
    id: 'mcp-one',
    name: 'Synthetic MCP',
    transport: 'http',
    status: 'active',
    schemaHash: 'hash',
    lastVerifiedAt: null,
    tools: ['read', 'write'],
    enabledTools: ['read'],
  }
  server.use(
    http.get(`${BASE}/admin/tools`, () =>
      HttpResponse.json({
        tools: [
          {
            name: 'calculate',
            version: '1',
            riskLevel: 'low',
            sideEffect: 'none',
            dataRegion: null,
            enabled: true,
          },
        ],
        servers: [connector],
      })
    ),
    http.patch(`${BASE}/admin/tools/calculate`, async ({ request }) => {
      expect(await request.json()).toEqual({ enabled: false })
      calls.push('tool')
      return new HttpResponse(null, { status: 204 })
    }),
    http.post(`${BASE}/admin/mcp-servers/mcp-one/:action`, async ({ params, request }) => {
      calls.push(String(params.action))
      if (params.action === 'enable') enabled = await request.json()
      return HttpResponse.json(connector)
    }),
    http.delete(`${BASE}/admin/mcp-servers/mcp-one`, () => {
      calls.push('delete')
      return new HttpResponse(null, { status: 204 })
    })
  )
  renderAdmin(<ToolsPage />)
  const user = userEvent.setup()
  const disable = (await screen.findAllByRole('button', { name: 'Disable' }))[0]
  expect(disable).toBeEnabled()
  if (!disable) throw new Error('missing tool action')
  await user.click(disable)
  await user.click(screen.getByRole('button', { name: 'Confirm action' }))
  await waitFor(() => expect(calls).toContain('tool'))
  await user.click(screen.getByRole('button', { name: 'Choose enabled tools' }))
  await user.click(screen.getByRole('checkbox', { name: 'write' }))
  await user.click(screen.getByRole('button', { name: 'Confirm action' }))
  await waitFor(() => expect(enabled).toEqual({ enabledTools: ['read', 'write'] }))
  for (const [label, action] of [
    ['Test connection', 'test'],
    ['Delete connector', 'delete'],
  ]) {
    if (!label || !action) continue
    await user.click(screen.getByRole('button', { name: label }))
    await user.click(screen.getByRole('button', { name: 'Confirm action' }))
    await waitFor(() => expect(calls).toContain(action))
  }
})

it('节点撤销失败可读，不泄漏异常正文', async () => {
  server.use(
    http.get(`${BASE}/admin/nodes`, () =>
      HttpResponse.json({ nodes: [{ id: 'node-one', name: 'Device', status: 'online' }] })
    ),
    http.post(`${BASE}/admin/nodes/node-one/revoke`, () =>
      HttpResponse.json(
        { detail: { code: 'GOV_PERMISSION_DENIED', secret: 'must-not-render' } },
        { status: 403 }
      )
    )
  )
  renderAdmin(<NodesPage />)
  const user = userEvent.setup()
  const button = await screen.findByRole('button', { name: 'Revoke node' })
  expect(button).toBeEnabled()
  await user.click(button)
  await user.click(screen.getByRole('button', { name: 'Confirm action' }))
  expect(await within(screen.getByRole('dialog')).findByRole('alert')).toHaveTextContent(
    'not permitted'
  )
  expect(screen.queryByText('must-not-render')).not.toBeInTheDocument()
})

it('死信重试和人工对账均保留明确目标', async () => {
  const calls: string[] = []
  server.use(
    http.get(`${BASE}/admin/queues`, () => HttpResponse.json({ data: QUEUE })),
    http.get(`${BASE}/admin/queues/dlq`, () =>
      HttpResponse.json({
        items: [
          {
            id: 'entry-one',
            runId: 'run-one',
            state: 'pending',
            errorCode: 'READ_TIMEOUT',
            retryCount: 1,
          },
        ],
      })
    ),
    http.post(`${BASE}/admin/dlq/entry-one/retry`, () => {
      calls.push('retry')
      return HttpResponse.json({ retried: 'run-two' })
    }),
    http.post(`${BASE}/admin/dlq/entry-one/manual-reconciliation`, async ({ request }) => {
      expect(await request.json()).toEqual({ note: 'Checked external state' })
      calls.push('manual')
      return HttpResponse.json({ runId: 'run-one', status: 'manual_reconciliation' })
    })
  )
  renderAdmin(<QueuesPage />)
  const user = userEvent.setup()
  await user.click(await screen.findByRole('button', { name: 'Safely retry' }))
  await user.click(screen.getByRole('button', { name: 'Confirm action' }))
  await waitFor(() => expect(calls).toContain('retry'))
  await user.click(screen.getByRole('button', { name: 'Manual reconciliation' }))
  await user.type(
    screen.getByRole('textbox', { name: 'Reconciliation note' }),
    'Checked external state'
  )
  await user.click(screen.getByRole('button', { name: 'Confirm action' }))
  await waitFor(() => expect(calls).toContain('manual'))
})

it('运行诊断只重试指定失败步骤', async () => {
  let retried = false
  server.use(
    http.get(`${BASE}/admin/agent-runs/run-1/diagnostic`, () => HttpResponse.json(DIAGNOSTIC)),
    http.post(`${BASE}/admin/agent-runs/run-1/steps/1/retry`, () => {
      retried = true
      return HttpResponse.json({ runId: 'new-run', status: 'queued' })
    })
  )
  renderAdmin(<DiagnosticPanel runId="run-1" onClose={() => {}} />)
  const user = userEvent.setup()
  const button = await screen.findByRole('button', { name: 'Safely retry step' })
  expect(button).toBeEnabled()
  await user.click(button)
  await user.click(screen.getByRole('button', { name: 'Confirm action' }))
  await waitFor(() => expect(retried).toBe(true))
})

it('安全页内可达策略发布，发布真实规则并刷新', async () => {
  let body: unknown
  server.use(
    http.get(`${BASE}/admin/break-glass`, () => HttpResponse.json({ requests: [], total: 0 })),
    http.get(`${BASE}/admin/safety-events`, () => HttpResponse.json({ events: [] })),
    http.get(`${BASE}/admin/policies`, () => HttpResponse.json({ versions: [], total: 0 })),
    http.post(`${BASE}/admin/policies`, async ({ request }) => {
      body = await request.json()
      return HttpResponse.json({ id: 1, version: 1 })
    })
  )
  renderAdmin(<SafetyPage />)
  const user = userEvent.setup()
  await user.click(await screen.findByRole('button', { name: 'Publish policy version' }))
  await user.type(screen.getByRole('spinbutton', { name: 'Maximum steps' }), '8')
  await user.type(
    screen.getByRole('textbox', { name: 'Denied tools (comma separated)' }),
    'send_email'
  )
  await user.click(screen.getByRole('button', { name: 'Confirm action' }))
  await waitFor(() =>
    expect(body).toMatchObject({
      scope: 'platform',
      rules: { limits: { max_steps: 8 }, denied_tools: ['send_email'] },
    })
  )
})

it('暂停平台入口真实更新已有运行时消费的开关', async () => {
  let body: unknown
  server.use(
    http.get(`${BASE}/admin/feature-flags`, () => HttpResponse.json({ flags: [] })),
    http.put(`${BASE}/admin/feature-flags/agent.paused`, async ({ request }) => {
      body = await request.json()
      return new HttpResponse(null, { status: 204 })
    })
  )
  renderAdmin(<FlagsPage />)
  const user = userEvent.setup()
  const button = await screen.findByRole('button', { name: 'Pause platform agents' })
  await waitFor(() => expect(button).toBeEnabled())
  await user.click(button)
  await user.click(screen.getByRole('button', { name: 'Confirm action' }))
  await waitFor(() => expect(body).toEqual({ enabled: true }))
})
