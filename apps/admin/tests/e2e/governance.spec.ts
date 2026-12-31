import { createHmac } from 'node:crypto'

import { expect, test } from '@playwright/test'

const email = process.env['ADMIN_E2E_EMAIL']
const password = process.env['ADMIN_E2E_PASSWORD']
const secret = process.env['ADMIN_E2E_TOTP_SECRET']
const apiURL = process.env['NEXT_PUBLIC_API_URL'] ?? 'http://127.0.0.1:8000/api/v1'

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

test('真实后台 kill switch 停用工具后审计页可见且审计链有效', async ({
  page,
  request,
}, testInfo) => {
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
  await page.waitForTimeout(31000 - (Date.now() % 30000))
  await page.getByRole('textbox', { name: 'Authenticator or recovery code' }).fill(totp(secret))
  await page.getByRole('button', { name: 'Verify and sign in' }).click()
  await expect(page).toHaveURL(/\/overview$/)

  const stored = await page.evaluate(() => localStorage.getItem('yuanai-auth'))
  if (!stored) throw new Error('管理员登录后没有持久化认证状态')
  const parsed = JSON.parse(stored) as { state?: { accessToken?: string } }
  const token = parsed.state?.accessToken
  if (!token) throw new Error('管理员登录后没有 access token')
  const headers = { Authorization: `Bearer ${token}` }
  const toolURL = `${apiURL}/admin/tools/calculate`

  try {
    const reset = await request.patch(toolURL, { headers, data: { enabled: true } })
    expect(reset.status()).toBe(204)
    await page.getByRole('link', { name: 'Tools & connectors', exact: true }).click()
    await expect(page.getByRole('heading', { level: 1, name: 'Tools & connectors' })).toBeVisible()
    const row = page.getByRole('row', { name: /calculate/ })
    await expect(row).toBeVisible()
    await row.getByRole('button', { name: 'Disable', exact: true }).click()
    await page.getByRole('dialog').getByRole('button', { name: 'Confirm action' }).click()
    await expect(row.getByText('Disabled', { exact: true })).toBeVisible()

    await page.getByRole('link', { name: 'Audit log', exact: true }).click()
    await expect(page.getByRole('heading', { level: 1, name: 'Audit log' })).toBeVisible()
    await expect(page.getByRole('status')).toContainText('Audit chain valid')
    await page.getByLabel('Action').fill('admin.tool.update')
    const auditRow = page.getByRole('row', { name: /admin\.tool\.update/ }).first()
    await expect(auditRow).toBeVisible()
    await auditRow.getByText('View details', { exact: true }).click()
    await expect(auditRow).toContainText('calculate')
    await page.screenshot({
      path: testInfo.outputPath('admin-governance-audit.png'),
      fullPage: true,
    })
    expect(errors).toEqual([])
  } finally {
    const restored = await request.patch(toolURL, { headers, data: { enabled: true } })
    expect(restored.status()).toBe(204)
  }
})
