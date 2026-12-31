'use client'

import { useEffect, useId, useRef, useState } from 'react'
import type { ReactNode } from 'react'

import { Icon } from './Icon'

interface MenuOption {
  value: string
  label: string
  icon?: 'sun' | 'moon' | 'system'
}

/** 轻量选择菜单：按键移动、Escape 归还焦点、点击外部关闭。 */
export function DisplayMenu({
  label,
  icon,
  value,
  options,
  onSelect,
}: {
  label: string
  icon: 'sun' | 'moon' | 'system' | 'language'
  value: string
  options: MenuOption[]
  onSelect: (value: string) => void
}): ReactNode {
  const [open, setOpen] = useState(false)
  const root = useRef<HTMLDivElement>(null)
  const trigger = useRef<HTMLButtonElement>(null)
  const menu = useRef<HTMLDivElement>(null)
  const id = useId()
  function close(restore = false): void {
    setOpen(false)
    if (restore) trigger.current?.focus()
  }
  useEffect(() => {
    if (!open) return
    const selected = menu.current?.querySelector<HTMLButtonElement>('[aria-checked="true"]')
    selected?.focus()
    function outside(event: PointerEvent): void {
      if (event.target instanceof Node && !root.current?.contains(event.target)) setOpen(false)
    }
    document.addEventListener('pointerdown', outside)
    return () => document.removeEventListener('pointerdown', outside)
  }, [open])
  return (
    <div
      className="display-menu"
      ref={root}
      onBlur={(event) => {
        if (
          event.relatedTarget instanceof Node &&
          !event.currentTarget.contains(event.relatedTarget)
        )
          close()
      }}
    >
      <button
        ref={trigger}
        className="icon-button"
        type="button"
        aria-label={label}
        title={label}
        aria-haspopup="menu"
        aria-expanded={open}
        aria-controls={open ? id : undefined}
        onClick={() => setOpen(!open)}
        onKeyDown={(event) => {
          if (event.key === 'ArrowDown' || event.key === 'ArrowUp') {
            event.preventDefault()
            setOpen(true)
          }
        }}
      >
        <Icon name={icon} />
      </button>
      {open ? (
        <div
          id={id}
          ref={menu}
          role="menu"
          aria-label={label}
          className="display-menu-panel"
          onKeyDown={(event) => {
            if (event.key === 'Escape') {
              event.preventDefault()
              close(true)
              return
            }
            if (!['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) return
            event.preventDefault()
            const items = Array.from(
              event.currentTarget.querySelectorAll<HTMLButtonElement>('[role="menuitemradio"]')
            )
            const index = items.findIndex((item) => item === document.activeElement)
            const next =
              event.key === 'Home'
                ? 0
                : event.key === 'End'
                  ? items.length - 1
                  : (index + (event.key === 'ArrowDown' ? 1 : -1) + items.length) % items.length
            items[next]?.focus()
          }}
        >
          <p className="display-menu-label">{label}</p>
          {options.map((option) => (
            <button
              key={option.value}
              role="menuitemradio"
              type="button"
              tabIndex={-1}
              aria-checked={value === option.value}
              onClick={() => {
                onSelect(option.value)
                close(true)
              }}
            >
              {option.icon ? <Icon name={option.icon} size={16} /> : null}
              <span>{option.label}</span>
              {value === option.value ? <Icon name="check" size={15} /> : null}
            </button>
          ))}
        </div>
      ) : null}
    </div>
  )
}
