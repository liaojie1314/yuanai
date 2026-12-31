import { createHmac } from 'node:crypto'

import { expect, test } from '@playwright/test'

const email = process.env['ADMIN_E2E_EMAIL']
const password = process.env['ADMIN_E2E_PASSWORD']
const secret = process.env['ADMIN_E2E_TOTP_SECRET']

function totp(key: string): string {
  const alphabet = 'ABCDEFGHIJKLMNOPQRSTUVWXYZ234567'
  const bits = [...key.toUpperCase().replace(/=+$/, '')]
    .map((character) => alphabet.indexOf(character).toString(2).padStart(5, '0'))
    .join('')
  const bytes = Buffer.from(
    Array.from({ length: Math.floor(bits.length / 8) }, (_, index) =>
      Number.parseInt(bits.slice(index * 8, index * 8 + 8), 2)
    )
  )
  const counter = Buffer.alloc(8)
  counter.writeBigUInt64BE(BigInt(Math.floor(Date.now() / 30000)))
  const digest = createHmac('sha1', bytes).update(counter).digest()
  const offset = (digest[digest.length - 1] ?? 0) & 15
  return ((digest.readUInt32BE(offset) & 0x7fffffff) % 1000000).toString().padStart(6, '0')
}

test('真实后端独立登录、十五页导航、主题与退出', async ({ page }, testInfo) => {
  test.skip(!email || !password || !secret, '需要隔离真实后端与已绑定 MFA 的合成平台管理员')
  if (!email || !password || !secret) return
  test.setTimeout(180000)
  const errors: string[] = []
  page.on('pageerror', (error) => errors.push(error.message))
  page.on('console', (message) => {
    if (message.type() === 'error') errors.push(message.text())
  })
  await page.addInitScript(() => {
    if (!localStorage.getItem('yuanai-admin-locale'))
      localStorage.setItem('yuanai-admin-locale', 'en')
  })
  await page.goto('/login')
  await page.getByRole('textbox', { name: 'Email' }).fill(email)
  await page.getByLabel('Password', { exact: true }).fill(password)
  await page.getByRole('button', { name: 'Sign in', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Two-step verification' })).toBeVisible()
  // 使用下一时间片，避免与其他已授权验收共享同一防重放 TOTP。
  await page.waitForTimeout(31000 - (Date.now() % 30000))
  await page.getByRole('textbox', { name: 'Authenticator or recovery code' }).fill(totp(secret))
  await page.getByRole('button', { name: 'Verify and sign in' }).click()
  await expect(page).toHaveURL(/\/overview$/)
  const titles = [
    'Overview',
    'Users',
    'Tenants',
    'Agent runs',
    'Approvals',
    'Tools & connectors',
    'Execution nodes',
    'Models & providers',
    'Usage & cost',
    'Automations',
    'Queues & dead letters',
    'Safety events',
    'Audit log',
    'Feature flags',
    'System health',
  ]
  for (const title of titles) {
    await page.getByRole('link', { name: title, exact: true }).click()
    await expect(page.getByRole('heading', { level: 1, name: title, exact: true })).toBeVisible()
    await expect(page.getByText('Loading…', { exact: true })).toHaveCount(0)
    await expect(page.getByText('The operation failed. Please try again.')).toHaveCount(0)
  }
  await page.getByRole('link', { name: 'Overview', exact: true }).click()
  await expect(page.getByRole('figure', { name: 'Run outcomes', exact: true })).toBeVisible()
  await expect(page.getByRole('figure', { name: 'Failure hotspots', exact: true })).toBeVisible()
  await page.getByRole('button', { name: 'Language' }).click()
  await page.getByRole('menuitemradio', { name: '简体中文' }).click()
  await expect(page.getByRole('heading', { level: 1, name: '总览', exact: true })).toBeVisible()
  await page.reload()
  await expect(page.getByRole('heading', { level: 1, name: '总览', exact: true })).toBeVisible()
  await page.getByRole('button', { name: '语言' }).click()
  await page.getByRole('menuitemradio', { name: 'English' }).click()
  await expect(page.getByRole('heading', { level: 1, name: 'Overview', exact: true })).toBeVisible()
  await page.getByRole('button', { name: 'Appearance' }).click()
  await page.getByRole('menuitemradio', { name: 'Dark theme' }).click()
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark')
  await page.reload()
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark')
  await expect(page.getByRole('figure', { name: 'Run outcomes', exact: true })).toBeVisible()
  await page.screenshot({ path: testInfo.outputPath('admin-overview-dark.png'), fullPage: true })
  expect(errors).toEqual([])
  await page.getByRole('button', { name: 'Sign out' }).click()
  await expect(page).toHaveURL(/\/login$/)
  await page.goto('/users')
  await expect(page).toHaveURL(/\/login$/)
})
