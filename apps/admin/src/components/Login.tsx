'use client'

import { useState } from 'react'
import type { FormEvent, ReactNode } from 'react'
import { useRouter } from 'next/navigation'
import { useTranslations } from 'next-intl'
import { challengeMfa, enableMfa, isMfaRequired, loginWithMfa, setupMfa } from '@yuanai/core/api'
import { useAuthStore } from '@yuanai/core/stores'
import type {
  AuthResponse,
  MfaEnableResponse,
  MfaRequiredResponse,
  MfaSetupResponse,
} from '@yuanai/types'
import { Button } from '@yuanai/ui'

import { DisplayControls, ErrorNotice } from './Controls'

/** 独立后台完成密码、MFA 质询、首次绑定与恢复码交付。 */
export function Login(): ReactNode {
  const t = useTranslations('auth')
  const router = useRouter()
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [code, setCode] = useState('')
  const [pending, setPending] = useState<MfaRequiredResponse | null>(null)
  const [setup, setSetup] = useState<MfaSetupResponse | null>(null)
  const [recovery, setRecovery] = useState<MfaEnableResponse | null>(null)
  const [saved, setSaved] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<unknown>(null)
  function complete(auth: AuthResponse): void {
    useAuthStore.getState().setAuth(auth.user, auth.access_token, auth.refresh_token)
    setPassword('')
    setCode('')
    setSetup(null)
    setPending(null)
    setRecovery(null)
    router.replace('/overview')
  }
  async function submit(event: FormEvent): Promise<void> {
    event.preventDefault()
    setBusy(true)
    setError(null)
    try {
      if (!pending) {
        const result = await loginWithMfa(email, password)
        setPassword('')
        if (isMfaRequired(result)) {
          setPending(result)
          if (result.enrollmentRequired) setSetup(await setupMfa(result.mfaToken))
        } else complete(result)
      } else if (pending.enrollmentRequired) {
        setRecovery(await enableMfa(code.trim(), pending.mfaToken))
        setCode('')
        setSetup(null)
      } else complete(await challengeMfa(pending.mfaToken, code.trim()))
    } catch (failure) {
      setError(failure)
    } finally {
      setBusy(false)
    }
  }
  async function regenerateSetup(): Promise<void> {
    if (!pending) return
    setBusy(true)
    setError(null)
    try {
      setSetup(await setupMfa(pending.mfaToken))
    } catch (failure) {
      setError(failure)
    } finally {
      setBusy(false)
    }
  }
  function reset(): void {
    setPending(null)
    setSetup(null)
    setRecovery(null)
    setCode('')
    setError(null)
    setSaved(false)
  }
  return (
    <main className="auth-page">
      <section className="auth-panel">
        <div className="auth-tools">
          <DisplayControls />
        </div>
        <h1>
          {recovery
            ? t('codes')
            : pending
              ? pending.enrollmentRequired
                ? t('binding')
                : t('verification')
              : t('title')}
        </h1>
        <p className="muted">
          {recovery
            ? t('codesHelp')
            : pending?.enrollmentRequired
              ? t('bindingHelp')
              : t('subtitle')}
        </p>
        {error ? <ErrorNotice error={error} /> : null}
        {recovery ? (
          <>
            <div className="recovery-codes">
              {recovery.recoveryCodes.map((value) => (
                <code key={value}>{value}</code>
              ))}
            </div>
            <div className="form-fields">
              <label className="check">
                <input
                  type="checkbox"
                  checked={saved}
                  onChange={(event) => setSaved(event.target.checked)}
                />
                {t('saved')}
              </label>
            </div>
            <Button disabled={!saved} onClick={() => complete(recovery.auth)}>
              {t('continue')}
            </Button>
          </>
        ) : (
          <form
            onSubmit={(event) => {
              void submit(event)
            }}
          >
            <div className="form-fields">
              {!pending ? (
                <>
                  <label>
                    {t('email')}
                    <input
                      type="email"
                      autoComplete="username"
                      required
                      value={email}
                      onChange={(event) => setEmail(event.target.value)}
                    />
                  </label>
                  <label>
                    {t('password')}
                    <input
                      type="password"
                      autoComplete="current-password"
                      required
                      value={password}
                      onChange={(event) => setPassword(event.target.value)}
                    />
                  </label>
                </>
              ) : (
                <>
                  {pending.enrollmentRequired && !setup ? (
                    <Button
                      type="button"
                      loading={busy}
                      onClick={() => {
                        void regenerateSetup()
                      }}
                    >
                      {t('setup')}
                    </Button>
                  ) : null}
                  {setup ? (
                    <label>
                      {t('secret')}
                      <input readOnly value={setup.secret} />
                    </label>
                  ) : null}
                  <label>
                    {t('code')}
                    <input
                      autoComplete="one-time-code"
                      required
                      value={code}
                      onChange={(event) => setCode(event.target.value)}
                    />
                  </label>
                </>
              )}
            </div>
            <Button
              type="submit"
              loading={busy}
              disabled={Boolean(pending?.enrollmentRequired && !setup)}
            >
              {pending ? (pending.enrollmentRequired ? t('enable') : t('verify')) : t('login')}
            </Button>
            {pending ? (
              <Button type="button" variant="ghost" onClick={reset} disabled={busy}>
                {t('back')}
              </Button>
            ) : null}
          </form>
        )}
      </section>
    </main>
  )
}
