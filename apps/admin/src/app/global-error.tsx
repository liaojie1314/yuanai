'use client'

import { useEffect, useState } from 'react'
import type { JSX } from 'react'

import en from '@/i18n/en.json'
import zh from '@/i18n/zh-CN.json'
import { captureClientException } from '@/lib/telemetry'
import './globals.css'

/** 后台根布局异常时保留恢复入口，并通过可选出口上报脱敏诊断。 */
export default function GlobalError({
  error,
}: {
  error: Error & { digest?: string }
}): JSX.Element {
  const [locale, setLocale] = useState<'zh-CN' | 'en'>('zh-CN')
  useEffect(() => {
    setLocale(localStorage.getItem('yuanai-admin-locale') === 'en' ? 'en' : 'zh-CN')
    void captureClientException(error).catch(() => undefined)
  }, [error])
  const messages = locale === 'en' ? en : zh
  return (
    <html lang={locale}>
      <body>
        <main className="auth-page" role="alert">
          <section className="auth-panel">
            <h1>{messages.common.error}</h1>
            <p className="muted">{messages.errors.generic}</p>
            <a
              href="/"
              style={{
                display: 'inline-block',
                marginTop: '16px',
                padding: '8px 14px',
                borderRadius: '8px',
                background: 'var(--brand-solid)',
                color: 'var(--text-inverse)',
              }}
            >
              {messages.common.console}
            </a>
          </section>
        </main>
      </body>
    </html>
  )
}
