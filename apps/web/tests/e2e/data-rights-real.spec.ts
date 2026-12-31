import { readFile } from 'node:fs/promises'
import { expect, test } from '@playwright/test'
import { loginRealUser } from './real-auth'

const email = process.env['DATA_E2E_EMAIL']
const password = process.env['DATA_E2E_PASSWORD']
const deleteEmail = process.env['DATA_DELETE_E2E_EMAIL']
const deletePassword = process.env['DATA_DELETE_E2E_PASSWORD']
const expiredConversation = process.env['DATA_E2E_EXPIRED_CONVERSATION']
const apiURL = process.env['NEXT_PUBLIC_API_URL'] ?? 'http://localhost:8000/api/v1'
const executablePath = process.env['PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH']

test.use({
  viewport: { width: 1440, height: 900 },
  trace: 'off',
  video: 'off',
  screenshot: 'off',
  ...(executablePath ? { launchOptions: { executablePath } } : {}),
})

function id(value: unknown): string {
  if (!value || typeof value !== 'object' || !('id' in value) || typeof value.id !== 'string')
    throw new Error('数据任务响应缺少标识')
  return value.id
}

test('真实数据导出、保留清理、删除与离线设备状态，支持双语主题和窄屏', async ({
  page,
  context,
  request,
  baseURL,
}) => {
  test.skip(!email || !password || !expiredConversation, '需要隔离数据库中的专属合成账户与过期会话')
  if (!email || !password || !expiredConversation || !baseURL) return
  test.setTimeout(180000)
  expect(['localhost', '127.0.0.1']).toContain(new URL(apiURL).hostname)
  const errors: string[] = []
  page.on('pageerror', (error) => errors.push(error.message))
  page.on('console', (message) => {
    if (message.type() === 'error') errors.push(message.text())
  })
  await context.addCookies([{ name: 'NEXT_LOCALE', value: 'en', url: baseURL }])
  const token = await loginRealUser(page, email, password, '/agent/data')
  const headers = { Authorization: `Bearer ${token}` }
  await expect(
    page.getByRole('heading', { level: 1, name: 'Data export and deletion' })
  ).toBeVisible()
  const retention = page.getByRole('form', { name: 'Data retention' })
  await retention.getByLabel('Conversations', { exact: true }).fill('1')
  await retention.getByLabel('Browser screenshots').fill('3')
  await retention.getByLabel('Tool logs').fill('14')
  await retention.getByLabel('Artifacts').fill('30')
  await retention.getByRole('button', { name: 'Save retention' }).click()
  await expect(
    page.getByText('Retention saved. Periodic cleanup will apply it automatically.')
  ).toBeVisible()
  await expect
    .poll(
      async () => {
        const result: unknown = await (
          await request.get(`${apiURL}/chat/conversations`, { headers })
        ).json()
        return JSON.stringify(result).includes(expiredConversation)
      },
      { timeout: 75000 }
    )
    .toBe(false)
  expect(await (await request.get(`${apiURL}/me/retention`, { headers })).json()).toMatchObject({
    conversationsDays: 1,
    screenshotDays: 3,
    toolLogDays: 14,
    artifactDays: 30,
  })
  await page.reload()
  await expect(retention.getByLabel('Conversations', { exact: true })).toHaveValue('1')
  const exported = page.waitForResponse(
    (response) =>
      response.url().endsWith('/me/data/export') && response.request().method() === 'POST'
  )
  await page.getByRole('button', { name: 'Create export' }).click()
  expect((await exported).status()).toBe(202)
  await expect(page.getByRole('button', { name: 'Download JSON' })).toBeVisible({ timeout: 20000 })
  const download = page.waitForEvent('download')
  await page.getByRole('button', { name: 'Download JSON' }).click()
  const path = await (await download).path()
  if (!path) throw new Error('导出下载未生成文件')
  const payload: unknown = JSON.parse(await readFile(path, 'utf8'))
  expect(payload).toHaveProperty('conversations')
  expect(payload).toHaveProperty('runs')
  expect(payload).toHaveProperty('memories')
  expect(payload).toHaveProperty('knowledge')
  expect(payload).toHaveProperty('skills')
  expect(payload).toHaveProperty('automations')
  expect(payload).toHaveProperty('audit')
  expect(payload).toHaveProperty('local_bodies_included', false)
  expect(JSON.stringify(payload)).not.toContain('mfa_secret_ref')
  expect(JSON.stringify(payload)).not.toContain('trace_context')
  await page.getByLabel('Data to delete').selectOption('conversations')
  await page.getByRole('button', { name: 'Delete selected data' }).click()
  const removed = page.waitForResponse(
    (response) =>
      response.url().endsWith('/me/data/delete') && response.request().method() === 'POST'
  )
  await page.getByRole('dialog').getByRole('button', { name: 'Confirm', exact: true }).click()
  const removeJob = id(await (await removed).json())
  await expect
    .poll(
      async () =>
        (await (await request.get(`${apiURL}/me/data/jobs/${removeJob}`, { headers })).json())
          .status
    )
    .toBe('completed')
  expect(
    await (await request.get(`${apiURL}/chat/conversations`, { headers })).json()
  ).toMatchObject({ conversations: [] })
  await page.getByLabel('Data to delete').selectOption('memories')
  await page.getByRole('button', { name: 'Delete selected data' }).click()
  const offlineJob = page.waitForResponse(
    (response) =>
      response.url().endsWith('/me/data/delete') && response.request().method() === 'POST'
  )
  await page.getByRole('dialog').getByRole('button', { name: 'Confirm', exact: true }).click()
  const offlineId = id(await (await offlineJob).json())
  await expect
    .poll(
      async () =>
        (await (await request.get(`${apiURL}/me/data/jobs/${offlineId}`, { headers })).json())
          .status
    )
    .toBe('failed')
  await page.reload()
  await expect(page.getByRole('alert')).toBeVisible()
  await context.addCookies([{ name: 'NEXT_LOCALE', value: 'zh-CN', url: baseURL }])
  await page.evaluate(() => localStorage.setItem('theme', 'light'))
  await page.reload()
  await expect(page.getByRole('heading', { level: 1, name: '数据导出与删除' })).toBeVisible()
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'light')
  await expect(page.getByRole('button', { name: '保存保留期限' })).toBeVisible()
  await expect(page.getByRole('progressbar').first()).toBeVisible()
  await page.screenshot({ path: test.info().outputPath('web-data-center.png'), fullPage: true })
  await page.getByRole('link', { name: '设备与本机数据' }).click()
  await expect(page.getByText('Synthetic offline workstation')).toBeVisible()
  await expect(page.getByRole('button', { name: '清除本机记忆' })).toBeDisabled()
  await expect(page.getByText('保存 1 条本机记忆')).toBeVisible()
  await page.screenshot({ path: test.info().outputPath('web-devices-center.png'), fullPage: true })
  await context.addCookies([{ name: 'NEXT_LOCALE', value: 'en', url: baseURL }])
  await page.evaluate(() => localStorage.setItem('theme', 'dark'))
  await page.reload()
  await page.setViewportSize({ width: 390, height: 844 })
  await expect(
    page.getByRole('heading', { level: 1, name: 'Devices and local data' })
  ).toBeVisible()
  await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark')
  await expect(page.getByText('Synthetic offline workstation')).toBeVisible()
  await expect(page.getByRole('progressbar').first()).toBeVisible()
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(
    true
  )
  await page.screenshot({
    path: test.info().outputPath('web-devices-center-dark-mobile.png'),
    fullPage: true,
  })
  await page.getByRole('link', { name: 'Data export and deletion' }).click()
  await expect(page.getByRole('form', { name: 'Data retention' })).toBeVisible()
  await expect(page.getByRole('progressbar').first()).toBeVisible()
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(
    true
  )
  await page.screenshot({
    path: test.info().outputPath('web-data-center-dark-mobile.png'),
    fullPage: true,
  })
  expect(errors).toEqual([])
})

test('真实账户删除在登录失效后仍能读取完成回执', async ({ page, context, request, baseURL }) => {
  test.skip(!deleteEmail || !deletePassword, '需要可销毁的专属合成账户')
  if (!deleteEmail || !deletePassword || !baseURL) return
  test.setTimeout(120000)
  expect(['localhost', '127.0.0.1']).toContain(new URL(apiURL).hostname)
  const errors: string[] = []
  page.on('pageerror', (error) => errors.push(error.message))
  await context.addCookies([{ name: 'NEXT_LOCALE', value: 'en', url: baseURL }])
  const token = await loginRealUser(page, deleteEmail, deletePassword, '/agent/data')
  await page.getByLabel('Data to delete').selectOption('all_account')
  await page.getByRole('button', { name: 'Delete selected data' }).click()
  await page.getByRole('dialog').getByRole('button', { name: 'Confirm', exact: true }).click()
  await expect(page.getByRole('heading', { name: 'Account deletion progress' })).toBeVisible()
  await expect(page.getByText('Completed', { exact: true })).toBeVisible({ timeout: 30000 })
  await page.reload()
  await expect(page.getByText('Completed', { exact: true })).toBeVisible()
  expect(
    (
      await request.get(`${apiURL}/auth/me`, { headers: { Authorization: `Bearer ${token}` } })
    ).status()
  ).toBe(401)
  await page.screenshot({
    path: test.info().outputPath('web-account-deletion-receipt.png'),
    fullPage: true,
  })
  await page.getByRole('button', { name: 'Return to sign-in' }).click()
  await expect(page).toHaveURL(/\/login$/)
  expect(errors).toEqual([])
})
