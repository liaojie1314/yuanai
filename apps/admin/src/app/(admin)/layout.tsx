import type { ReactNode } from 'react'
import { AdminShell } from '@/components/AdminShell'

/** 所有后台深链复用同一权限守卫。 */
export default function AdminLayout({ children }: { children: ReactNode }): ReactNode {
  return <AdminShell>{children}</AdminShell>
}
