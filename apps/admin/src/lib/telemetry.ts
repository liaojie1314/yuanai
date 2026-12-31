import type { ErrorEvent, EventHint } from '@sentry/nextjs'

const ERROR_TYPES = new Set([
  'Error',
  'TypeError',
  'ReferenceError',
  'SyntaxError',
  'RangeError',
  'URIError',
  'EvalError',
  'AggregateError',
  'ChunkLoadError',
])

/** 只保留错误类型和构建内位置；请求、用户、变量、正文与附件不进入错误平台。 */
export function scrubClientEvent(event: ErrorEvent, hint: EventHint): ErrorEvent {
  delete hint.attachments
  const safe: ErrorEvent = { type: undefined, platform: 'javascript', level: 'error' }
  if (event.event_id && /^[0-9a-f]{32}$/.test(event.event_id)) safe.event_id = event.event_id
  if (typeof event.timestamp === 'number' && Number.isFinite(event.timestamp))
    safe.timestamp = event.timestamp
  if (event.release && /^\d+\.\d+\.\d+(?:[.+-][0-9a-z.]+)?$/.test(event.release))
    safe.release = event.release
  const values = event.exception?.values?.map((exception) => ({
    type: exception.type && ERROR_TYPES.has(exception.type) ? exception.type : 'Error',
    value: '[redacted]',
    stacktrace: {
      frames:
        exception.stacktrace?.frames?.flatMap((frame) => {
          if (!frame.filename) return []
          let path: string
          try {
            path = new URL(frame.filename, 'http://localhost').pathname
          } catch {
            return []
          }
          if (!path.startsWith('/_next/static/')) return []
          return [
            {
              filename: path,
              ...(typeof frame.lineno === 'number' ? { lineno: frame.lineno } : {}),
              ...(typeof frame.colno === 'number' ? { colno: frame.colno } : {}),
            },
          ]
        }) ?? [],
    },
  }))
  if (values?.length) safe.exception = { values }
  else safe.message = 'Client error (details redacted)'
  return safe
}

/** 未配置 DSN 时不加载 SDK；采样和自动会话上报均关闭。 */
export async function initializeClientTelemetry(): Promise<void> {
  const dsn = process.env['NEXT_PUBLIC_SENTRY_DSN']
  if (!dsn) return
  const sentry = await import('@sentry/nextjs')
  sentry.init({
    dsn,
    release: '0.2.0',
    beforeSend: scrubClientEvent,
    beforeBreadcrumb: () => null,
    sendDefaultPii: false,
    tracesSampleRate: 0,
    autoSessionTracking: false,
    sendClientReports: false,
    defaultIntegrations: false,
    integrations: [sentry.globalHandlersIntegration()],
  })
}

/** React 错误边界使用同一脱敏出口，遥测失败不能覆盖原始界面错误。 */
export async function captureClientException(error: unknown): Promise<void> {
  if (!process.env['NEXT_PUBLIC_SENTRY_DSN']) return
  const sentry = await import('@sentry/nextjs')
  sentry.captureException(error)
}
