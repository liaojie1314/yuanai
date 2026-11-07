import { expect, test } from '@playwright/test'
import { loginRealUser } from './real-auth'

const email = process.env['USAGE_E2E_EMAIL']
const password = process.env['USAGE_E2E_PASSWORD']
const apiURL = process.env['NEXT_PUBLIC_API_URL'] ?? 'http://localhost:8000/api/v1'
const executablePath = process.env['PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH']

test.use({
  viewport: { width: 1440, height: 900 },
  trace: 'off',
  video: 'off',
  screenshot: 'off',
  ...(executablePath ? { launchOptions: { executablePath } } : {}),
})

function resourceId(value: unknown): string {
  if (!value || typeof value !== 'object' || !('id' in value) || typeof value.id !== 'string') {
    throw new Error('验收响应缺少资源标识')
  }
  return value.id
}

test('真实预算保存、清空和自动化独立上限在刷新后保持，支持双语主题与窄屏', async ({
  page,
  context,
  request,
  baseURL,
}) => {
  test.skip(!email || !password, '需要本地隔离后端的合成用户')
  if (!email || !password || !baseURL) return
  test.setTimeout(120000)
  expect(['localhost', '127.0.0.1']).toContain(new URL(apiURL).hostname)
  const errors: string[] = []
  page.on('pageerror', (error) => errors.push(error.message))
  page.on('console', (message) => {
    if (message.type() === 'error') errors.push(message.text())
  })
  await context.addCookies([{ name: 'NEXT_LOCALE', value: 'en', url: baseURL }])
  const token = await loginRealUser(page, email, password, '/agent/usage')
  const headers = { Authorization: `Bearer ${token}` }
  await expect(page).toHaveURL(/\/agent\/usage$/)
  await expect(page.getByRole('heading', { name: 'Usage and budgets' })).toBeVisible()
  const original = await request.get(`${apiURL}/me/budgets`, { headers })
  expect(original.status()).toBe(200)
  const originalBudget: unknown = await original.json()
  let automationId: string | null = null
  try {
    const listed = await request.get(`${apiURL}/agent/assistants`, { headers })
    expect(listed.status()).toBe(200)
    const assistants: unknown = await listed.json()
    if (!Array.isArray(assistants) || !assistants[0]) throw new Error('合成账户没有默认助理')
    const created = await request.post(`${apiURL}/automations`, {
      headers,
      data: {
        assistantId: resourceId(assistants[0]),
        name: 'Usage budget check',
        goal: 'Synthetic budget acceptance only',
        timezone: 'UTC',
        trigger: {
          triggerType: 'once',
          scheduledAt: new Date(Date.now() + 86400000).toISOString(),
        },
      },
    })
    expect(created.status()).toBe(201)
    automationId = resourceId(await created.json())
    expect(
      (
        await request.patch(`${apiURL}/automations/${automationId}`, {
          headers,
          data: { status: 'paused' },
        })
      ).status()
    ).toBe(200)
    await page.reload()
    const personal = page.getByRole('form', { name: 'Personal limits' })
    await personal.getByLabel('Monthly cost limit (CNY)').fill('10.5678')
    await personal.getByLabel('Daily cost limit (CNY)').fill('1.2345')
    await personal.getByLabel('Monthly token limit').fill('0')
    await personal.getByLabel('Warn at (%)').fill('75')
    await personal.getByRole('button', { name: 'Save personal limits' }).click()
    await expect(page.getByText('Personal limits saved.', { exact: true })).toBeVisible()
    const saved = await request.get(`${apiURL}/me/budgets`, { headers })
    expect(await saved.json()).toEqual({
      monthlyTokenLimit: 0,
      monthlyCostCnyLimit: '10.5678',
      dailyCostCnyLimit: '1.2345',
      softWarnPercent: 75,
    })
    await page.reload()
    await expect(personal.getByLabel('Monthly token limit')).toHaveValue('0')
    await expect(personal.getByLabel('Daily cost limit (CNY)')).toHaveValue('1.2345')

    const today = page.waitForResponse(
      (response) =>
        new URL(response.url()).pathname.endsWith('/me/usage') &&
        new URL(response.url()).searchParams.get('period') === 'today'
    )
    await page.getByRole('button', { name: 'Today', exact: true }).click()
    expect((await today).status()).toBe(200)
    await page.getByRole('button', { name: 'Assistant', exact: true }).click()
    await expect(page.getByRole('button', { name: 'Assistant', exact: true })).toHaveAttribute(
      'aria-pressed',
      'true'
    )

    await page.getByLabel('Choose an automation').selectOption(automationId)
    const automated = page.getByRole('form', { name: 'Automation limits' })
    await automated.getByLabel('Per-run limit (CNY)').fill('0')
    await automated.getByLabel('Automation daily limit (CNY)').fill('2.3456')
    await automated.getByLabel('Automation monthly limit (CNY)').fill('20.4567')
    await automated.getByRole('button', { name: 'Save automation limits' }).click()
    await expect(page.getByText('Automation limits saved.', { exact: true })).toBeVisible()
    const automation = await request.get(`${apiURL}/automations/${automationId}`, { headers })
    expect(await automation.json()).toMatchObject({
      budgetPerRunCny: '0.0000',
      budgetDailyCny: '2.3456',
      budgetMonthlyCny: '20.4567',
      status: 'paused',
      goal: 'Synthetic budget acceptance only',
    })
    await page.reload()
    await page.getByLabel('Choose an automation').selectOption(automationId)
    await expect(automated.getByLabel('Per-run limit (CNY)')).toHaveValue('0.0000')
    await automated.getByLabel('Per-run limit (CNY)').fill('')
    await automated.getByRole('button', { name: 'Save automation limits' }).click()
    await expect(page.getByText('Automation limits saved.', { exact: true })).toBeVisible()
    expect(
      await (await request.get(`${apiURL}/automations/${automationId}`, { headers })).json()
    ).toMatchObject({ budgetPerRunCny: null, budgetMonthlyCny: '20.4567' })

    for (const label of [
      'Monthly token limit',
      'Monthly cost limit (CNY)',
      'Daily cost limit (CNY)',
    ]) {
      await personal.getByLabel(label).fill('')
    }
    await personal.getByRole('button', { name: 'Save personal limits' }).click()
    await expect(page.getByText('Personal limits saved.', { exact: true })).toBeVisible()
    expect(await (await request.get(`${apiURL}/me/budgets`, { headers })).json()).toEqual({
      monthlyTokenLimit: null,
      monthlyCostCnyLimit: null,
      dailyCostCnyLimit: null,
      softWarnPercent: 75,
    })

    await context.addCookies([{ name: 'NEXT_LOCALE', value: 'zh-CN', url: baseURL }])
    await page.evaluate(() => localStorage.setItem('theme', 'light'))
    await page.reload()
    await expect(page.getByRole('heading', { name: '用量与预算' })).toBeVisible()
    await expect(page.getByRole('form', { name: '个人预算上限' })).toBeVisible()
    await expect(page.locator('html')).toHaveAttribute('data-theme', 'light')
    await page.screenshot({ path: test.info().outputPath('web-usage-center.png'), fullPage: true })
    await context.addCookies([{ name: 'NEXT_LOCALE', value: 'en', url: baseURL }])
    await page.evaluate(() => localStorage.setItem('theme', 'dark'))
    await page.reload()
    await page.setViewportSize({ width: 390, height: 844 })
    await expect(page.getByRole('heading', { name: 'Usage and budgets' })).toBeVisible()
    await expect(page.locator('html')).toHaveAttribute('lang', 'en')
    await expect(page.locator('html')).toHaveAttribute('data-theme', 'dark')
    expect(
      await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)
    ).toBe(true)
    await page.screenshot({
      path: test.info().outputPath('web-usage-center-dark-mobile.png'),
      fullPage: true,
    })
    expect(errors).toEqual([])
  } finally {
    expect(
      (await request.put(`${apiURL}/me/budgets`, { headers, data: originalBudget })).status()
    ).toBe(200)
    if (automationId)
      expect(
        (await request.delete(`${apiURL}/automations/${automationId}`, { headers })).status()
      ).toBe(204)
  }
})
