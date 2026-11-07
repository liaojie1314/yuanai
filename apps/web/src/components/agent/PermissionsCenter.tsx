'use client'

import { useEffect, useId, useRef, useState } from 'react'
import type { JSX } from 'react'
import Link from 'next/link'
import { useRouter } from 'next/navigation'
import { useLocale, useTranslations } from 'next-intl'
import { ShieldCheck } from 'lucide-react'
import { useAgentPauseToggle, useMyPermissions, useRevokeAll } from '@yuanai/core/hooks'
import { useAuthStore } from '@yuanai/core/stores'
import type { MePermissionItem, MePermissionKind } from '@yuanai/types'

import { resolveApiErrorMessage } from '@/lib/apiError'
import './agent.css'
import './permissions.css'

const KINDS: readonly MePermissionKind[] = ['tool', 'connection', 'device', 'memory', 'automation']
const MANAGEMENT_ROUTES: Record<MePermissionKind, string> = {
  tool: '/agent/tools',
  connection: '/agent/tools',
  device: '/agent/tools',
  memory: '/agent/memories',
  automation: '/agent/automations',
}
const SCOPE_LABELS: Record<string, string> = {
  read: 'read',
  write: 'write',
  send: 'send',
  node_grants: 'node',
  automation_tools: 'automation',
}
type ControlAction = 'pause' | 'resume' | 'connections' | 'devices'

/** 查看自己的授权记录，并通过确认操作暂停执行或撤销连接与设备。 */
export default function PermissionsCenter(): JSX.Element {
  const t = useTranslations()
  const locale = useLocale()
  const router = useRouter()
  const signedIn = useAuthStore((state) => Boolean(state.accessToken && state.user?.id))
  const [kind, setKind] = useState<MePermissionKind>()
  const [page, setPage] = useState(0)
  const query = useMyPermissions(kind, page)
  const pause = useAgentPauseToggle()
  const revoke = useRevokeAll()
  const [action, setAction] = useState<ControlAction | null>(null)
  const [notice, setNotice] = useState('')
  const [actionError, setActionError] = useState('')
  const dialog = useRef<HTMLDialogElement>(null)
  const heading = useRef<HTMLHeadingElement>(null)
  const trigger = useRef<HTMLButtonElement | null>(null)
  const dialogId = useId()
  const busy = pause.isPending || revoke.isPending

  useEffect(() => {
    // 首帧可能仍是 SSR 快照；导航前读取已恢复的本地认证状态。
    const auth = useAuthStore.getState()
    if (!auth.accessToken || !auth.user?.id) router.replace('/login?from=/agent/permissions')
  }, [router, signedIn])

  useEffect(() => {
    if (action && !dialog.current?.open) dialog.current?.showModal()
    if (!action && dialog.current?.open) dialog.current.close()
  }, [action])

  function openAction(next: ControlAction, button: HTMLButtonElement): void {
    trigger.current = button
    setActionError('')
    setNotice('')
    setAction(next)
  }

  async function confirmAction(): Promise<void> {
    if (!action || busy) return
    setActionError('')
    try {
      if (action === 'pause' || action === 'resume') {
        await pause.mutateAsync(action === 'pause')
        setNotice(t(action === 'pause' ? 'permissions.pausedNotice' : 'permissions.resumedNotice'))
      } else {
        const result = await revoke.mutateAsync(action)
        setNotice(t('permissions.revokedNotice', { count: result.revoked }))
      }
      setPage(0)
      setAction(null)
    } catch (error) {
      setActionError(resolveApiErrorMessage(error, t))
    }
  }

  function date(value: string | null): string {
    return value
      ? new Intl.DateTimeFormat(locale, { dateStyle: 'medium', timeStyle: 'short' }).format(
          new Date(value)
        )
      : t('permissions.notRecorded')
  }

  function name(item: MePermissionItem): string {
    return item.kind === 'memory' &&
      ['profile', 'preference', 'semantic', 'episodic'].includes(item.name)
      ? t(`memories.${item.name}`)
      : item.name
  }

  return (
    <main className="agent-shell permissions-center">
      <header className="agent-page-header">
        <div>
          <h1 ref={heading} tabIndex={-1}>
            {t('permissions.title')}
          </h1>
          <p>{t('permissions.description')}</p>
        </div>
        <Link href="/agent/approvals" className="agent-btn permissions-button">
          <ShieldCheck size={16} aria-hidden="true" />
          {t('permissions.approvals')}
        </Link>
      </header>
      <div className="permissions-body">
        <section
          className="permissions-panel permissions-controls"
          aria-label={t('permissions.controls')}
        >
          <div>
            <h2>{t('permissions.controls')}</h2>
            {query.data ? (
              <p className={query.data.agentPaused ? 'permissions-paused' : 'permissions-running'}>
                {t(query.data.agentPaused ? 'permissions.paused' : 'permissions.running')}
              </p>
            ) : null}
          </div>
          <div className="permissions-actions">
            <button
              type="button"
              className="agent-btn permissions-button"
              disabled={!query.data || busy}
              onClick={(event) =>
                openAction(query.data?.agentPaused ? 'resume' : 'pause', event.currentTarget)
              }
            >
              {t(
                query.data?.agentPaused ? 'permissions.actions.resume' : 'permissions.actions.pause'
              )}
            </button>
            <button
              type="button"
              className="agent-btn permissions-danger"
              disabled={!query.data?.counts.connection || busy}
              onClick={(event) => openAction('connections', event.currentTarget)}
            >
              {t('permissions.actions.connections')}
            </button>
            <button
              type="button"
              className="agent-btn permissions-danger"
              disabled={!query.data?.counts.device || busy}
              onClick={(event) => openAction('devices', event.currentTarget)}
            >
              {t('permissions.actions.devices')}
            </button>
          </div>
        </section>
        {notice ? (
          <p className="permissions-notice" role="status">
            {notice}
          </p>
        ) : null}
        <div className="permissions-counts" role="group" aria-label={t('permissions.filter')}>
          {KINDS.map((entry) => (
            <button
              type="button"
              className="permissions-count"
              aria-pressed={kind === entry}
              key={entry}
              onClick={() => {
                setKind(entry)
                setPage(0)
              }}
            >
              <span>{t(`permissions.kinds.${entry}`)}</span>
              <strong>{query.data?.counts[entry] ?? '—'}</strong>
            </button>
          ))}
        </div>
        <section className="permissions-panel">
          <div className="permissions-list-heading">
            <div>
              <h2>{t('permissions.authorizations')}</h2>
              <p>{t('permissions.policyNote')}</p>
            </div>
            <div className="permissions-actions">
              <button
                type="button"
                className="agent-btn permissions-button"
                disabled={kind === undefined}
                onClick={() => {
                  setKind(undefined)
                  setPage(0)
                }}
              >
                {t('permissions.all')}
              </button>
              <button
                type="button"
                className="agent-btn permissions-button"
                disabled={query.isFetching}
                onClick={() => {
                  void query.refetch()
                }}
              >
                {t('permissions.refresh')}
              </button>
            </div>
          </div>
          {query.isPending ? (
            <p role="status">{t('permissions.loading')}</p>
          ) : query.isError ? (
            <p className="permissions-error" role="alert">
              {resolveApiErrorMessage(query.error, t)}
            </p>
          ) : query.data.items.length === 0 ? (
            <p className="permissions-empty">{t('permissions.empty')}</p>
          ) : (
            <div className="permissions-table-scroll">
              <table>
                <caption className="sr-only">{t('permissions.authorizations')}</caption>
                <thead>
                  <tr>
                    <th>{t('permissions.name')}</th>
                    <th>{t('permissions.scope')}</th>
                    <th>{t('permissions.location')}</th>
                    <th>{t('permissions.validity')}</th>
                    <th>{t('permissions.recentUse')}</th>
                    <th>
                      <span className="sr-only">{t('permissions.manage')}</span>
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {query.data.items.map((item) => (
                    <tr key={`${item.kind}-${item.id}`}>
                      <td>
                        <strong>{name(item)}</strong>
                        <small>{t(`permissions.kinds.${item.kind}`)}</small>
                      </td>
                      <td>
                        {item.scopes.length
                          ? item.scopes.map((scope) => (
                              <span className="permissions-scope" key={scope}>
                                {SCOPE_LABELS[scope]
                                  ? t(`permissions.scopes.${SCOPE_LABELS[scope]}`)
                                  : scope}
                              </span>
                            ))
                          : t('permissions.scopes.connection')}
                      </td>
                      <td>{t(`permissions.locations.${item.executionLocation}`)}</td>
                      <td>{item.expiresAt ? date(item.expiresAt) : t('permissions.persistent')}</td>
                      <td>
                        {date(item.lastUsedAt)}
                        {item.lastRunId ? (
                          <Link href={`/agent/runs?run=${encodeURIComponent(item.lastRunId)}`}>
                            {t('permissions.openRun')}
                          </Link>
                        ) : null}
                      </td>
                      <td>
                        <Link
                          className="permissions-manage"
                          href={MANAGEMENT_ROUTES[item.kind]}
                          aria-label={t('permissions.manageItem', { name: name(item) })}
                        >
                          {t('permissions.manage')}
                        </Link>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          {query.data ? (
            <nav className="permissions-pagination" aria-label={t('permissions.pagination')}>
              <span>{t('permissions.total', { count: query.data.total })}</span>
              <button
                type="button"
                className="agent-btn permissions-button"
                disabled={page === 0 || query.isFetching}
                onClick={() => setPage(page - 1)}
              >
                {t('permissions.previous')}
              </button>
              <span>{t('permissions.page', { page: page + 1 })}</span>
              <button
                type="button"
                className="agent-btn permissions-button"
                disabled={
                  page * 20 + query.data.items.length >= query.data.total || query.isFetching
                }
                onClick={() => setPage(page + 1)}
              >
                {t('permissions.next')}
              </button>
            </nav>
          ) : null}
        </section>
      </div>
      <dialog
        ref={dialog}
        className="permissions-dialog"
        aria-labelledby={dialogId}
        aria-describedby={`${dialogId}-help`}
        onCancel={(event) => {
          if (busy) event.preventDefault()
          else setAction(null)
        }}
        onClose={() => {
          setAction(null)
          if (trigger.current?.disabled) heading.current?.focus()
          else trigger.current?.focus()
        }}
      >
        <h2 id={dialogId}>{action ? t(`permissions.actions.${action}`) : ''}</h2>
        <p id={`${dialogId}-help`}>{action ? t(`permissions.confirmations.${action}`) : ''}</p>
        {actionError ? (
          <p className="permissions-error" role="alert">
            {actionError}
          </p>
        ) : null}
        <div className="permissions-dialog-actions">
          <button
            type="button"
            className="agent-btn permissions-button"
            disabled={busy}
            onClick={() => setAction(null)}
            autoFocus
          >
            {t('permissions.cancel')}
          </button>
          <button
            type="button"
            className="agent-btn permissions-confirm"
            disabled={busy}
            onClick={() => {
              void confirmAction()
            }}
          >
            {t(busy ? 'permissions.working' : 'permissions.confirm')}
          </button>
        </div>
      </dialog>
    </main>
  )
}
