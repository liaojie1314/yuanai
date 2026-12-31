'use client'

import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState, type JSX } from 'react'
import type { AuthResponse, MfaEnableResponse, MfaRequiredResponse } from '@yuanai/types'
import { challengeMfa, enableMfa, setupMfa } from '@yuanai/core/api'
import { useAuthStore } from '@yuanai/core/stores'

import { useTranslations } from '@/i18n/client'
import { resolveApiErrorMessage } from '@/lib/apiError'
import styles from './MfaPanel.module.css'

interface MfaPanelProps {
  pending?: MfaRequiredResponse
  remember?: boolean
  onAuthenticated(): void
  onCancel(): void
}

/**
 * 登录挑战与首次绑定共用的验证器面板，密钥与恢复码仅保留在组件内存。
 * @param props 受限质询、会话偏好以及完成和返回回调
 * @returns 绑定、验证和一次性恢复码界面
 */
export function MfaPanel({
  pending,
  remember = false,
  onAuthenticated,
  onCancel,
}: MfaPanelProps): JSX.Element {
  const t = useTranslations('mfa')
  const translate = useTranslations()
  const qc = useQueryClient()
  const setAuth = useAuthStore((state) => state.setAuth)
  const [code, setCode] = useState('')
  const [recoveryMode, setRecoveryMode] = useState(false)
  const [recovery, setRecovery] = useState<string[] | null>(null)
  const enrolling = pending?.enrollmentRequired ?? true
  const setup = useMutation({ mutationFn: () => setupMfa(pending?.mfaToken) })

  function acceptSession(auth: AuthResponse): void {
    setAuth(auth.user, auth.access_token, auth.refresh_token, remember)
    qc.setQueryData(['me'], auth.user)
    void qc.invalidateQueries({ queryKey: ['me'] })
  }

  const verify = useMutation({
    mutationFn: async (): Promise<MfaEnableResponse> => {
      if (enrolling) return enableMfa(code.trim(), pending?.mfaToken)
      if (!pending) throw new Error('Missing MFA challenge')
      return { auth: await challengeMfa(pending.mfaToken, code.trim()), recoveryCodes: [] }
    },
    onSuccess: (response) => {
      acceptSession(response.auth)
      setCode('')
      if (response.recoveryCodes.length) setRecovery(response.recoveryCodes)
      else onAuthenticated()
    },
  })
  const busy = setup.isPending || verify.isPending
  const error = setup.error ?? verify.error
  const validCode = recoveryMode
    ? /^[0-9a-fA-F]{8}$/.test(code.trim())
    : /^[0-9]{6}$/.test(code.trim())

  if (recovery) {
    return (
      <section className={styles.panel} aria-labelledby="mfa-recovery-heading">
        <h2 id="mfa-recovery-heading">{t('recoveryTitle')}</h2>
        <p>{t('recoveryDescription')}</p>
        <ul className={styles.codes}>
          {recovery.map((item) => (
            <li key={item}>
              <code>{item}</code>
            </li>
          ))}
        </ul>
        <button type="button" className={styles.primary} onClick={onAuthenticated}>
          {t('savedCodes')}
        </button>
      </section>
    )
  }

  return (
    <section className={styles.panel} aria-labelledby="mfa-heading" aria-busy={busy}>
      <h2 id="mfa-heading">{enrolling ? t('enrollTitle') : t('title')}</h2>
      <p>{enrolling ? t('enrollDescription') : t('description')}</p>
      {enrolling && !setup.data ? (
        <button
          type="button"
          className={styles.primary}
          disabled={busy}
          onClick={() => setup.mutate()}
        >
          {setup.isPending ? t('working') : t('startSetup')}
        </button>
      ) : null}
      {setup.data ? (
        <>
          <label htmlFor="mfa-secret">{t('manualKey')}</label>
          <input id="mfa-secret" className={styles.input} readOnly value={setup.data.secret} />
          <a className={styles.link} href={setup.data.otpauthUri}>
            {t('openAuthenticator')}
          </a>
          <details>
            <summary>{t('showUri')}</summary>
            <code className={styles.uri}>{setup.data.otpauthUri}</code>
          </details>
        </>
      ) : null}
      {!enrolling || setup.data ? (
        <form
          className={styles.panel}
          onSubmit={(event) => {
            event.preventDefault()
            if (validCode) verify.mutate()
          }}
        >
          <label htmlFor="mfa-code">{recoveryMode ? t('recoveryCode') : t('code')}</label>
          <input
            id="mfa-code"
            className={styles.input}
            value={code}
            onChange={(event) => setCode(event.target.value)}
            autoComplete="one-time-code"
            inputMode={recoveryMode ? 'text' : 'numeric'}
            maxLength={recoveryMode ? 8 : 6}
            disabled={busy}
          />
          <button className={styles.primary} type="submit" disabled={busy || !validCode}>
            {busy ? t('working') : t('verify')}
          </button>
        </form>
      ) : null}
      {error ? (
        <p className={styles.error} role="alert">
          {resolveApiErrorMessage(error, translate)}
        </p>
      ) : null}
      {!enrolling ? (
        <button
          type="button"
          className={styles.secondary}
          disabled={busy}
          onClick={() => {
            setRecoveryMode(!recoveryMode)
            setCode('')
            verify.reset()
          }}
        >
          {recoveryMode ? t('useAuthenticator') : t('useRecovery')}
        </button>
      ) : null}
      <button type="button" className={styles.secondary} disabled={busy} onClick={onCancel}>
        {pending ? t('backToLogin') : t('cancel')}
      </button>
    </section>
  )
}
