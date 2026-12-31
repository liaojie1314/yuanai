import { screen } from '@testing-library/react'
import { http, HttpResponse } from 'msw'
import { expect, it } from 'vitest'

import { OVERVIEW } from '../../tests/fixtures'
import { BASE, renderAdmin } from '../../tests/render'
import { server } from '../../tests/setup'
import { CostPage, OverviewPage } from './pages/SummaryPages'

it('真实聚合响应决定运行环图与失败条形图的比例和英文标签', async () => {
  server.use(
    http.get(`${BASE}/admin/overview`, () =>
      HttpResponse.json({
        data: {
          ...OVERVIEW,
          runs: { total: 5, succeeded: 3, failed: 1, successRate: 0.75 },
          failureHotspots: [
            { code: 'TIMEOUT', count: 4 },
            { code: 'UNAVAILABLE', count: 2 },
          ],
        },
      })
    )
  )
  renderAdmin(<OverviewPage />)
  expect(await screen.findByRole('img', { name: 'Run outcomes: 5 total' })).toBeVisible()
  expect(screen.getByLabelText('Succeeded: 3')).toHaveAttribute('stroke-dasharray', '60 40')
  expect(screen.getByLabelText('Failed: 1')).toHaveAttribute('stroke-dasharray', '20 80')
  expect(screen.getByLabelText('Other states: 1')).toHaveAttribute('stroke-dashoffset', '-80')
  const timeout = screen.getByRole('meter', { name: 'TIMEOUT' })
  const unavailable = screen.getByRole('meter', { name: 'UNAVAILABLE' })
  expect(timeout).toHaveAttribute('aria-valuenow', '4')
  expect(unavailable).toHaveAttribute('aria-valuenow', '2')
  expect(timeout.firstElementChild).toHaveStyle({ width: '100%' })
  expect(unavailable.firstElementChild).toHaveStyle({ width: '50%' })
})

it('费用图从已结算费用响应取值，同时保留完整可读表格', async () => {
  server.use(
    http.get(`${BASE}/admin/usage/cost`, () =>
      HttpResponse.json({
        rows: [
          { key: 'alpha', label: 'Alpha', tokens: 40, costCny: 4 },
          { key: 'beta', label: 'Beta', tokens: 20, costCny: 2 },
        ],
      })
    )
  )
  renderAdmin(<CostPage />)
  const alpha = await screen.findByRole('meter', { name: 'Alpha' })
  const beta = screen.getByRole('meter', { name: 'Beta' })
  expect(alpha).toHaveAttribute('aria-valuenow', '4')
  expect(beta).toHaveAttribute('aria-valuemax', '4')
  expect(beta.firstElementChild).toHaveStyle({ width: '50%' })
  expect(screen.getByRole('table', { name: 'Usage & cost' })).toBeVisible()
  expect(
    screen.getByText(
      'Costs are recorded model estimates; unsettled reservations are shown separately.'
    )
  ).toBeVisible()
})

it('仅有预留且没有运行时不制造结果分布', async () => {
  server.use(
    http.get(`${BASE}/admin/overview`, () =>
      HttpResponse.json({
        data: {
          ...OVERVIEW,
          runs: { total: 0, succeeded: 0, failed: 0, successRate: null },
          reservedCostCny: 20,
          estimatedCostCny: 0,
          failureHotspots: [],
        },
      })
    )
  )
  renderAdmin(<OverviewPage />)
  expect(await screen.findByText('No runs in this window')).toBeVisible()
  expect(screen.queryByRole('img')).not.toBeInTheDocument()
  expect(screen.queryByRole('meter')).not.toBeInTheDocument()
  expect(screen.getByText('Unsettled reservations')).toBeVisible()
})

it('零费用没有虚构比例，真实零值仍可在表格读取', async () => {
  server.use(
    http.get(`${BASE}/admin/usage/cost`, () =>
      HttpResponse.json({ rows: [{ key: 'free', label: 'Free model', tokens: 10, costCny: 0 }] })
    )
  )
  renderAdmin(<CostPage />)
  expect(await screen.findByText('No settled model cost in this window')).toBeVisible()
  expect(screen.queryByRole('meter')).not.toBeInTheDocument()
  expect(screen.getByRole('table', { name: 'Usage & cost' })).toHaveTextContent('Free model')
})

it('服务不可用时呈现错误而不是空白的零值图表', async () => {
  server.use(http.get(`${BASE}/admin/overview`, () => new HttpResponse(null, { status: 503 })))
  renderAdmin(<OverviewPage />)
  expect(await screen.findByRole('alert')).toBeVisible()
  expect(screen.queryByRole('img')).not.toBeInTheDocument()
  expect(screen.queryByRole('meter')).not.toBeInTheDocument()
})
