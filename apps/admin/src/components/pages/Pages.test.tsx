import { screen, waitFor, within } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { HttpResponse, http } from 'msw'
import { describe, expect, it } from 'vitest'
import type { ComponentType } from 'react'

import { HEALTH, OVERVIEW, QUEUE } from '../../../tests/fixtures'
import { BASE, renderAdmin } from '../../../tests/render'
import { server } from '../../../tests/setup'
import { FlagsPage, ModelsPage, ToolsPage } from './ConfigurationPages'
import { ApprovalsPage, AutomationsPage, NodesPage, TenantsPage, UsersPage } from './DirectoryPages'
import { QueuesPage, RunsPage } from './RunPages'
import { AuditPage, SafetyPage } from './SecurityPages'
import { CostPage, HealthPage, OverviewPage } from './SummaryPages'

interface PageCase {
  name: string
  component: ComponentType
  endpoint: string
  data: unknown
  empty: unknown
  marker: string
}
const cases: PageCase[] = [
  {
    name: 'overview',
    component: OverviewPage,
    endpoint: '/admin/overview',
    data: { data: OVERVIEW },
    empty: { data: { ...OVERVIEW, failureHotspots: [], safetyEvents: [] } },
    marker: 'SYNTHETIC_FAILURE',
  },
  {
    name: 'users',
    component: UsersPage,
    endpoint: '/admin/users',
    data: {
      users: [
        {
          id: 'one',
          username: 'Synthetic person',
          email: 'person@example.test',
          role: 'user',
          isActive: true,
          mfaEnabled: true,
          createdAt: '2026-11-07T00:00:00Z',
        },
      ],
      total: 1,
    },
    empty: { users: [], total: 0 },
    marker: 'Synthetic person',
  },
  {
    name: 'tenants',
    component: TenantsPage,
    endpoint: '/admin/tenants',
    data: { tenants: [{ id: 'one', name: 'Synthetic tenant', kind: 'personal', members: 2 }] },
    empty: { tenants: [] },
    marker: 'Synthetic tenant',
  },
  {
    name: 'agent-runs',
    component: RunsPage,
    endpoint: '/admin/agent-runs',
    data: [
      {
        id: 'one',
        model: 'Synthetic model',
        status: 'failed',
        currentStep: 2,
        createdAt: '2026-11-07T00:00:00Z',
        errorCode: 'SYNTHETIC_FAILURE',
      },
    ],
    empty: [],
    marker: 'Synthetic model',
  },
  {
    name: 'approvals',
    component: ApprovalsPage,
    endpoint: '/admin/approvals',
    data: {
      approvals: [
        {
          id: 'one',
          toolName: 'Synthetic approval',
          riskLevel: 'low',
          status: 'pending',
          createdAt: '2026-11-07T00:00:00Z',
          decidedAt: null,
        },
      ],
      total: 1,
    },
    empty: { approvals: [], total: 0 },
    marker: 'Synthetic approval',
  },
  {
    name: 'tools-and-connectors',
    component: ToolsPage,
    endpoint: '/admin/tools',
    data: {
      tools: [
        {
          name: 'Synthetic tool',
          version: '1',
          riskLevel: 'low',
          sideEffect: 'read_only',
          dataRegion: null,
          enabled: true,
        },
      ],
      servers: [],
    },
    empty: { tools: [], servers: [] },
    marker: 'Synthetic tool',
  },
  {
    name: 'execution-nodes',
    component: NodesPage,
    endpoint: '/admin/nodes',
    data: {
      nodes: [
        { id: 'one', name: 'Synthetic node', status: 'online', lastSeenAt: '2026-11-07T00:00:00Z' },
      ],
    },
    empty: { nodes: [] },
    marker: 'Synthetic node',
  },
  {
    name: 'models-and-providers',
    component: ModelsPage,
    endpoint: '/admin/models',
    data: {
      configs: [
        {
          modelKey: 'model-one',
          displayName: 'Synthetic provider',
          enabled: true,
          circuitState: 'closed',
        },
      ],
      catalog: [],
    },
    empty: { configs: [], catalog: [] },
    marker: 'Synthetic provider',
  },
  {
    name: 'usage-and-cost',
    component: CostPage,
    endpoint: '/admin/usage/cost',
    data: { rows: [{ key: 'one', label: 'Synthetic usage', tokens: 20, costCny: 2 }] },
    empty: { rows: [] },
    marker: 'Synthetic usage',
  },
  {
    name: 'automations',
    component: AutomationsPage,
    endpoint: '/admin/automations',
    data: {
      automations: [
        {
          id: 'one',
          name: 'Synthetic automation',
          status: 'active',
          runs: 2,
          succeeded: 1,
          lastTriggeredAt: null,
          costCny: 0,
        },
      ],
    },
    empty: { automations: [] },
    marker: 'Synthetic automation',
  },
  {
    name: 'queues-and-dlq',
    component: QueuesPage,
    endpoint: '/admin/queues/dlq',
    data: {
      items: [
        {
          id: 'one',
          runId: 'run-one',
          errorCode: 'Synthetic dead letter',
          retryCount: 2,
          state: 'pending',
        },
      ],
    },
    empty: { items: [] },
    marker: 'Synthetic dead letter',
  },
  {
    name: 'safety-events',
    component: SafetyPage,
    endpoint: '/admin/safety-events',
    data: {
      events: [
        {
          id: 1,
          kind: 'Synthetic safety',
          severity: 'warning',
          subjectType: 'tool',
          createdAt: '2026-11-07T00:00:00Z',
        },
      ],
    },
    empty: { events: [] },
    marker: 'Synthetic safety',
  },
  {
    name: 'audit-log',
    component: AuditPage,
    endpoint: '/admin/audit-log',
    data: {
      events: [
        {
          id: 1,
          action: 'Synthetic audit',
          occurredAt: '2026-11-07T00:00:00Z',
          actorRole: 'operator',
          resourceType: 'tool',
          outcome: 'success',
        },
      ],
      total: 1,
      chainValid: true,
    },
    empty: { events: [], total: 0, chainValid: true },
    marker: 'Synthetic audit',
  },
  {
    name: 'feature-flags',
    component: FlagsPage,
    endpoint: '/admin/feature-flags',
    data: { flags: [{ key: 'Synthetic flag', description: 'Test switch', enabled: true }] },
    empty: { flags: [] },
    marker: 'Synthetic flag',
  },
  {
    name: 'system-health',
    component: HealthPage,
    endpoint: '/admin/system-health',
    data: { data: HEALTH },
    empty: { data: { ...HEALTH, workers: {} } },
    marker: 'synthetic-worker',
  },
]

function supportingHandlers(): void {
  server.use(
    http.get(`${BASE}/admin/break-glass`, () => HttpResponse.json({ requests: [], total: 0 })),
    http.get(`${BASE}/admin/queues`, () => HttpResponse.json({ data: QUEUE })),
    http.get(`${BASE}/admin/policies`, () => HttpResponse.json({ versions: [], total: 0 }))
  )
}

describe.each(cases)(
  '$name HTTP 页面',
  ({ component: Component, endpoint, data, empty, marker }) => {
    it('展示实际响应中的相关数据', async () => {
      supportingHandlers()
      server.use(
        http.get(
          `${BASE}${endpoint}`,
          () =>
            new HttpResponse(JSON.stringify(data), {
              headers: { 'Content-Type': 'application/json' },
            })
        )
      )
      renderAdmin(<Component />)
      expect((await screen.findAllByText(marker))[0]).toBeVisible()
    })
    it('展示空结果', async () => {
      supportingHandlers()
      server.use(
        http.get(
          `${BASE}${endpoint}`,
          () =>
            new HttpResponse(JSON.stringify(empty), {
              headers: { 'Content-Type': 'application/json' },
            })
        )
      )
      renderAdmin(<Component />)
      expect((await screen.findAllByText('No records yet')).length).toBeGreaterThan(0)
    })
    it('展示失败并提供可用重试', async () => {
      supportingHandlers()
      server.use(
        http.get(`${BASE}${endpoint}`, () =>
          HttpResponse.json({ detail: { code: 'INTERNAL_PRIVATE_TEXT' } }, { status: 500 })
        )
      )
      renderAdmin(<Component />)
      expect(await screen.findByRole('alert')).toHaveTextContent('The operation failed')
      expect(screen.getByRole('button', { name: 'Retry' })).toBeEnabled()
      expect(screen.queryByText('INTERNAL_PRIVATE_TEXT')).not.toBeInTheDocument()
    })
  }
)

it('用户筛选和下一页确实改变 HTTP 参数', async () => {
  const requests: string[] = []
  server.use(
    http.get(`${BASE}/admin/users`, ({ request }) => {
      const url = new URL(request.url)
      requests.push(url.search)
      return HttpResponse.json({
        users: [
          {
            id: 'u',
            username: 'Search result',
            email: 'u@example.test',
            role: 'user',
            isActive: true,
            mfaEnabled: false,
            createdAt: '2026-11-07T00:00:00Z',
          },
        ],
        total: 41,
      })
    })
  )
  renderAdmin(<UsersPage />)
  await screen.findByText('Search result')
  const user = userEvent.setup()
  await user.type(screen.getByRole('searchbox'), 'alice')
  await waitFor(() => expect(requests.some((value) => value.includes('q=alice'))).toBe(true))
  await user.click(screen.getByRole('button', { name: 'Next' }))
  await waitFor(() => expect(requests.some((value) => value.includes('offset=20'))).toBe(true))
})

it('总览窗口与唯一刷新按钮共享紧凑工具栏，选择和刷新仍请求后端', async () => {
  const windows: string[] = []
  server.use(
    http.get(`${BASE}/admin/overview`, ({ request }) => {
      windows.push(new URL(request.url).searchParams.get('hours') ?? '')
      return HttpResponse.json({ data: OVERVIEW })
    })
  )
  renderAdmin(<OverviewPage />)
  await screen.findByText('SYNTHETIC_FAILURE')
  const toolbar = screen.getByRole('group', { name: 'Time window' })
  expect(toolbar).toHaveClass('toolbar--compact')
  const select = within(toolbar).getByRole('combobox', { name: 'Time window' })
  const refresh = within(toolbar).getByRole('button', { name: 'Refresh' })
  expect(screen.getAllByRole('button', { name: 'Refresh' })).toHaveLength(1)
  const user = userEvent.setup()
  await user.selectOptions(select, '168')
  await waitFor(() => expect(windows).toContain('168'))
  await waitFor(() => expect(refresh).toBeEnabled())
  const before = windows.length
  await user.click(refresh)
  await waitFor(() => expect(windows.length).toBeGreaterThan(before))
  expect(windows[windows.length - 1]).toBe('168')
})
