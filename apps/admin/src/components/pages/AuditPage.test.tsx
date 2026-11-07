import { screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { http, HttpResponse } from 'msw'
import { expect, it } from 'vitest'

import { BASE, renderAdmin } from '../../../tests/render'
import { server } from '../../../tests/setup'
import { AuditPage } from './SecurityPages'

it('审计事件可展开查看具体资源、操作者与已脱敏元数据', async () => {
  const filters: string[] = []
  server.use(
    http.get(`${BASE}/admin/audit-log`, ({ request }) => {
      filters.push(new URL(request.url).searchParams.get('action') ?? '')
      return HttpResponse.json({
        events: [
          {
            id: 1,
            occurredAt: '2026-11-07T00:00:00Z',
            action: 'admin.tool.update',
            actorRole: 'platform_admin',
            actorUserId: 'actor-one',
            resourceType: 'tool',
            resourceId: 'calculate',
            outcome: 'success',
            detail: { enabled: false },
            content: 'private-body-not-rendered',
            secret: 'private-secret-not-rendered',
          },
        ],
        total: 1,
        chainValid: true,
      })
    })
  )
  renderAdmin(<AuditPage />)
  const user = userEvent.setup()
  await screen.findByText('admin.tool.update')
  await user.type(screen.getByRole('textbox', { name: 'Action' }), 'admin.tool.update')
  await waitFor(() => expect(filters).toContain('admin.tool.update'))
  const disclosure = await screen.findByText('View details', { selector: 'summary' })
  expect(disclosure).toBeVisible()
  expect(screen.getByText('calculate')).not.toBeVisible()
  await user.click(disclosure)
  expect(screen.getByText('calculate')).toBeVisible()
  expect(screen.getByText('actor-one')).toBeVisible()
  expect(screen.getByText('Event metadata')).toBeVisible()
  expect(screen.getByText('enabled')).toBeVisible()
  expect(screen.getByText('false')).toBeVisible()
  expect(screen.queryByText('private-body-not-rendered')).not.toBeInTheDocument()
  expect(screen.queryByText('private-secret-not-rendered')).not.toBeInTheDocument()
  expect(screen.getByRole('button', { name: 'Next' })).toBeDisabled()
})
