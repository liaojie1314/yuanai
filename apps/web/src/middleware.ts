import { NextResponse } from 'next/server'
import type { NextRequest } from 'next/server'

/**
 * 私有页面缺少会话标记时返回登录页；实际身份与权限仍由后端验证。
 * 中间件必须与 src/app 同级，才能被 Next.js 发现。
 */
export function middleware(request: NextRequest): NextResponse {
  const { pathname, search } = request.nextUrl

  // 聊天首页保留访客空态，已有会话仍需登录。
  if (pathname === '/chat') {
    return NextResponse.next()
  }

  const auth = request.cookies.get('yuanai-auth')
  if (!auth?.value) {
    const loginUrl = new URL('/login', request.url)
    loginUrl.searchParams.set('from', pathname + search)
    return NextResponse.redirect(loginUrl)
  }

  return NextResponse.next()
}

export const config = {
  matcher: ['/agent/:path*', '/settings/:path*', '/chat/:path*'],
}
