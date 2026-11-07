'use client'

import { createContext, useContext, useEffect, useState } from 'react'
import type { ReactNode } from 'react'
import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { NextIntlClientProvider } from 'next-intl'
import {
  setApiBaseUrl,
  setOnAuthFailure,
  setOnTokenRefreshed,
  setRefreshTokenGetter,
  setTokenGetter,
} from '@yuanai/core/api'
import { useAuthStore } from '@yuanai/core/stores'
import { getPlatformAdapter, setPlatformAdapter } from '@yuanai/core/platform'

import zh from '@/i18n/zh-CN.json'
import en from '@/i18n/en.json'

setApiBaseUrl(process.env.NEXT_PUBLIC_API_URL ?? 'http://localhost:8000/api/v1')
setTokenGetter(() => useAuthStore.getState().accessToken)
setRefreshTokenGetter(() => useAuthStore.getState().refreshToken)
setOnAuthFailure(() => useAuthStore.getState().clearAuth())
setOnTokenRefreshed((token) => useAuthStore.getState().setAccessToken(token))
if (typeof window !== 'undefined') {
  // 端口隔离不了 Cookie；后台使用源隔离的存储，不覆盖用户 Web 的认证 Cookie。
  setPlatformAdapter({
    ...getPlatformAdapter(),
    writeAuthCookie: () => {},
    clearAuthCookie: () => {},
  })
}

type ThemeChoice = 'system' | 'light' | 'dark'

interface ThemeSettings {
  theme: 'light' | 'dark'
  choice: ThemeChoice
  selectTheme: (choice: ThemeChoice) => void
}
interface LocaleSettings {
  locale: 'zh-CN' | 'en'
  selectLocale: (locale: 'zh-CN' | 'en') => void
}

const ThemeContext = createContext<ThemeSettings>({
  theme: 'light',
  choice: 'system',
  selectTheme: () => {},
})

/** 后台主题选择与 Web 的系统、浅色、深色选项一致。 */
export function useAdminTheme(): ThemeSettings {
  return useContext(ThemeContext)
}

const LocaleContext = createContext<LocaleSettings>({ locale: 'zh-CN', selectLocale: () => {} })

/** 读取后台自身的语言设置。 */
export function useAdminLocale(): LocaleSettings {
  return useContext(LocaleContext)
}

/** 为独立后台创建独立查询缓存和语言/主题上下文。 */
export function Providers({ children }: { children: ReactNode }): ReactNode {
  const [client] = useState(
    () => new QueryClient({ defaultOptions: { queries: { retry: false, staleTime: 0 } } })
  )
  const [theme, setTheme] = useState<'light' | 'dark'>('light')
  const [choice, setChoice] = useState<ThemeChoice>('system')
  useEffect(() => {
    const stored = localStorage.getItem('yuanai-admin-theme')
    const media = window.matchMedia('(prefers-color-scheme: dark)')
    const update = (): void => {
      const saved = localStorage.getItem('yuanai-admin-theme')
      if (saved !== 'light' && saved !== 'dark') setTheme(media.matches ? 'dark' : 'light')
    }
    setChoice(stored === 'dark' || stored === 'light' ? stored : 'system')
    setTheme(stored === 'dark' || (stored !== 'light' && media.matches) ? 'dark' : 'light')
    media.addEventListener('change', update)
    return () => media.removeEventListener('change', update)
  }, [])
  useEffect(() => {
    document.documentElement.dataset.theme = theme
    document.documentElement.style.colorScheme = theme
  }, [theme])
  function selectTheme(next: ThemeChoice): void {
    localStorage.setItem('yuanai-admin-theme', next)
    setChoice(next)
    setTheme(
      next === 'system'
        ? window.matchMedia('(prefers-color-scheme: dark)').matches
          ? 'dark'
          : 'light'
        : next
    )
  }
  const [locale, setLocale] = useState<'zh-CN' | 'en'>('zh-CN')
  useEffect(() => {
    if (localStorage.getItem('yuanai-admin-locale') === 'en') setLocale('en')
    return useAuthStore.subscribe((state, previous) => {
      if (state.user?.id !== previous.user?.id || !state.accessToken) {
        void client.cancelQueries().then(
          () => client.clear(),
          () => client.clear()
        )
      }
    })
  }, [client])
  useEffect(() => {
    document.documentElement.lang = locale
  }, [locale])
  function selectLocale(next: 'en' | 'zh-CN'): void {
    localStorage.setItem('yuanai-admin-locale', next)
    setLocale(next)
  }
  return (
    <QueryClientProvider client={client}>
      <LocaleContext.Provider value={{ locale, selectLocale }}>
        <NextIntlClientProvider timeZone="UTC" locale={locale} messages={locale === 'en' ? en : zh}>
          <ThemeContext.Provider value={{ theme, choice, selectTheme }}>
            {children}
          </ThemeContext.Provider>
        </NextIntlClientProvider>
      </LocaleContext.Provider>
    </QueryClientProvider>
  )
}
