import type {
  AuthResponse,
  AuthResult,
  MfaEnableResponse,
  MfaRequiredResponse,
  MfaSetupResponse,
  User,
  UserStats,
} from '@yuanai/types'
import { apiClient } from './client.js'

/** 邮箱登录 */
export async function login(email: string, password: string): Promise<AuthResponse> {
  return requireAuthResponse(await loginWithMfa(email, password))
}

/**
 * 主认证成功但还需两步验证；旧客户端通过错误合同保持登录态安全。
 * @param pending 用途受限的质询响应，凭据只能在内存使用
 */
export class MfaRequiredError extends Error {
  readonly code = 'MFA_REQUIRED'
  constructor(readonly pending: MfaRequiredResponse) {
    super('Complete two-step verification in the web app.')
    this.name = 'MfaRequiredError'
  }
}

/**
 * 区分用途受限的 MFA 响应与普通会话。
 * @param response 后端认证响应
 * @returns 是否需要先完成两步验证
 */
export function isMfaRequired(response: AuthResult): response is MfaRequiredResponse {
  return 'mfaRequired' in response && response.mfaRequired
}

/**
 * 保留旧三端 AuthResponse 合同，质询响应通过可处理错误返回。
 * @param response 后端认证响应
 * @returns 可安全写入登录状态的普通会话
 */
export function requireAuthResponse(response: AuthResult): AuthResponse {
  if (isMfaRequired(response)) throw new MfaRequiredError(response)
  return response
}

/**
 * 邮箱密码认证，支持 Web 继续完成两步验证。
 * @param email 邮箱
 * @param password 密码
 * @returns 普通会话或用途受限的 MFA 质询
 */
export async function loginWithMfa(email: string, password: string): Promise<AuthResult> {
  const res = await apiClient.post<AuthResult>('/auth/login', { email, password })
  return res.data
}

/**
 * 用 TOTP 或恢复码完成短时登录质询。
 * @param mfaToken 主认证返回的短时令牌
 * @param code 六位验证码或一次性恢复码
 * @returns 经过 MFA 的正式会话
 */
export async function challengeMfa(mfaToken: string, code: string): Promise<AuthResponse> {
  const res = await apiClient.post<AuthResponse>('/auth/mfa/challenge', { mfaToken, code })
  return res.data
}

/**
 * 获取首次绑定信息；已有会话使用默认认证头。
 * @param enrollmentToken 首次管理员绑定的短时令牌，可省略
 * @returns 只在内存展示的验证器密钥和 URI
 */
export async function setupMfa(enrollmentToken?: string): Promise<MfaSetupResponse> {
  const config = enrollmentToken
    ? { headers: { Authorization: `Bearer ${enrollmentToken}` }, _mfaEnrollment: true }
    : undefined
  const res = await apiClient.post<MfaSetupResponse>('/auth/mfa/setup', undefined, config)
  return res.data
}

/**
 * 验证首码并启用两步验证。
 * @param code 验证器显示的六位验证码
 * @param enrollmentToken 首次管理员绑定的短时令牌，可省略
 * @returns 一次性恢复码和正式会话，恢复码不得持久化到登录 store
 */
export async function enableMfa(
  code: string,
  enrollmentToken?: string
): Promise<MfaEnableResponse> {
  const config = enrollmentToken
    ? { headers: { Authorization: `Bearer ${enrollmentToken}` }, _mfaEnrollment: true }
    : undefined
  const res = await apiClient.post<MfaEnableResponse>('/auth/mfa/verify', { code }, config)
  return res.data
}

/**
 * 用未使用的验证码关闭普通用户两步验证。
 * @param code 验证器显示的六位验证码
 */
export async function disableMfa(code: string): Promise<void> {
  await apiClient.delete('/auth/mfa', { data: { code } })
}

/** 注册新账号 */
export async function register(
  email: string,
  password: string,
  username: string,
  verifyCode: string
): Promise<AuthResponse> {
  const res = await apiClient.post<AuthResult>('/auth/register', {
    email,
    password,
    username,
    verifyCode,
  })
  return requireAuthResponse(res.data)
}

/** 邮箱验证码使用场景 */
export type VerifyCodeScene = 'register' | 'reset_password' | 'change_email'

/** 请求向邮箱发送 6 位数字验证码 */
export async function sendVerifyCode(
  email: string,
  scene: VerifyCodeScene = 'register'
): Promise<void> {
  await apiClient.post('/auth/send-verify-code', { email, scene })
}

/** 用邮箱验证码重置密码 */
export async function resetPassword(
  email: string,
  verifyCode: string,
  newPassword: string
): Promise<void> {
  await apiClient.post('/auth/reset-password', { email, verifyCode, newPassword })
}

/**
 * 使用桌面 OAuth 自定义协议带回的一次性授权码交换登录会话。
 * @param code 后端签发的短时、一次性 authorization code
 * @returns 包含用户与 access/refresh token 的认证响应
 */
export async function exchangeDesktopOAuthCode(code: string): Promise<AuthResponse> {
  const res = await apiClient.post<AuthResult>('/auth/desktop/exchange', { code })
  return requireAuthResponse(res.data)
}

/**
 * 用原生 Google Sign-In SDK 返回的 id_token 交换本站登录会话。
 *
 * 后端 `POST /auth/google/native` 会校验 id_token 的签名 / iss / exp / aud，
 * 再按 googleId → email 顺序关联或新建账号。
 * @param idToken 原生 SDK 返回的 Google ID token（JWS compact 形式）
 * @returns 包含用户与 access/refresh token 的认证响应
 */
export async function loginWithGoogleIdToken(idToken: string): Promise<AuthResponse> {
  const res = await apiClient.post<AuthResult>('/auth/google/native', { idToken })
  return requireAuthResponse(res.data)
}

/** 退出登录 */
export async function logout(): Promise<void> {
  await apiClient.post('/auth/logout')
}

/** 刷新 access_token */
export async function refreshAccessToken(token: string): Promise<{ access_token: string }> {
  const res = await apiClient.post<{ access_token: string }>('/auth/refresh', {
    refresh_token: token,
  })
  return res.data
}

/** 获取当前用户信息 */
export async function getMe(): Promise<User> {
  const res = await apiClient.get<User>('/auth/me')
  return res.data
}

/**
 * 用显式 token 拉取用户信息 —— 供 OAuth 回调页在还没写入 auth store 前，
 * 用刚拿到的 access_token 补齐 user 数据。
 */
export async function getMeWithToken(accessToken: string): Promise<User> {
  const res = await apiClient.get<User>('/auth/me', {
    headers: { Authorization: `Bearer ${accessToken}` },
  })
  return res.data
}

/** 更新当前用户资料 */
export async function updateMe(data: {
  username?: string
  avatarUrl?: string
  bio?: string
}): Promise<User> {
  const res = await apiClient.patch<User>('/auth/me', data)
  return res.data
}

/** 用户偏好设置 */
export interface UserPreferences {
  theme: 'auto' | 'light' | 'dark'
  fontSize: 'small' | 'medium' | 'large'
  density: 'compact' | 'standard' | 'loose'
  timeFormat: '24h' | '12h'
  dateFormat: 'ymd' | 'mdy' | 'dmy'
  language: string
}

/** 获取当前用户偏好设置 */
export async function getMyPreferences(): Promise<UserPreferences> {
  const res = await apiClient.get<UserPreferences>('/auth/me/preferences')
  return res.data
}

/** 更新当前用户偏好设置（任意子集） */
export async function updateMyPreferences(
  data: Partial<UserPreferences>
): Promise<UserPreferences> {
  const res = await apiClient.patch<UserPreferences>('/auth/me/preferences', data)
  return res.data
}

/** 修改邮箱（需要新邮箱验证码） */
export async function changeEmail(newEmail: string, verifyCode: string): Promise<User> {
  const res = await apiClient.patch<User>('/auth/me/email', {
    newEmail,
    verifyCode,
  })
  return res.data
}

/** 一次清空当前用户的所有会话 */
export async function clearAllConversations(): Promise<{ deleted: number }> {
  const res = await apiClient.delete<{ deleted: number }>('/chat/conversations')
  return res.data
}

/** 获取当前用户使用统计（后端 pydantic to_camel → 直接返回 camelCase） */
export async function getMyStats(): Promise<UserStats> {
  const res = await apiClient.get<UserStats>('/auth/me/stats')
  return res.data
}

/** 修改密码 */
export async function changePassword(oldPassword: string, newPassword: string): Promise<void> {
  await apiClient.patch('/auth/me/password', {
    old_password: oldPassword,
    new_password: newPassword,
  })
}

/** 注销账号 */
export async function deleteMe(): Promise<void> {
  await apiClient.delete('/auth/me')
}

/** 解绑当前账号的 GitHub 关联；返回更新后的用户信息 */
export async function unlinkGithub(): Promise<User> {
  const res = await apiClient.delete<User>('/auth/me/github')
  return res.data
}

/** 解绑当前账号的 Google 关联；返回更新后的用户信息 */
export async function unlinkGoogle(): Promise<User> {
  const res = await apiClient.delete<User>('/auth/me/google')
  return res.data
}

/** 上传头像，返回更新后的用户信息 */
export async function uploadAvatar(file: File): Promise<User> {
  const formData = new FormData()
  formData.append('file', file)
  const res = await apiClient.post<User>('/auth/me/avatar', formData, {
    headers: { 'Content-Type': 'multipart/form-data' },
  })
  return res.data
}
