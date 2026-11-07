import { expect, test } from '@playwright/test'

const email = process.env['PERMISSIONS_E2E_EMAIL']
const password = process.env['PERMISSIONS_E2E_PASSWORD']
const apiURL = process.env['NEXT_PUBLIC_API_URL'] ?? 'http://localhost:8000/api/v1'
const executablePath = process.env['PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH']

test.use({
  viewport: { width: 1440, height: 900 },
  trace: 'off',
  video: 'off',
  screenshot: 'off',
  ...(executablePath ? { launchOptions: { executablePath } } : {}),
})

test('仅有会话标记但没有本地登录信息时返回登录页', async ({ page, context, baseURL }) => {
  if (!baseURL) throw new Error('权限验收需要配置 Web baseURL')
  await context.addCookies([{ name: 'yuanai-auth', value: 'stale-marker', url: baseURL }])
  await page.goto('/agent/permissions')
  await expect(page).toHaveURL(/\/login\?from=/)
})

test('真实权限中心支持登录返回、暂停恢复、撤销和窄屏主题', async ({
  page,
  context,
  request,
  baseURL,
}, testInfo) => {
  test.skip(!email || !password, '需要无连接、未暂停的隔离真实后端合成账户')
  if (!email || !password) return
  if (!baseURL) throw new Error('真实权限验收需要配置 Web baseURL')
  test.setTimeout(120000)
  expect(['localhost', '127.0.0.1']).toContain(new URL(apiURL).hostname)
  const errors: string[] = []
  page.on('pageerror', (error) => errors.push(error.message))
  page.on('console', (message) => {
    if (message.type() === 'error')
      errors.push(`${message.text()} (${message.location().url.split('?')[0]})`)
  })
  await context.addCookies([{ name: 'NEXT_LOCALE', value: 'en', url: baseURL }])
  await page.addInitScript(() => localStorage.setItem('theme', 'dark'))
  await page.goto('/agent/permissions')
  await expect(page).toHaveURL(/\/login\?from=/)
  await page.locator('input[type="email"]').fill(email)
  await page.locator('input[type="password"]').fill(password)
  const loginResponse = page.waitForResponse(
    (response) => response.url().endsWith('/auth/login') && response.request().method() === 'POST'
  )
  await page.locator('button[type="submit"]').click()
  const login: unknown = await (await loginResponse).json()
  if (
    !login ||
    typeof login !== 'object' ||
    !('access_token' in login) ||
    typeof login.access_token !== 'string'
  )
    throw new Error('合成账户未获得正常登录凭据')
  const headers = { Authorization: `Bearer ${login.access_token}` }
  await expect(page).toHaveURL(/\/agent\/permissions$/)
  await expect(page.getByRole('heading', { name: 'Permissions overview' })).toBeVisible()
  await expect(page.locator('html')).toHaveAttribute('lang', 'en')
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark')
  const original = await request.get(`${apiURL}/me/permissions`, { headers })
  expect(original.status()).toBe(200)
  expect(await original.json()).toMatchObject({ agentPaused: false, counts: { connection: 0 } })

  const created = await request.post(`${apiURL}/tool-connections`, {
    headers,
    data: {
      kind: 'api_key',
      provider: 'permissions-e2e',
      displayName: 'Permissions test connection',
      scopes: ['read', 'write'],
    },
  })
  expect(created.status()).toBe(201)
  const connection: unknown = await created.json()
  if (
    !connection ||
    typeof connection !== 'object' ||
    !('id' in connection) ||
    typeof connection.id !== 'string'
  )
    throw new Error('未获得合成连接标识')

  try {
    await page.getByRole('button', { name: 'Refresh', exact: true }).click()
    await expect(page.getByText('Permissions test connection')).toBeVisible()
    await expect(page.getByRole('button', { name: 'Connections 1', exact: true })).toBeVisible()
    await page.getByRole('button', { name: 'Pause all agents' }).click()
    await page.getByRole('dialog').getByRole('button', { name: 'Cancel' }).click()
    await expect(page.getByRole('dialog')).toHaveCount(0)
    await page.getByRole('button', { name: 'Pause all agents' }).click()
    await page.getByRole('dialog').getByRole('button', { name: 'Confirm', exact: true }).click()
    await expect(page.getByRole('button', { name: 'Resume agents' })).toBeVisible()
    await page.reload()
    await page.getByRole('button', { name: 'Resume agents' }).click()
    await page.getByRole('dialog').getByRole('button', { name: 'Confirm', exact: true }).click()
    await expect(page.getByRole('button', { name: 'Pause all agents' })).toBeVisible()
    await page.reload()
    await expect(page.getByText('Permissions test connection')).toBeVisible()
    await page.screenshot({ path: testInfo.outputPath('web-permissions-dark.png'), fullPage: true })
    await page.setViewportSize({ width: 390, height: 844 })
    await expect.poll(() => page.evaluate(() => document.documentElement.scrollWidth)).toBe(390)
    await page.screenshot({
      path: testInfo.outputPath('web-permissions-mobile.png'),
      fullPage: true,
    })
    await page.setViewportSize({ width: 1440, height: 900 })
    await page.getByRole('button', { name: 'Revoke all connections' }).click()
    await page.getByRole('dialog').getByRole('button', { name: 'Confirm', exact: true }).click()
    await expect(page.getByText('Permissions test connection')).toHaveCount(0)
    await expect(page.getByRole('button', { name: 'Revoke all connections' })).toBeDisabled()
    await expect(page.getByRole('heading', { name: 'Permissions overview' })).toBeFocused()
    await expect(page.getByRole('status')).toHaveText('Revoked 1 authorization.')
    expect(errors).toEqual([])
  } finally {
    // 只清理本用例创建的连接，并恢复已确认原本未暂停的合成账户。
    const resumed = await request.post(`${apiURL}/me/agent-pause`, {
      headers,
      data: { paused: false },
    })
    const removal = await request.delete(`${apiURL}/tool-connections/${connection.id}`, { headers })
    expect(resumed.status()).toBe(200)
    expect(removal.status()).toBe(204)
  }
})
