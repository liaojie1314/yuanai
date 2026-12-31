import { expect, test } from '@playwright/test'

test('private routes redirect anonymous requests and preserve the return URL', async ({
  request,
}) => {
  for (const path of ['/agent/runs?run=example', '/settings/agent', '/chat/example']) {
    const response = await request.get(path, { maxRedirects: 0 })
    expect(response.status()).toBe(307)
    const destination = new URL(response.headers()['location'] ?? '', response.url())
    expect(destination.pathname).toBe('/login')
    expect(destination.searchParams.get('from')).toBe(path)
  }
})

test('the guest chat and login page stay public', async ({ request }) => {
  for (const path of ['/chat', '/login']) {
    const response = await request.get(path, { maxRedirects: 0 })
    expect(response.status()).toBe(200)
  }
})

test('the page guard accepts a session cookie while the API owns authentication', async ({
  request,
}) => {
  const response = await request.get('/agent/runs', {
    headers: { Cookie: 'yuanai-auth=guard-test' },
    maxRedirects: 0,
  })
  expect(response.status()).toBe(200)
})
