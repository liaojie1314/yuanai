'use client'

import type { ReactNode } from 'react'
import { useTranslations } from 'next-intl'

import { DisplayMenu } from './DisplayMenu'
import { useAdminLocale, useAdminTheme } from './Providers'
import { errorCode } from '@/lib/error'

/** 独立后台的语言与主题切换。 */
export function DisplayControls(): ReactNode {
  const t = useTranslations('common')
  const { locale, selectLocale } = useAdminLocale()
  const { theme, choice, selectTheme } = useAdminTheme()
  return (
    <div className="display-controls">
      <DisplayMenu
        label={t('language')}
        icon="language"
        value={locale}
        options={[
          { value: 'zh-CN', label: '简体中文' },
          { value: 'en', label: 'English' },
        ]}
        onSelect={(next) => {
          if (next === 'en' || next === 'zh-CN') selectLocale(next)
        }}
      />
      <DisplayMenu
        label={t('appearance')}
        icon={choice === 'system' ? 'system' : theme === 'dark' ? 'moon' : 'sun'}
        value={choice}
        options={[
          { value: 'system', label: t('system'), icon: 'system' },
          { value: 'light', label: t('light'), icon: 'sun' },
          { value: 'dark', label: t('dark'), icon: 'moon' },
        ]}
        onSelect={(next) => {
          if (next === 'system' || next === 'light' || next === 'dark') selectTheme(next)
        }}
      />
    </div>
  )
}

/** 仅展示翻译过的已知错误，不直接输出服务端内部信息。 */
export function ErrorNotice({ error }: { error: unknown }): ReactNode {
  const t = useTranslations('errors')
  const code = errorCode(error)
  return (
    <p role="alert" className="error">
      {t.has(code) ? t(code) : t('generic')}
    </p>
  )
}

/** 状态颜色只使用共享语义 token。 */
export function Status({ value }: { value: string }): ReactNode {
  const t = useTranslations('status')
  const mood = [
    'succeeded',
    'active',
    'online',
    'approved',
    'success',
    'completed',
    'closed',
  ].includes(value)
    ? 'success'
    : ['failed', 'error', 'critical', 'revoked', 'denied', 'failure', 'open'].includes(value)
      ? 'danger'
      : 'warning'
  return <span className={`status ${mood}`}>{t.has(value) ? t(value) : value}</span>
}
