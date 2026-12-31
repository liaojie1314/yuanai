import type { ReactNode } from 'react'

const PATHS = {
  overview: 'M3 3h7v7H3z M14 3h7v7h-7z M3 14h7v7H3z M14 14h7v7h-7z',
  users:
    'M16 21v-2a4 4 0 0 0-4-4H6a4 4 0 0 0-4 4v2 M16 3a4 4 0 0 1 0 8 M22 21v-2a4 4 0 0 0-3-3.87 M13 7a4 4 0 1 1-8 0 4 4 0 0 1 8 0',
  tenants: 'M4 21V5l8-3v19 M12 8h8v13 M2 21h20 M8 7v1 M8 11v1 M8 15v1 M16 12v1 M16 16v1',
  runs: 'M8 5v14l11-7z',
  approvals: 'M9 3H5a2 2 0 0 0-2 2v14a2 2 0 0 0 2 2h14a2 2 0 0 0 2-2v-4 M9 12l3 3L22 5',
  tools: 'M14.7 6.3a5 5 0 0 0-6.4 6.4L3 18a2.1 2.1 0 0 0 3 3l5.3-5.3a5 5 0 0 0 6.4-6.4L14 13l-3-3z',
  nodes: 'M3 3h18v13H3z M8 21h8 M12 16v5',
  models: 'M12 3l10 5-10 5L2 8z M2 12l10 5 10-5 M2 16l10 5 10-5',
  cost: 'M3 3v18h18 M7 14v3 M12 9v8 M17 5v12',
  automations: 'M13 2 3 14h8l-1 8 11-12h-8z',
  queues: 'M4 5h16 M4 12h16 M4 19h16 M8 3v4 M16 10v4 M10 17v4',
  safety: 'M12 3 3 7v5c0 5 9 10 9 10s9-5 9-10V7z M12 8v5 M12 17h.01',
  audit: 'M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z M14 2v6h6 M8 13h8 M8 17h5',
  flags: 'M4 22V3 M4 4c4-4 8 4 16 0v11c-8 4-12-4-16 0',
  health: 'M2 12h5l3-9 4 18 3-9h5',
  sun: 'M12 3V1 M12 23v-2 M3 12H1 M23 12h-2 M4.2 4.2l1.4 1.4 M18.4 18.4l1.4 1.4 M4.2 19.8l1.4-1.4 M18.4 5.6l1.4-1.4 M17 12a5 5 0 1 1-10 0 5 5 0 0 1 10 0',
  moon: 'M20.9 13A9 9 0 0 1 11 3.1 9 9 0 1 0 20.9 13z',
  system: 'M3 3h18v13H3z M8 21h8 M12 16v5',
  language: 'M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0 M3 12h18 M12 3a18 18 0 0 1 0 18 18 18 0 0 1 0-18',
  check: 'M5 12l4 4L19 6',
  logout: 'M9 3H5v18h4 M14 8l5 4-5 4 M9 12h12',
  chevron: 'M9 5l7 7-7 7',
} as const

/** 后台使用与 Web 一致的细线图标尺度，图标继承语义文字色。 */
export function Icon({ name, size = 18 }: { name: keyof typeof PATHS; size?: number }): ReactNode {
  return (
    <svg
      width={size}
      height={size}
      viewBox="0 0 24 24"
      fill="none"
      stroke="currentColor"
      strokeWidth={1.7}
      strokeLinecap="round"
      strokeLinejoin="round"
      aria-hidden="true"
    >
      <path d={PATHS[name]} />
    </svg>
  )
}
