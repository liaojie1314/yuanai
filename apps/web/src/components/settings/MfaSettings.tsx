'use client'

import { useMutation, useQueryClient } from '@tanstack/react-query'
import { useState, type JSX } from 'react'
import { disableMfa } from '@yuanai/core/api'
import { useCurrentUser } from '@yuanai/core/hooks'
import { getPlatformAdapter } from '@yuanai/core/platform'

import { MfaPanel } from '@/components/auth/MfaPanel'
import { useTranslations } from '@/i18n/client'
import { resolveApiErrorMessage } from '@/lib/apiError'
import styles from '../auth/MfaPanel.module.css'

/**
 * 账号安全中的两步验证入口，管理员只允许查看已绑定状态。
 * @returns 普通用户启用、恢复码保存和禁用流程
 */
export function MfaSettings(): JSX.Element | null {
  const t = useTranslations('mfa')
  const translate = useTranslations()
  const current = useCurrentUser().data
  const qc = useQueryClient()
  const [mode, setMode] = useState<'idle' | 'enable' | 'disable'>('idle')
  const [code, setCode] = useState('')
  const disable = useMutation({
    mutationFn: () => disableMfa(code),
    onSuccess: () => {
      setMode('idle')
      setCode('')
      void qc.invalidateQueries({ queryKey: ['me'] })
    },
  })
  if (!current) return null
  const mandatory =
    current.role === 'operator' ||
    current.role === 'security_admin' ||
    current.role === 'platform_admin'
  return (
    <div className="st-blk">
      <div className="st-blk-hd">
        <h3 className="st-blk-title">{t('settingsTitle')}</h3>
      </div>
      {mode === 'enable' ? (
        <div style={{ padding: 16 }}>
          <MfaPanel
            remember={getPlatformAdapter().isAuthRemembered?.() ?? true}
            onAuthenticated={() => setMode('idle')}
            onCancel={() => setMode('idle')}
          />
        </div>
      ) : mode === 'disable' ? (
        <form
          className={styles.panel}
          style={{ padding: 16 }}
          onSubmit={(event) => {
            event.preventDefault()
            if (/^[0-9]{6}$/.test(code)) disable.mutate()
          }}
        >
          <p>{t('disableDescription')}</p>
          <label htmlFor="mfa-disable-code">{t('code')}</label>
          <input
            id="mfa-disable-code"
            className={styles.input}
            inputMode="numeric"
            autoComplete="one-time-code"
            value={code}
            maxLength={6}
            onChange={(event) => setCode(event.target.value)}
            disabled={disable.isPending}
          />
          {disable.error ? (
            <p className={styles.error} role="alert">
              {resolveApiErrorMessage(disable.error, translate)}
            </p>
          ) : null}
          <button
            className={styles.primary}
            type="submit"
            disabled={disable.isPending || !/^[0-9]{6}$/.test(code)}
          >
            {t('disable')}
          </button>
          <button
            className={styles.secondary}
            type="button"
            disabled={disable.isPending}
            onClick={() => {
              setMode('idle')
              setCode('')
              disable.reset()
            }}
          >
            {t('cancel')}
          </button>
        </form>
      ) : (
        <div className="st-row">
          <span className="st-row-val">{current.mfaEnabled ? t('enabled') : t('disabled')}</span>
          {mandatory ? (
            <span className="st-row-muted">{t('required')}</span>
          ) : (
            <button
              type="button"
              className="st-btn-link"
              onClick={() => {
                setMode(current.mfaEnabled ? 'disable' : 'enable')
                disable.reset()
              }}
            >
              {current.mfaEnabled ? t('disable') : t('enable')}
            </button>
          )}
        </div>
      )}
    </div>
  )
}
