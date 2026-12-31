import { redirect } from 'next/navigation'

/** 后台根路径进入总览。 */
export default function Home(): never {
  redirect('/overview')
}
