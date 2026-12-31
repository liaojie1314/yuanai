'use client'

import Link from 'next/link'
import { usePathname, useRouter } from 'next/navigation'
import { useEffect, useRef, useState } from 'react'
import type { ReactNode } from 'react'
import { useTranslations } from 'next-intl'
import { useQueryClient } from '@tanstack/react-query'
import { logout } from '@yuanai/core/api'
import { useAdminSession } from '@yuanai/core/hooks'
import { useAuthStore } from '@yuanai/core/stores'
import { Button } from '@yuanai/ui'

import { ADMIN_NAV } from '@/lib/navigation'
import { Icon } from './Icon'
import { DisplayControls, ErrorNotice } from './Controls'
import { errorCode } from '@/lib/error'

/** 根据真实权限隐藏导航并保护直接深链。 */
export function AdminShell({ children }: { children: ReactNode }): ReactNode {
  const t = useTranslations()
  const router = useRouter()
  const pathname = usePathname()
  const accessToken = useAuthStore((state) => state.accessToken)
  const user = useAuthStore((state) => state.user)
  const session = useAdminSession()
  const client = useQueryClient()
  const [hydrated, setHydrated] = useState(false)
  useEffect(() => setHydrated(true), [])
  const previousPermissions = useRef<string | null>(null)
  useEffect(() => {
    if (hydrated && !accessToken) router.replace('/login')
  }, [accessToken, hydrated, router])
  useEffect(() => {
    const permissions = session.data?.permissions.join(',')
    if (permissions === undefined) return
    if (previousPermissions.current !== null && previousPermissions.current !== permissions) {
      client.removeQueries({
        predicate: (query) => query.queryKey[0] === 'admin' && query.queryKey[1] !== 'session',
      })
    }
    previousPermissions.current = permissions
  }, [session.data, client])
  async function signOut(): Promise<void> {
    try {
      await logout()
    } catch {
      // 服务端登出失败时仍清除本地会话，旧会话由服务端到期机制收敛。
    } finally {
      await client.cancelQueries()
      client.clear()
      useAuthStore.getState().clearAuth()
      router.replace('/login')
    }
  }
  if (!hydrated || !accessToken || session.isPending)
    return (
      <main className="content" role="status">
        {t('common.loading')}
      </main>
    )
  if (session.isError)
    return (
      <main className="content">
        <h1>
          {errorCode(session.error) === 'GOV_PERMISSION_DENIED'
            ? t('auth.denied')
            : t('common.error')}
        </h1>
        <ErrorNotice error={session.error} />
        <Button
          onClick={() => {
            void signOut()
          }}
        >
          {t('common.logout')}
        </Button>
      </main>
    )
  const permissions = session.data.permissions
  const selected = ADMIN_NAV.find((entry) => pathname === `/${entry.slug}`)
  const allowed = selected !== undefined && permissions.includes(selected.permission)
  return (
    <div className="admin-shell">
      <aside className="sidebar">
        <div className="brand">
          <span className="brand-mark">{t('common.brandMark')}</span>
          <div>
            {t('common.brandName')}
            <span className="brand-caption">{t('common.console')}</span>
          </div>
        </div>
        <nav aria-label={t('common.navigation')}>
          {(['operations', 'resources', 'governance'] as const).map((group) => {
            const entries = ADMIN_NAV.filter(
              (entry) => entry.group === group && permissions.includes(entry.permission)
            )
            return entries.length > 0 ? (
              <section className="nav-group" key={group}>
                <p className="nav-group-label">{t(`groups.${group}`)}</p>
                {entries.map((entry) => (
                  <Link
                    key={entry.slug}
                    href={`/${entry.slug}`}
                    aria-current={pathname === `/${entry.slug}` ? 'page' : undefined}
                  >
                    <Icon name={entry.icon} size={17} />
                    <span>{t(`nav.${entry.slug}`)}</span>
                  </Link>
                ))}
              </section>
            ) : null
          })}
        </nav>
      </aside>
      <div className="admin-main">
        <header className="main-header">
          <div className="header-location">
            <span>{t('common.console')}</span>
            <Icon name="chevron" size={13} />
            <strong>{selected ? t(`nav.${selected.slug}`) : t('auth.denied')}</strong>
          </div>
          <div className="header-actions">
            <div className="account-summary">
              <span className="account-avatar" aria-hidden="true">
                {user?.username.slice(0, 1).toUpperCase()}
              </span>
              <span className="account-name">
                {user?.username}
                <small>{t(`roles.${session.data.role}`)}</small>
              </span>
            </div>
            <span className="header-divider" aria-hidden="true" />
            <DisplayControls />
            <Button
              type="button"
              variant="ghost"
              size="icon"
              className="icon-button"
              aria-label={t('common.logout')}
              title={t('common.logout')}
              onClick={() => {
                void signOut()
              }}
            >
              <Icon name="logout" />
            </Button>
          </div>
        </header>
        <main className="content">{allowed ? children : <h1>{t('auth.denied')}</h1>}</main>
      </div>
    </div>
  )
}
