import { readFileSync, readdirSync } from 'node:fs'
import { resolve } from 'node:path'
import { screen, waitFor } from '@testing-library/react'
import userEvent from '@testing-library/user-event'
import { useAuthStore } from '@yuanai/core/stores'
import { http, HttpResponse } from 'msw'
import { expect, it, vi } from 'vitest'

import { DIAGNOSTIC } from '../../tests/fixtures'
import { BASE, renderAdmin } from '../../tests/render'
import { server } from '../../tests/setup'
import en from '../i18n/en.json'
import zh from '../i18n/zh-CN.json'
import { ADMIN_NAV } from '../lib/navigation'
import { AdminShell } from './AdminShell'
import { DiagnosticPanel } from './pages/RunPages'
import { Providers } from './Providers'
import { DisplayControls } from './Controls'

const { pathname, replace } = vi.hoisted(() => ({
  pathname: { value: '/overview' },
  replace: vi.fn(),
}))
vi.mock('next/navigation', () => ({
  usePathname: () => pathname.value,
  useRouter: () => ({ replace }),
}))

it('十五个页面与导航双向对应，中英文键一致且状态色使用 token', () => {
  const routes = readdirSync(resolve('src/app/(admin)'), { withFileTypes: true })
    .filter((entry) => entry.isDirectory())
    .map((entry) => entry.name)
    .sort()
  expect(routes).toEqual(ADMIN_NAV.map((entry) => entry.slug).sort())
  expect(routes).toHaveLength(15)
  function keys(value: unknown, prefix = ''): string[] {
    if (typeof value !== 'object' || value === null) return [prefix]
    return Object.entries(value)
      .flatMap(([key, child]) => keys(child, `${prefix}.${key}`))
      .sort()
  }
  expect(keys(en)).toEqual(keys(zh))
  const css = readFileSync(resolve('src/app/globals.css'), 'utf8')
  expect(css).toMatch(/\.status\.success\s*\{[^}]*var\(--color-success\)/)
  expect(css).toContain('var(--color-error)')
  expect(css).toContain('::-webkit-scrollbar-button')
  expect(css).toContain('width: 6px')
  expect(css).toContain('var(--admin-scroll-thumb)')
  expect(css).toContain('.display-menu-panel')
  expect(css).toContain('.toolbar--compact')
  expect(css).not.toMatch(/#[0-9a-f]{3,8}\b/i)
})

it('support 导航只展示可读页面，直接深链不得渲染页面内容', async () => {
  pathname.value = '/users'
  renderAdmin(
    <AdminShell>
      <p>private-user-directory</p>
    </AdminShell>,
    'en',
    ['admin.runs:read']
  )
  expect(
    await screen.findByRole('heading', { name: 'This account cannot access this page' })
  ).toBeVisible()
  expect(screen.queryByText('private-user-directory')).not.toBeInTheDocument()
  expect(screen.queryByRole('link', { name: 'Users' })).not.toBeInTheDocument()
  expect(screen.getByRole('link', { name: 'Agent runs' })).toBeVisible()
  pathname.value = '/overview'
})

it('诊断到期隐藏正文并清除敏感缓存', async () => {
  const expiresAt = new Date(Date.now() + 600).toISOString()
  server.use(
    http.get(`${BASE}/admin/agent-runs/run-1/diagnostic`, () =>
      HttpResponse.json({ ...DIAGNOSTIC, contentExpiresAt: expiresAt })
    )
  )
  const { client } = renderAdmin(<DiagnosticPanel runId="run-1" onClose={() => {}} />)
  expect(await screen.findByText('authorized-content')).toBeVisible()
  await waitFor(() => expect(screen.queryByText('authorized-content')).not.toBeInTheDocument(), {
    timeout: 2000,
  })
  expect(
    JSON.stringify(client.getQueriesData({ queryKey: ['admin', 'diagnostic'] }))
  ).not.toContain('authorized-content')
  expect(screen.getByText('Content access expired. Raw content is hidden.')).toBeVisible()
})

it('退出清除整个后台缓存且不保留认证状态', async () => {
  server.use(http.post(`${BASE}/auth/logout`, () => new HttpResponse(null, { status: 204 })))
  pathname.value = '/overview'
  const { client } = renderAdmin(
    <AdminShell>
      <p>Overview data</p>
    </AdminShell>
  )
  client.setQueryData(['admin', 'sensitive'], 'PRIVATE-CONTENT')
  await screen.findByText('Overview data')
  expect(screen.getByText('元AI')).toBeVisible()
  expect(screen.getByText('元')).toBeVisible()
  expect(screen.queryByText('YuanAI')).not.toBeInTheDocument()
  await userEvent.setup().click(screen.getByRole('button', { name: 'Sign out' }))
  await waitFor(() => expect(useAuthStore.getState().accessToken).toBeNull())
  expect(client.getQueryData(['admin', 'sensitive'])).toBeUndefined()
  expect(replace).toHaveBeenCalledWith('/login')
})

it('主题与语言控件使用后台自己的持久化键', async () => {
  renderAdmin(
    <Providers>
      <DisplayControls />
    </Providers>
  )
  const user = userEvent.setup()
  await user.click(await screen.findByRole('button', { name: '语言' }))
  await user.click(screen.getByRole('menuitemradio', { name: 'English' }))
  expect(localStorage.getItem('yuanai-admin-locale')).toBe('en')
  await user.click(screen.getByRole('button', { name: 'Appearance' }))
  await user.click(screen.getByRole('menuitemradio', { name: 'Dark theme' }))
  expect(document.documentElement.dataset.theme).toBe('dark')
  expect(localStorage.getItem('yuanai-admin-theme')).toBe('dark')
})

it('已过期响应即使被重新请求也不会将正文写入缓存', async () => {
  server.use(
    http.get(`${BASE}/admin/agent-runs/run-1/diagnostic`, () =>
      HttpResponse.json({ ...DIAGNOSTIC, contentExpiresAt: '2020-01-01T00:00:00Z' })
    )
  )
  const { client } = renderAdmin(<DiagnosticPanel runId="run-1" onClose={() => {}} />)
  await screen.findByText('safe-hash')
  expect(screen.queryByText('authorized-content')).not.toBeInTheDocument()
  await client.invalidateQueries({ queryKey: ['admin', 'diagnostic'] })
  expect(
    JSON.stringify(client.getQueriesData({ queryKey: ['admin', 'diagnostic'] }))
  ).not.toContain('authorized-content')
})

it('选中导航、菜单与同类强调文字在两种主题均达到正文对比度', () => {
  const css = readFileSync(resolve('src/app/globals.css'), 'utf8')
  const shared = readFileSync(resolve('../../packages/ui/src/styles/tokens.css'), 'utf8')
  function colors(block: string): Record<string, string> {
    return Object.fromEntries(
      [...block.matchAll(/(--[\w-]+):\s*(#[\da-fA-F]{6})/g)].map((match) => [match[1], match[2]])
    )
  }
  const light = colors(shared.match(/:root\s*\{([^}]*)\}/)?.[1] ?? '')
  const dark = {
    ...light,
    ...colors(shared.match(/\[data-theme='dark'\]\s*\{([^}]*)\}/)?.[1] ?? ''),
  }
  expect(css.match(/:root\s*\{([^}]*)\}/)?.[1]).toContain('--admin-accent-text: var(--brand-hover)')
  expect(css.match(/\[data-theme='dark'\]\s*\{([^}]*)\}/)?.[1]).toContain(
    '--admin-accent-text: var(--brand-to)'
  )
  for (const selector of [
    ".sidebar nav a[aria-current='page']",
    '.account-avatar',
    ".display-menu-panel button[aria-checked='true']",
    '.table-scroll summary',
  ]) {
    const position = css.indexOf(selector)
    expect(position).toBeGreaterThanOrEqual(0)
    expect(css.slice(position).split('}')[0]).toContain('color: var(--admin-accent-text)')
  }
  function luminance(hex: string | undefined): number {
    if (!hex) throw new Error('Missing shared theme token')
    const linear = [1, 3, 5].map((start) => {
      const value = Number.parseInt(hex.slice(start, start + 2), 16) / 255
      return value <= 0.04045 ? value / 12.92 : ((value + 0.055) / 1.055) ** 2.4
    })
    return (linear[0] ?? 0) * 0.2126 + (linear[1] ?? 0) * 0.7152 + (linear[2] ?? 0) * 0.0722
  }
  for (const [tokens, foreground] of [
    [light, '--brand-hover'],
    [dark, '--brand-to'],
  ] as const) {
    for (const background of ['--bg-elevated', '--bg-surface']) {
      const a = luminance(tokens[foreground])
      const b = luminance(tokens[background])
      expect((Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05)).toBeGreaterThanOrEqual(4.5)
    }
  }
})
