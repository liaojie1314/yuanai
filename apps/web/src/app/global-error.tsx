'use client'

import { useEffect, useState } from 'react'
import type { JSX } from 'react'

import { getLocaleFromCookie } from '@/i18n/client'
import english from '@/i18n/locales/en.json'
import chinese from '@/i18n/locales/zh-CN.json'
import { captureClientException } from '@/lib/telemetry'
import './globals.css'

/** 根布局异常时保留双语恢复入口，并通过可选出口上报脱敏诊断。 */
export default function GlobalError({
  error,
}: {
  error: Error & { digest?: string }
}): JSX.Element {
  const [locale, setLocale] = useState<'zh-CN' | 'en'>('zh-CN')
  useEffect(() => {
    setLocale(getLocaleFromCookie() === 'en' ? 'en' : 'zh-CN')
    void captureClientException(error).catch(() => undefined)
  }, [error])
  const messages = locale === 'en' ? english : chinese
  return (
    <html lang={locale}>
      <body>
        <main
          className="grid min-h-screen place-content-center gap-4 px-6 text-center"
          role="alert"
        >
          <h1>{messages.common.error}</h1>
          <p>{messages.errors.generic}</p>
          <a href="/" className="rounded underline focus-visible:outline focus-visible:outline-2">
            {messages.common.backToChat}
          </a>
        </main>
      </body>
    </html>
  )
}
