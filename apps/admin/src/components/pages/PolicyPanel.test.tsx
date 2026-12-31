import { screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { expect, it } from 'vitest'

import { BASE, renderAdmin } from '../../../tests/render'
import { server } from '../../../tests/setup'
import { PolicyPanel } from './PolicyPanel'

it('策略修订保留全部已填写规则并追加版本', async () => {
  let published: unknown
  const rules = {
    allowed_tools: [],
    denied_tools: ['send_email'],
    allowed_data_regions: ['local'],
    allowed_domains: ['example.test'],
    limits: { max_steps: 8, max_duration_seconds: 60, max_concurrency: 2 },
    budgets: { max_tokens_per_run: 1000, max_cost_cny_per_run: 2 },
    retention: { conversations_days: 30, tool_log_days: 7, artifact_days: 20 },
    max_risk_without_approval: 'read',
    data_classification_ceiling: 'personal',
    trace_content_level: 'metadata',
  }
  server.use(
    http.get(`${BASE}/admin/policies`, () =>
      HttpResponse.json({
        versions: [
          {
            id: 1,
            version: 1,
            scope: 'platform',
            tenantId: null,
            userId: null,
            assistantId: null,
            rules,
            createdAt: '2026-11-07T00:00:00Z',
          },
        ],
        total: 1,
      })
    ),
    http.post(`${BASE}/admin/policies`, async ({ request }) => {
      published = await request.json()
      return HttpResponse.json({ id: 2, version: 2 })
    })
  )
  renderAdmin(<PolicyPanel />)
  const user = userEvent.setup()
  await user.click(await screen.findByText('View details'))
  expect(screen.getByText('example.test')).toBeVisible()
  await user.click(screen.getByRole('button', { name: 'Revise this version' }))
  await user.clear(screen.getByRole('spinbutton', { name: 'Maximum steps' }))
  await user.type(screen.getByRole('spinbutton', { name: 'Maximum steps' }), '4')
  await user.click(screen.getByRole('button', { name: 'Confirm action' }))
  await waitFor(() =>
    expect(published).toEqual({
      scope: 'platform',
      tenantId: null,
      userId: null,
      assistantId: null,
      rules: { ...rules, limits: { ...rules.limits, max_steps: 4 } },
    })
  )
})
