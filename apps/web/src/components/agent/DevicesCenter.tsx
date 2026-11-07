'use client'

import { useEffect, useRef, useState } from 'react'
import type { JSX } from 'react'
import Link from 'next/link'
import { useRouter } from 'next/navigation'
import { useLocale, useTranslations } from 'next-intl'
import { useLocalDataNodes, usePurgeLocalData, useRevokeLocalDataNode } from '@yuanai/core/hooks'
import { useAuthStore } from '@yuanai/core/stores'
import type { LocalDataNode } from '@yuanai/types'

import { resolveApiErrorMessage } from '@/lib/apiError'
import DataJobPanel, { DataConfirmDialog } from './DataJobPanel'
import './agent.css'
import './permissions.css'
import './data.css'

/** 列出实际存储节点；清除等待该节点确认，撤销复用已有的令牌失效机制。 */
export default function DevicesCenter(): JSX.Element {
  const t = useTranslations()
  const locale = useLocale()
  const router = useRouter()
  const signedIn = useAuthStore((s) => Boolean(s.accessToken && s.user?.id))
  const [page, setPage] = useState(0)
  const query = useLocalDataNodes(page)
  const purge = usePurgeLocalData()
  const revoke = useRevokeLocalDataNode()
  const [action, setAction] = useState<{ kind: 'purge' | 'revoke'; node: LocalDataNode } | null>(
    null
  )
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const trigger = useRef<HTMLButtonElement | null>(null)
  const heading = useRef<HTMLHeadingElement>(null)
  const busy = purge.isPending || revoke.isPending
  useEffect(() => {
    const auth = useAuthStore.getState()
    if (!auth.accessToken || !auth.user?.id) router.replace('/login?from=/agent/devices')
  }, [router, signedIn])
  async function confirm(): Promise<void> {
    if (!action) return
    setError('')
    try {
      if (action.kind === 'purge') await purge.mutateAsync(action.node.id)
      else await revoke.mutateAsync(action.node.id)
      setNotice(t(action.kind === 'purge' ? 'devices.purgeRequested' : 'devices.revoked'))
      setAction(null)
    } catch (caught) {
      setError(resolveApiErrorMessage(caught, t))
    }
  }
  function open(kind: 'purge' | 'revoke', node: LocalDataNode, button: HTMLButtonElement): void {
    trigger.current = button
    setError('')
    setNotice('')
    setAction({ kind, node })
  }
  return (
    <main className="agent-shell permissions-center data-center">
      <header className="agent-page-header">
        <div>
          <h1 ref={heading} tabIndex={-1}>
            {t('devices.title')}
          </h1>
          <p>{t('devices.description')}</p>
        </div>
        <Link className="agent-btn permissions-button" href="/agent/data">
          {t('data.title')}
        </Link>
      </header>
      <div className="permissions-body">
        <section className="permissions-panel">
          <div className="permissions-list-heading">
            <div>
              <h2>{t('devices.connection')}</h2>
              <p>{t('devices.reconnectNote')}</p>
            </div>
            <Link className="agent-btn permissions-button" href="/agent/tools">
              {t('devices.managePairing')}
            </Link>
          </div>
        </section>
        {notice ? (
          <p className="permissions-notice" role="status">
            {notice}
          </p>
        ) : null}
        <section className="permissions-panel" aria-label={t('devices.list')}>
          <div className="permissions-list-heading">
            <h2>{t('devices.list')}</h2>
            <button
              className="agent-btn permissions-button"
              disabled={query.isFetching}
              onClick={() => {
                void query.refetch()
              }}
            >
              {t('data.refresh')}
            </button>
          </div>
          {query.isPending ? (
            <p role="status">{t('common.loading')}</p>
          ) : query.isError ? (
            <p className="permissions-error" role="alert">
              {resolveApiErrorMessage(query.error, t)}
            </p>
          ) : (
            <>
              {query.data.unassignedMemoryCount > 0 ? (
                <p className="permissions-error" role="alert">
                  {t('devices.unassigned', { count: query.data.unassignedMemoryCount })}
                </p>
              ) : null}
              {query.data.nodes.length === 0 ? (
                <p className="permissions-empty">{t('devices.empty')}</p>
              ) : (
                <ul className="data-node-grid">
                  {query.data.nodes.map((node) => (
                    <li key={node.id} className="data-node">
                      <div className="permissions-list-heading">
                        <h3>{node.name}</h3>
                        <span className={`data-status data-status-${node.status}`}>
                          {t(`devices.status.${node.status}`)}
                        </span>
                      </div>
                      <dl className="data-node-meta">
                        <div>
                          <dt>{t('devices.platform')}</dt>
                          <dd>{node.platform}</dd>
                        </div>
                        <div>
                          <dt>{t('devices.version')}</dt>
                          <dd>{node.appVersion}</dd>
                        </div>
                        <div>
                          <dt>{t('devices.paired')}</dt>
                          <dd>{t(node.paired ? 'devices.pairComplete' : 'devices.pairPending')}</dd>
                        </div>
                        <div>
                          <dt>{t('devices.protocol')}</dt>
                          <dd>{node.protocolVersion ?? t('devices.unknown')}</dd>
                        </div>
                        <div>
                          <dt>{t('devices.lastSeen')}</dt>
                          <dd>
                            {node.lastSeenAt
                              ? new Intl.DateTimeFormat(locale, {
                                  dateStyle: 'medium',
                                  timeStyle: 'short',
                                }).format(new Date(node.lastSeenAt))
                              : t('devices.unknown')}
                          </dd>
                        </div>
                      </dl>
                      <p className="data-node-count">
                        {t('devices.memoryCount', { count: node.localMemoryCount })}
                      </p>
                      <p>
                        {node.localMemoryBytes === null
                          ? t('devices.bytesUnknown')
                          : t('devices.bytes', { count: node.localMemoryBytes })}
                      </p>
                      <div className="permissions-actions data-node-actions">
                        <button
                          className="agent-btn permissions-danger"
                          disabled={busy || !node.canPurge || node.localMemoryCount === 0}
                          onClick={(event) => open('purge', node, event.currentTarget)}
                        >
                          {t('devices.purge')}
                        </button>
                        <button
                          className="agent-btn permissions-button"
                          disabled={busy || node.status === 'revoked'}
                          onClick={(event) => open('revoke', node, event.currentTarget)}
                        >
                          {t('devices.revoke')}
                        </button>
                      </div>
                      {!node.canPurge && node.localMemoryCount > 0 ? (
                        <p className="data-note">{t('devices.unavailableNote')}</p>
                      ) : null}
                    </li>
                  ))}
                </ul>
              )}
              <nav className="permissions-pagination" aria-label={t('data.pagination')}>
                <span>{t('data.page', { page: page + 1 })}</span>
                <button
                  className="agent-btn permissions-button"
                  disabled={page === 0}
                  onClick={() => setPage(page - 1)}
                >
                  {t('data.previous')}
                </button>
                <button
                  className="agent-btn permissions-button"
                  disabled={(page + 1) * 20 >= query.data.total}
                  onClick={() => setPage(page + 1)}
                >
                  {t('data.next')}
                </button>
              </nav>
            </>
          )}
        </section>
        <DataJobPanel />
      </div>
      <DataConfirmDialog
        title={action ? t(`devices.${action.kind}Title`, { name: action.node.name }) : ''}
        description={action ? t(`devices.${action.kind}Confirm`) : ''}
        open={Boolean(action)}
        busy={busy}
        error={error}
        onClose={() => setAction(null)}
        onConfirm={() => {
          void confirm()
        }}
        trigger={trigger}
        fallback={heading}
      />
    </main>
  )
}
