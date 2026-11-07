import type { Instrumentation } from 'next'

import { scrubClientEvent } from './lib/telemetry'

/** 服务端错误使用本地 DSN；不配置 tracing、重放或源码上传插件。 */
export async function register(): Promise<void> {
  if (!process.env['SENTRY_DSN']) return
  const sentry = await import('@sentry/nextjs')
  sentry.init({
    dsn: process.env['SENTRY_DSN'],
    release: '0.2.0',
    beforeSend: scrubClientEvent,
    beforeBreadcrumb: () => null,
    sendDefaultPii: false,
    tracesSampleRate: 0,
    sendClientReports: false,
    defaultIntegrations: false,
    skipOpenTelemetrySetup: true,
  })
}

/** Next.js 的请求异常交由 SDK 捕获，事件在发送前重建为允许的诊断字段。 */
export const onRequestError: Instrumentation.onRequestError = async (...args) => {
  if (!process.env['SENTRY_DSN']) return
  const sentry = await import('@sentry/nextjs')
  sentry.captureRequestError(...args)
}
