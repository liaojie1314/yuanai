import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { captureClientException, initializeClientTelemetry, scrubClientEvent } from '../telemetry'

const sentryMocks = vi.hoisted(() => ({
  init: vi.fn(),
  captureException: vi.fn(),
  globalHandlersIntegration: vi.fn(() => ({ name: 'GlobalHandlers' })),
}))

vi.mock('@sentry/nextjs', () => sentryMocks)

describe('admin telemetry privacy', () => {
  beforeEach(() => {
    sentryMocks.init.mockClear()
    sentryMocks.captureException.mockClear()
    sentryMocks.globalHandlersIntegration.mockClear()
  })

  afterEach(() => {
    vi.unstubAllEnvs()
  })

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

  it('keeps validated correlation metadata and drops invalid or unsupported fields', () => {
    const event = scrubClientEvent(
      {
        type: undefined,
        event_id: 'a'.repeat(32),
        timestamp: 123,
        release: '0.2.0',
        exception: {
          values: [
            {
              type: 'CustomError',
              value: 'private',
              stacktrace: {
                frames: [
                  { filename: 'http://[' },
                  { filename: 'https://evil.example/app.js' },
                  { filename: 'http://localhost/_next/static/chunks/a.js' },
                  { filename: 'http://localhost/_next/static/chunks/b.js', lineno: 1, colno: 2 },
                ],
              },
            },
          ],
        },
      },
      {}
    )

    expect(event.event_id).toBe('a'.repeat(32))
    expect(event.timestamp).toBe(123)
    expect(event.release).toBe('0.2.0')
    expect(event.exception?.values?.[0]?.type).toBe('Error')
    expect(event.exception?.values?.[0]?.stacktrace?.frames).toEqual([
      { filename: '/_next/static/chunks/a.js' },
      { filename: '/_next/static/chunks/b.js', lineno: 1, colno: 2 },
    ])
  })

  it('replaces invalid correlation metadata and missing exceptions with a redacted message', () => {
    const event = scrubClientEvent(
      {
        type: undefined,
        event_id: 'not-hex',
        timestamp: Number.NaN,
        release: 'not-semver',
        message: 'private message',
        exception: { values: [] },
      },
      {}
    )

    expect(event.event_id).toBeUndefined()
    expect(event.timestamp).toBeUndefined()
    expect(event.release).toBeUndefined()
    expect(event.message).toBe('Client error (details redacted)')
    expect(JSON.stringify(event)).not.toContain('private message')
  })

  it('initializes the SDK only when a DSN is configured and disables sampling', async () => {
    vi.stubEnv('NEXT_PUBLIC_SENTRY_DSN', 'https://public@example.invalid/1')
    await initializeClientTelemetry()

    expect(sentryMocks.globalHandlersIntegration).toHaveBeenCalledTimes(1)
    expect(sentryMocks.init).toHaveBeenCalledWith(
      expect.objectContaining({
        dsn: 'https://public@example.invalid/1',
        release: '0.2.0',
        beforeSend: scrubClientEvent,
        tracesSampleRate: 0,
        autoSessionTracking: false,
        sendDefaultPii: false,
        sendClientReports: false,
        defaultIntegrations: false,
        integrations: [{ name: 'GlobalHandlers' }],
      })
    )
  })

  it('captures explicit exceptions only when a DSN is configured', async () => {
    const error = new Error('admin failure')
    vi.stubEnv('NEXT_PUBLIC_SENTRY_DSN', 'https://public@example.invalid/1')
    await captureClientException(error)

    expect(sentryMocks.captureException).toHaveBeenCalledWith(error)
  })
})
