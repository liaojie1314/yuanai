import type { Metadata } from 'next'
import type { ReactNode } from 'react'
import { Providers } from '@/components/Providers'
import './globals.css'

/** 后台窗口标题。 */
export const metadata: Metadata = { title: 'YuanAI Admin' }

/** 独立后台的应用根布局。 */
export default function RootLayout({ children }: { children: ReactNode }): ReactNode {
  return (
    <html lang="zh-CN" suppressHydrationWarning>
      <body>
        <Providers>{children}</Providers>
      </body>
    </html>
  )
}
