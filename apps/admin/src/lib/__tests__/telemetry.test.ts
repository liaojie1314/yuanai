import { describe, expect, it, vi } from 'vitest'

import { captureClientException, initializeClientTelemetry, scrubClientEvent } from '../telemetry'

describe('admin telemetry privacy', () => {
  it('removes private payloads and URL queries while retaining the compiled location', () => {
    const marker = 'private-admin-canary'
    const hint = { attachments: [{ filename: 'private.txt', data: marker }] }
    const event = scrubClientEvent(
      {
        type: undefined,
        message: marker,
        user: { email: marker },
        request: { headers: { Authorization: marker } },
        extra: { token: marker },
        breadcrumbs: [{ message: marker }],
        contexts: { custom: { body: marker } },
        exception: {
          values: [
            {
              type: 'TypeError',
              value: marker,
              stacktrace: {
                frames: [
                  {
                    filename: `http://localhost:3004/_next/static/chunks/app.js?token=${marker}`,
                    lineno: 42,
                    vars: { cookie: marker },
                    pre_context: [marker],
                    post_context: [marker],
                  },
                ],
              },
            },
          ],
        },
      },
      hint
    )
    expect(JSON.stringify({ event, hint })).not.toContain(marker)
    expect(event.exception?.values?.[0]?.type).toBe('TypeError')
    expect(event.exception?.values?.[0]?.stacktrace?.frames?.[0]).toEqual({
      filename: '/_next/static/chunks/app.js',
      lineno: 42,
    })
  })

  it('does not load or send anything without a DSN', async () => {
    vi.stubEnv('NEXT_PUBLIC_SENTRY_DSN', '')
    await expect(initializeClientTelemetry()).resolves.toBeUndefined()
    await expect(captureClientException(new Error('local only'))).resolves.toBeUndefined()
    vi.unstubAllEnvs()
  })
})
