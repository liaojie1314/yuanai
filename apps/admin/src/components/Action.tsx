'use client'

import { useQueryClient } from '@tanstack/react-query'
import { useAdminSession } from '@yuanai/core/hooks'
import { Button } from '@yuanai/ui'
import { useTranslations } from 'next-intl'
import { useEffect, useId, useRef, useState } from 'react'
import type { ReactNode } from 'react'

import { ErrorNotice } from './Controls'

/** 操作能力来自真实管理会话。 */
export function usePermission(permission: string): boolean {
  return useAdminSession().data?.permissions.includes(permission) ?? false
}

/** 原生模态对话框提供焦点约束、Escape 和操作前确认。 */
export function Action({
  label,
  target,
  permission,
  children,
  onConfirm,
  disabled = false,
  danger = false,
}: {
  label: string
  target: string
  permission: string
  children?: ReactNode
  onConfirm: (form: FormData) => Promise<unknown>
  disabled?: boolean
  danger?: boolean
}): ReactNode {
  const allowed = usePermission(permission)
  const t = useTranslations('common')
  const [open, setOpen] = useState(false)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<unknown>(null)
  const [success, setSuccess] = useState(false)
  const dialog = useRef<HTMLDialogElement>(null)
  const trigger = useRef<HTMLButtonElement>(null)
  const titleId = useId()
  const client = useQueryClient()
  useEffect(() => {
    if (open) dialog.current?.showModal()
  }, [open])
  function close(): void {
    dialog.current?.close()
    setOpen(false)
    trigger.current?.focus()
  }
  async function submit(form: HTMLFormElement): Promise<void> {
    setBusy(true)
    setError(null)
    try {
      await onConfirm(new FormData(form))
      await client.invalidateQueries({ queryKey: ['admin'] })
      setSuccess(true)
      close()
    } catch (failure) {
      setError(failure)
      await client.invalidateQueries({ queryKey: ['admin'] })
    } finally {
      setBusy(false)
    }
  }
  if (!allowed) return null
  return (
    <>
      <Button
        type="button"
        variant={danger ? 'danger' : 'secondary'}
        size="sm"
        disabled={disabled}
        onClick={(event) => {
          trigger.current = event.currentTarget
          setOpen(true)
          setError(null)
          setSuccess(false)
        }}
      >
        {label}
      </Button>
      {success ? (
        <span role="status" className="status success">
          {t('success')}
        </span>
      ) : null}
      {open ? (
        <dialog
          ref={dialog}
          aria-labelledby={titleId}
          onCancel={(event) => {
            event.preventDefault()
            if (!busy) close()
          }}
        >
          <h2 id={titleId}>
            {label} · {target}
          </h2>
          <p className="muted">{t('confirmHelp')}</p>
          <form
            onSubmit={(event) => {
              event.preventDefault()
              void submit(event.currentTarget)
            }}
          >
            <div className="form-fields">{children}</div>
            {error ? <ErrorNotice error={error} /> : null}
            <div className="dialog-actions">
              <Button type="button" variant="ghost" disabled={busy} onClick={close}>
                {t('cancel')}
              </Button>
              <Button type="submit" loading={busy} variant={danger ? 'danger' : 'primary'}>
                {t('confirm')}
              </Button>
            </div>
          </form>
        </dialog>
      ) : null}
    </>
  )
}

/** 读取文本表单值，保持未填字段为空串。 */
export function formText(form: FormData, key: string): string {
  const value = form.get(key)
  return typeof value === 'string' ? value.trim() : ''
}

/** 将显式清空的数字字段提交为 null。 */
export function formNumber(form: FormData, key: string): number | null {
  const value = formText(form, key)
  return value === '' ? null : Number(value)
}

/** 空白名单可明确清除；非空值按逗号分隔。 */
export function formList(form: FormData, key: string): string[] | null {
  const value = formText(form, key)
  return value
    ? value
        .split(',')
        .map((item) => item.trim())
        .filter(Boolean)
    : null
}
