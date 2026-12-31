"""三方登录（GitHub / Google）编排。

流程（以 GitHub 为例，Google 同构）：
  1. 前端 GET `/api/v1/auth/{provider}` → 后端生成随机 state，写 Redis 5 分钟过期，
     302 到 provider 的 authorize URL；
  2. 用户授权后，provider 302 到后端 `/{provider}/callback?code&state`；
  3. 后端校验 state，POST token endpoint 换 access_token，再拉取用户资料；
  4. 依据 `{provider}_id` / email 关联或新建本地用户，签发 JWT，
     302 回前端 `/oauth/callback?access_token=...&refresh_token=...&expires_in=...`。

若前端已配置 `web_app_url`，回跳会包含短生命 access_token（默认 15 分钟）和 refresh_token（30 天）。
前端 callback 页面读取 URL 参数写入 auth store 后立即 replaceState 清 URL。

账号关联对所有 provider 一致：先按 `{provider}_id` 命中直接登录；否则按 email 命中则
补写 `{provider}_id` 完成关联；都没有则新建 OAuth-only 用户（`hashed_password=None`）。
"""

from __future__ import annotations

import re
import secrets
import time
import uuid
from typing import Any, cast
from urllib.parse import urlencode

import httpx
from jose import JWTError, jwt
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import settings
from app.core.redis import redis_client
from app.models.user import User
from app.schemas.auth import AuthResponse, AuthResult, MfaRequiredResponse
from app.services.governance.tenant_service import ensure_personal_tenant

# ── GitHub 常量 ──────────────────────────────────────
GITHUB_AUTHORIZE_URL = "https://github.com/login/oauth/authorize"
GITHUB_TOKEN_URL = "https://github.com/login/oauth/access_token"
GITHUB_API_USER = "https://api.github.com/user"
GITHUB_API_EMAILS = "https://api.github.com/user/emails"

# ── Google 常量 ──────────────────────────────────────
GOOGLE_AUTHORIZE_URL = "https://accounts.google.com/o/oauth2/v2/auth"
GOOGLE_TOKEN_URL = "https://oauth2.googleapis.com/token"
GOOGLE_API_USERINFO = "https://openidconnect.googleapis.com/v1/userinfo"
# 原生 Sign-In 返回的 id_token 用这组公钥验签
GOOGLE_JWKS_URL = "https://www.googleapis.com/oauth2/v3/certs"
# Google id_token 的 iss 两种写法都合法
GOOGLE_ISSUERS = ("https://accounts.google.com", "accounts.google.com")
# JWKS 缓存 1 小时：Google 证书轮换留有数小时重叠期，1 小时足以跟上且避免每次登录都发请求
_JWKS_TTL_SECONDS = 60 * 60
# (过期时刻 monotonic 秒, JWKS)
_google_jwks_cache: tuple[float, dict[str, Any]] | None = None

# state 生存期：5 分钟足以覆盖用户授权耗时，避免 Redis 长期堆积
_STATE_TTL_SECONDS = 5 * 60
_DESKTOP_CODE_TTL_SECONDS = 60


def _state_key(provider: str, state: str) -> str:
    """按 provider 隔离 state key，避免跨 provider 串用。"""
    return f"oauth:{provider}:state:{state}"


def _desktop_code_key(code: str) -> str:
    """构造桌面 OAuth 一次性授权码的 Redis key。"""
    return f"oauth:desktop:code:{code}"


class OAuthConfigError(Exception):
    """未配置 provider OAuth credentials —— 端点应返回 503 引导管理员配置。"""


class OAuthFlowError(Exception):
    """OAuth 流程异常（state 非法 / provider 拒绝 / 无邮箱）。"""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _ensure_configured(provider: str) -> None:
    """校验目标 provider 的 client_id / client_secret 均已配置。"""
    if provider == "github":
        ok = bool(settings.github_client_id and settings.github_client_secret)
        detail = "GitHub OAuth 未配置（缺少 GITHUB_CLIENT_ID / GITHUB_CLIENT_SECRET）"
    elif provider == "google":
        ok = bool(settings.google_client_id and settings.google_client_secret)
        detail = "Google OAuth 未配置（缺少 GOOGLE_CLIENT_ID / GOOGLE_CLIENT_SECRET）"
    else:
        raise OAuthConfigError(f"未知的 OAuth provider：{provider}")
    if not ok:
        raise OAuthConfigError(detail)


async def _write_state(provider: str, *, mobile: bool = False, desktop: bool = False) -> str:
    """生成随机 state 写入 Redis（provider 隔离），返回 state 供拼 URL。

    Redis value 存 ``web`` / ``mobile`` / ``desktop``，callback 时据此决定回跳目标。
    """
    state = secrets.token_urlsafe(32)
    flag = "desktop" if desktop else "mobile" if mobile else "web"
    await redis_client.setex(_state_key(provider, state), _STATE_TTL_SECONDS, flag)
    return state


async def _verify_state(provider: str, state: str) -> str | None:
    """一次性校验并删除 state。

    返回 ``\"web\"`` / ``\"mobile\"`` / ``\"desktop\"``；不存在 / 过期 → None。
    兼容历史 value ``\"1\"``（视为 web）。
    """
    key = _state_key(provider, state)
    val = await redis_client.get(key)
    if val is None:
        return None
    await redis_client.delete(key)
    raw = val.decode() if isinstance(val, (bytes, bytearray)) else str(val)
    if raw == "mobile":
        return "mobile"
    if raw == "desktop":
        return "desktop"
    return "web"


# ── GitHub 授权 URL / token / profile ────────────────
async def build_github_authorize_url(*, mobile: bool = False, desktop: bool = False) -> str:
    """生成 GitHub 授权 URL；把 state 写入 Redis 用于 CSRF 校验。"""
    _ensure_configured("github")
    state = await _write_state("github", mobile=mobile, desktop=desktop)
    params = {
        "client_id": settings.github_client_id,
        "redirect_uri": settings.github_redirect_uri,
        # user:email 是拿到 primary email 的最小 scope；read:user 用于取 login/avatar
        "scope": "read:user user:email",
        "state": state,
        "allow_signup": "true",
    }
    return f"{GITHUB_AUTHORIZE_URL}?{urlencode(params)}"


async def _exchange_code_for_token(code: str) -> str:
    """用 authorization code 换 GitHub access_token。

    包裹网络异常为 `OAuthFlowError`（跨境访问 github.com 常出现 ConnectTimeout /
    ReadTimeout / DNS 失败等），让 callback 端点统一走前端错误重定向而非 500。
    """
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(
                GITHUB_TOKEN_URL,
                data={
                    "client_id": settings.github_client_id,
                    "client_secret": settings.github_client_secret,
                    "code": code,
                    "redirect_uri": settings.github_redirect_uri,
                },
                headers={"Accept": "application/json"},
            )
    except httpx.RequestError as e:
        raise OAuthFlowError(
            "OAUTH_NETWORK_ERROR",
            f"无法连接 GitHub 授权服务，请检查网络或代理配置：{type(e).__name__}",
        ) from e
    if resp.status_code != 200:
        raise OAuthFlowError("OAUTH_TOKEN_EXCHANGE_FAILED", "GitHub 拒绝换取访问令牌")
    payload = resp.json()
    token = payload.get("access_token")
    if not token:
        # GitHub 一般用 error / error_description 描述失败，这里合并透传
        detail = payload.get("error_description") or payload.get("error") or "无 access_token"
        raise OAuthFlowError("OAUTH_TOKEN_EXCHANGE_FAILED", f"GitHub 拒绝换取访问令牌：{detail}")
    return cast(str, token)


async def _fetch_github_profile(access_token: str) -> dict[str, str]:
    """拿 GitHub 用户信息 + primary email；返回统一 profile dict（`provider_id` 键）。"""
    headers = {
        "Authorization": f"Bearer {access_token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            user_resp = await client.get(GITHUB_API_USER, headers=headers)
            if user_resp.status_code != 200:
                raise OAuthFlowError("OAUTH_PROFILE_FETCH_FAILED", "无法获取 GitHub 用户信息")
            user = user_resp.json()

            # 若 profile 里已带 primary email 就不必再请求 emails 端点
            email = user.get("email")
            if not email:
                emails_resp = await client.get(GITHUB_API_EMAILS, headers=headers)
                if emails_resp.status_code == 200:
                    for item in emails_resp.json():
                        if item.get("primary") and item.get("verified"):
                            email = item.get("email")
                            break
    except httpx.RequestError as e:
        raise OAuthFlowError(
            "OAUTH_NETWORK_ERROR",
            f"无法连接 GitHub API：{type(e).__name__}",
        ) from e

    if not email:
        raise OAuthFlowError(
            "OAUTH_EMAIL_UNAVAILABLE",
            "GitHub 账号未公开可用邮箱，请在 GitHub 设置里公开 primary email 后重试",
        )
    return {
        "provider_id": str(user["id"]),
        "email": str(email).lower(),
        "login": str(user.get("login") or f"gh{user['id']}"),
        "avatar_url": str(user.get("avatar_url") or ""),
    }


# ── Google 授权 URL / token / profile ────────────────
async def build_google_authorize_url(*, mobile: bool = False, desktop: bool = False) -> str:
    """生成 Google 授权 URL；把 state 写入 Redis 用于 CSRF 校验。"""
    _ensure_configured("google")
    state = await _write_state("google", mobile=mobile, desktop=desktop)
    params = {
        "client_id": settings.google_client_id,
        "redirect_uri": settings.google_redirect_uri,
        "response_type": "code",
        # openid+email+profile 足以拿到 sub / email / name / picture
        "scope": "openid email profile",
        "state": state,
        # 每次都要 refresh 无需求；prompt=select_account 让用户可切换账号
        "access_type": "online",
        "prompt": "select_account",
    }
    return f"{GOOGLE_AUTHORIZE_URL}?{urlencode(params)}"


async def _exchange_google_code_for_token(code: str) -> str:
    """用 authorization code 换 Google access_token。"""
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.post(
                GOOGLE_TOKEN_URL,
                data={
                    "client_id": settings.google_client_id,
                    "client_secret": settings.google_client_secret,
                    "code": code,
                    "redirect_uri": settings.google_redirect_uri,
                    "grant_type": "authorization_code",
                },
                headers={"Accept": "application/json"},
            )
    except httpx.RequestError as e:
        raise OAuthFlowError(
            "OAUTH_NETWORK_ERROR",
            f"无法连接 Google 授权服务，请检查网络或代理配置：{type(e).__name__}",
        ) from e
    if resp.status_code != 200:
        raise OAuthFlowError("OAUTH_TOKEN_EXCHANGE_FAILED", "Google 拒绝换取访问令牌")
    payload = resp.json()
    token = payload.get("access_token")
    if not token:
        detail = payload.get("error_description") or payload.get("error") or "无 access_token"
        raise OAuthFlowError("OAUTH_TOKEN_EXCHANGE_FAILED", f"Google 拒绝换取访问令牌：{detail}")
    return cast(str, token)


async def _fetch_google_profile(access_token: str) -> dict[str, str]:
    """拿 Google OpenID userinfo；返回统一 profile dict（`provider_id` 键）。

    userinfo 端点返回 `sub`（稳定用户 id）、`email`、`email_verified`、`name`、`picture`。
    """
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(
                GOOGLE_API_USERINFO,
                headers={"Authorization": f"Bearer {access_token}"},
            )
    except httpx.RequestError as e:
        raise OAuthFlowError(
            "OAUTH_NETWORK_ERROR",
            f"无法连接 Google API：{type(e).__name__}",
        ) from e
    if resp.status_code != 200:
        raise OAuthFlowError("OAUTH_PROFILE_FETCH_FAILED", "无法获取 Google 用户信息")
    return _google_profile_from_claims(resp.json())


def _google_profile_from_claims(info: dict[str, Any]) -> dict[str, str]:
    """把 Google userinfo 响应 / id_token claims 归一成统一 profile dict。

    两处来源字段同名（`sub` / `email` / `email_verified` / `picture`）。
    未验证邮箱直接拒绝，避免拿到不可信 email 误关联到他人账号。
    """
    sub = info.get("sub")
    email = info.get("email")
    # email_verified 可能是 bool 或字符串 "true"
    verified = info.get("email_verified")
    verified_ok = verified is True or str(verified).lower() == "true"
    if not sub:
        raise OAuthFlowError("OAUTH_PROFILE_FETCH_FAILED", "Google 未返回用户标识")
    if not email or not verified_ok:
        raise OAuthFlowError(
            "OAUTH_EMAIL_UNAVAILABLE",
            "Google 账号邮箱不可用或未验证，无法完成登录",
        )
    return {
        "provider_id": str(sub),
        "email": str(email).lower(),
        # 用邮箱前缀兜底 username base；Google name 常含空格/中文不符合 username 规则
        "login": str(email).split("@", 1)[0],
        "avatar_url": str(info.get("picture") or ""),
    }


# ── 原生 Google Sign-In（移动端 id_token）───────────
def _google_native_audiences() -> set[str]:
    """原生 id_token 允许的 `aud` 集合。

    Android / iOS 原生 Sign-In 拿到的 id_token，其 `aud` 取决于客户端配置：
    配了 serverClientId 时是 **Web** client id，否则是平台自身的 client id。
    因此用 `GOOGLE_NATIVE_CLIENT_IDS`（逗号分隔）登记全部可接受值，
    并始终把 Web 流程用的 `GOOGLE_CLIENT_ID` 一并算进来。
    """
    ids = {item.strip() for item in settings.google_native_client_ids.split(",")}
    ids.add(settings.google_client_id.strip())
    return {item for item in ids if item}


async def _fetch_google_jwks() -> dict[str, Any]:
    """拉取 Google 的 JWKS 公钥集并按 TTL 缓存，供 id_token 验签使用。"""
    global _google_jwks_cache
    now = time.monotonic()
    if _google_jwks_cache is not None and now < _google_jwks_cache[0]:
        return _google_jwks_cache[1]
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            resp = await client.get(GOOGLE_JWKS_URL)
    except httpx.RequestError as e:
        raise OAuthFlowError(
            "OAUTH_NETWORK_ERROR",
            f"无法获取 Google 验签公钥：{type(e).__name__}",
        ) from e
    if resp.status_code != 200:
        raise OAuthFlowError("OAUTH_NETWORK_ERROR", "Google 验签公钥端点返回异常状态")
    jwks: dict[str, Any] = resp.json()
    if not jwks.get("keys"):
        raise OAuthFlowError("OAUTH_NETWORK_ERROR", "Google 验签公钥集为空")
    _google_jwks_cache = (now + _JWKS_TTL_SECONDS, jwks)
    return jwks


async def verify_google_id_token(raw_token: str) -> dict[str, Any]:
    """校验原生 Google Sign-In 返回的 id_token，返回其 claims。

    校验项（任一不满足都抛错，绝不放过）：
    - RS256 签名，公钥取自 Google JWKS；
    - `iss` ∈ {accounts.google.com, https://accounts.google.com}；
    - `exp` 必须存在且未过期（`iat` / `nbf` 由 jose 一并校验）；
    - `aud` 必须命中 `_google_native_audiences()`。
    """
    audiences = _google_native_audiences()
    if not audiences:
        raise OAuthConfigError(
            "Google 原生登录未配置（缺少 GOOGLE_NATIVE_CLIENT_IDS / GOOGLE_CLIENT_ID）"
        )
    jwks = await _fetch_google_jwks()
    try:
        claims: dict[str, Any] = jwt.decode(
            raw_token,
            jwks,
            algorithms=["RS256"],
            issuer=GOOGLE_ISSUERS,
            # aud 允许多个而 jose 只接受单值，这里关掉由下面手工比对；
            # at_hash 需要配套 access_token，原生登录只送 id_token 故跳过。
            options={"verify_aud": False, "verify_at_hash": False, "require_exp": True},
        )
    except JWTError as e:
        raise OAuthFlowError("OAUTH_ID_TOKEN_INVALID", f"Google id_token 校验失败：{e}") from e
    aud = claims.get("aud")
    if not isinstance(aud, str) or aud not in audiences:
        raise OAuthFlowError(
            "OAUTH_ID_TOKEN_INVALID",
            "Google id_token 的 aud 不在允许的客户端 ID 列表内",
        )
    return claims


async def complete_google_native_login(raw_id_token: str, db: AsyncSession) -> AuthResult:
    """原生 Google Sign-In：校验 id_token → 关联/建号 → 签发本站 JWT。

    与 `complete_google_callback` 共用账号关联与 JWT 签发，只是身份来源不同：
    这里直接采信**经签名校验**的 id_token，不需要 state 与 code 交换。
    """
    claims = await verify_google_id_token(raw_id_token)
    profile = _google_profile_from_claims(claims)
    user = await _link_or_create_user("google", profile, db)

    # 复用 auth_service 的 refresh token 写 Redis 逻辑，避免两处代码分叉
    from app.services.auth_service import build_auth_response

    return await build_auth_response(user, db)


async def _link_or_create_user(provider: str, profile: dict[str, str], db: AsyncSession) -> User:
    """按 `{provider}_id` → email 顺序查找账号：找到就关联；都没有就新建。

    `provider` ∈ {"github", "google"}，对应 `User.github_id` / `User.google_id` 列。
    """
    id_column = getattr(User, f"{provider}_id")
    id_attr = f"{provider}_id"
    provider_id = profile["provider_id"]
    email = profile["email"]

    # 1) 已按 provider_id 关联的用户
    user = (await db.execute(select(User).where(id_column == provider_id))).scalar_one_or_none()
    if user:
        return user

    # 2) 邮箱已存在但未关联 → 补写 {provider}_id 完成关联
    user = (await db.execute(select(User).where(User.email == email))).scalar_one_or_none()
    if user:
        setattr(user, id_attr, provider_id)
        # 若原头像为空，用 provider 头像补齐（不覆盖用户自定义头像）
        if not user.avatar_url and profile["avatar_url"]:
            user.avatar_url = profile["avatar_url"]
        await db.commit()
        await db.refresh(user)
        return user

    # 3) 全新用户：邮箱 + provider_id 唯一，hashed_password 保留 NULL
    username = await _pick_available_username(profile["login"], email, db)
    user = User(
        id=uuid.uuid4(),
        email=email,
        username=username,
        hashed_password=None,
        avatar_url=profile["avatar_url"] or None,
    )
    setattr(user, id_attr, provider_id)
    db.add(user)
    await ensure_personal_tenant(db, user)
    await db.commit()
    await db.refresh(user)
    return user


async def _pick_available_username(base: str, email: str, db: AsyncSession) -> str:
    """从 provider 提供的 login 生成本地 username；已存在则递增后缀。

    User 模型要求 2-20 位 [a-zA-Z0-9_中文]，provider login 通常满足前段字符集，
    仅需处理超长和冲突；非法字符先剔除，兜底随机 hex。
    """
    # 剔除 username 不接受的字符（如 Google login 里可能含 '.'）
    cleaned = re.sub(r"[^a-zA-Z0-9_一-鿿]", "", base.strip())
    candidate = cleaned or email.split("@", 1)[0]
    candidate = re.sub(r"[^a-zA-Z0-9_一-鿿]", "", candidate)[:16] or "user"
    # 逐个尝试：候选 / 候选1 / 候选2 …；控制在 20 位以内
    for suffix in ("", *(str(i) for i in range(1, 100))):
        name = (candidate + suffix)[:20]
        exists = (await db.execute(select(User).where(User.username == name))).scalar_one_or_none()
        if not exists:
            return name
    # 极端兜底：随机短 hex，保证唯一
    return f"u_{secrets.token_hex(6)}"


async def complete_github_callback(
    code: str, state: str, db: AsyncSession
) -> tuple[AuthResult, str]:
    """GitHub 完整回调：校验 state → 换 token → 拉资料 → 关联/建号 → 签 JWT。

    返回 ``(AuthResponse, platform)``，platform 为 web/mobile/desktop。
    """
    _ensure_configured("github")
    platform = await _verify_state("github", state)
    if platform is None:
        raise OAuthFlowError("OAUTH_STATE_INVALID", "state 参数无效或已过期，请重新发起登录")

    access_token = await _exchange_code_for_token(code)
    profile = await _fetch_github_profile(access_token)
    user = await _link_or_create_user("github", profile, db)

    # 复用 auth_service 的 refresh token 写 Redis 逻辑，避免两处代码分叉
    from app.services.auth_service import build_auth_response

    resp = await build_auth_response(user, db)
    return resp, platform


async def complete_google_callback(
    code: str, state: str, db: AsyncSession
) -> tuple[AuthResult, str]:
    """Google 完整回调：校验 state → 换 token → 拉资料 → 关联/建号 → 签 JWT。

    返回 ``(AuthResponse, platform)``，platform 为 web/mobile/desktop。
    """
    _ensure_configured("google")
    platform = await _verify_state("google", state)
    if platform is None:
        raise OAuthFlowError("OAUTH_STATE_INVALID", "state 参数无效或已过期，请重新发起登录")

    access_token = await _exchange_google_code_for_token(code)
    profile = await _fetch_google_profile(access_token)
    user = await _link_or_create_user("google", profile, db)

    from app.services.auth_service import build_auth_response

    resp = await build_auth_response(user, db)
    return resp, platform


async def create_desktop_auth_code(resp: AuthResponse) -> str:
    """保存短时、一次性的桌面授权码并返回 code。"""
    code = secrets.token_urlsafe(32)
    payload = resp.model_dump_json(by_alias=True)
    await redis_client.setex(_desktop_code_key(code), _DESKTOP_CODE_TTL_SECONDS, payload)
    return code


async def exchange_desktop_auth_code(code: str, db: AsyncSession) -> AuthResponse | None:
    """原子消费桌面授权码，重复兑换或过期时返回 None。"""
    payload = await redis_client.getdel(_desktop_code_key(code))
    if payload is None:
        return None
    raw = payload.decode() if isinstance(payload, (bytes, bytearray)) else str(payload)
    response = AuthResponse.model_validate_json(raw)
    from app.core.security import decode_token
    from app.services.auth_service import AuthError, validate_session

    user = await db.get(User, response.user.id)
    if user is None:
        raise AuthError("AUTH_TOKEN_INVALID", "登录状态已失效，请重新登录")
    validate_session(user, decode_token(response.access_token))
    return response


async def build_desktop_redirect(resp: AuthResponse) -> str:
    """生成不包含长期 token 的桌面自定义协议回跳地址。"""
    code = await create_desktop_auth_code(resp)
    return f"yuanai://oauth/callback?{urlencode({'code': code})}"


async def build_platform_redirect(resp: AuthResult, platform: str) -> str:
    """按 OAuth 发起平台构造安全回跳地址。"""
    if isinstance(resp, MfaRequiredResponse) and platform != "web":
        return build_frontend_error_redirect(
            "MFA_REQUIRED", "请在 Web 登录并完成两步验证", mobile=True
        )
    if platform == "desktop" and isinstance(resp, AuthResponse):
        return await build_desktop_redirect(resp)
    return build_frontend_redirect(resp, mobile=platform == "mobile")


def build_frontend_redirect(resp: AuthResult, *, mobile: bool = False) -> str:
    """把 AuthResponse 拼到前端 callback 页面 URL 上，供 302 使用。

    mobile=True 时回 ``yuanai://oauth/callback?...``，供 App deep link 消费。
    """
    if isinstance(resp, MfaRequiredResponse):
        params = {
            "mfa_token": resp.mfa_token,
            "enrollment_required": "1" if resp.enrollment_required else "0",
        }
        return f"{settings.web_app_url.rstrip('/')}/oauth/callback?{urlencode(params)}"
    params = {
        "access_token": resp.access_token,
        "refresh_token": resp.refresh_token,
        "token_type": resp.token_type,
        "expires_in": str(settings.access_token_expire_minutes * 60),
    }
    qs = urlencode(params)
    if mobile:
        return f"yuanai://oauth/callback?{qs}"
    return f"{settings.web_app_url.rstrip('/')}/oauth/callback?{qs}"


def build_frontend_error_redirect(code: str, message: str, *, mobile: bool = False) -> str:
    """OAuth 失败时的前端跳转，用于统一在 callback 页面弹出错误提示。"""
    params = {"error": code, "error_description": message}
    qs = urlencode(params)
    if mobile:
        return f"yuanai://oauth/callback?{qs}"
    return f"{settings.web_app_url.rstrip('/')}/oauth/callback?{qs}"


__all__ = [
    "OAuthConfigError",
    "OAuthFlowError",
    "build_frontend_error_redirect",
    "build_frontend_redirect",
    "build_desktop_redirect",
    "build_platform_redirect",
    "create_desktop_auth_code",
    "exchange_desktop_auth_code",
    "build_github_authorize_url",
    "build_google_authorize_url",
    "complete_github_callback",
    "complete_google_callback",
]
