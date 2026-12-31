from typing import Literal

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

SearchProviderName = Literal["auto", "searxng", "brave", "tavily", "disabled"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8")

    # App
    app_name: str = "yuanai API"
    debug: bool = False

    # Database
    database_url: str

    # Redis
    redis_url: str = "redis://localhost:6379/0"

    # JWT
    jwt_secret_key: str
    jwt_algorithm: str = "HS256"
    access_token_expire_minutes: int = 15
    refresh_token_expire_days: int = 30

    # S3
    s3_endpoint_url: str = "http://localhost:9000"
    s3_access_key: str = "minioadmin"
    s3_secret_key: str = "minioadmin"
    s3_bucket_name: str = "yuanai-files"
    s3_public_url: str = "http://localhost:9000/yuanai-files"

    # Storage backend — "s3" (default, uses MinIO/AWS S3) or "local" (dev / tests)
    storage_backend: str = "s3"

    # 本地文件存储（storage_backend=local 时使用）
    local_uploads_dir: str = "./uploads"
    local_uploads_base_url: str = "http://localhost:8000/uploads"

    # 单个文件大小上限（分片上传合计），默认 500 MB
    max_upload_size_bytes: int = 500 * 1024 * 1024
    # 直传阈值（超过则必须走分片），默认 10 MB
    max_direct_upload_bytes: int = 10 * 1024 * 1024
    # 分片大小（S3 多段上传要求 ≥ 5 MB，最后一片可小于）
    upload_chunk_size_bytes: int = 5 * 1024 * 1024

    # AI Providers
    openai_api_key: str = ""
    anthropic_api_key: str = ""
    deepseek_api_key: str = ""
    # Agnes AI key，使用 AGNES_API_KEY 环境变量注入，不提交到仓库
    agnes_api_key: str = ""
    # AssemblyAI 语音转写 key，使用 ASSEMBLYAI_API_KEY 环境变量注入，不提交到仓库
    assemblyai_api_key: str = ""
    # ElevenLabs Music key，使用 ELEVENLABS_API_KEY 环境变量注入，不提交到仓库
    elevenlabs_api_key: str = ""
    # Hugging Face Inference API token，使用 HF_TOKEN 环境变量注入，不提交到仓库
    hf_token: str = ""
    huggingface_music_model: str = "facebook/musicgen-small"
    huggingface_music_base_url: str = "https://router.huggingface.co/hf-inference"
    # 本机 ACE-Step REST 服务；仅歌词音乐任务使用，不把模型加载进 FastAPI。
    ace_step_base_url: str = "http://127.0.0.1:8001"
    ace_step_api_key: str = ""
    ace_step_model: str = "acestep-v15-turbo"
    ace_step_timeout_seconds: int = 900
    ace_step_poll_interval_seconds: float = 2.0
    ace_step_max_attempts: int = 3
    ace_step_max_poll_failures: int = 5
    # local 使用本机 MusicGen；huggingface/elevenlabs 为显式远程 provider。
    media_music_provider: str = "local"
    media_music_local_model: str = "facebook/musicgen-small"
    media_music_local_device: str = "auto"
    # 生产任务只读已缓存模型，避免 Hugging Face 网络重试把任务卡在 0%。
    media_music_local_files_only: bool = True
    media_music_local_max_new_tokens: int = 1_500
    media_music_fallback_to_local: bool = True
    media_music_max_attempts: int = 4
    media_music_retry_delay_seconds: float = 2.0
    media_music_lyrics_max_chars: int = 4_000
    # 视觉模型以内联 data URL 接收图片，避免云端模型无法访问内网对象存储 URL。
    ai_inline_image_max_bytes: int = 10 * 1024 * 1024

    # 语音转写：限制短音频，避免单个请求长期占用模型与解码资源。
    voice_max_upload_bytes: int = 25 * 1024 * 1024
    voice_max_duration_seconds: int = 300
    voice_transcription_timeout_seconds: int = 60
    voice_transcription_poll_interval_seconds: float = 1.0
    voice_ffprobe_path: str = "ffprobe"

    # 图片/视频生成：任务 worker 持久化 provider 输出后才向客户端公开对象存储地址。
    media_prompt_max_chars: int = 4_000
    media_worker_poll_interval_seconds: float = 1.0
    media_worker_lease_seconds: int = 60
    media_image_timeout_seconds: int = 90
    media_music_timeout_seconds: int = 120
    media_video_poll_timeout_seconds: int = 20
    media_video_poll_interval_seconds: float = 5.0
    media_video_max_poll_failures: int = 5
    media_max_output_bytes: int = 50 * 1024 * 1024
    media_ffmpeg_path: str = "ffmpeg"
    media_video_poster_timeout_seconds: int = 12
    media_video_poster_max_bytes: int = 2 * 1024 * 1024

    # 工具 Artifact 下载链接的短期签名有效期。
    tool_artifact_url_ttl_seconds: int = 300

    # SecretStore 主密钥；只用于数据库 Secret 的 AES-GCM 加解密，不回退到 JWT 密钥。
    secret_store_encryption_key: str = ""
    # 轮换窗口内只用于读取旧密文，重加密完成后移除。
    secret_store_previous_encryption_key: str = ""

    # stdio MCP 只允许部署显式列出的可执行文件，空值表示关闭此 transport。
    mcp_stdio_command_allowlist: str = ""
    mcp_stdio_max_arguments: int = 16
    mcp_stdio_timeout_seconds: float = 30.0
    mcp_stdio_max_output_bytes: int = 64 * 1024

    # Desktop 节点注册、握手和任务回传协议。
    execution_node_token_expire_minutes: int = 60
    execution_node_challenge_timeout_seconds: int = 10
    execution_node_job_offer_ttl_seconds: int = 120
    execution_node_result_max_bytes: int = 64 * 1024
    execution_node_protocol_version: str = "1"
    execution_node_min_protocol_version: str = "1"
    execution_node_encryption_key: str = ""
    # 节点只会被写成 online，从不自动回落；心跳超过该阈值即视为离线。
    # WebSocket 循环每 5 秒心跳一次，60 秒容得下十余次丢包才判定节点消失。
    execution_node_heartbeat_stale_seconds: int = 60

    # 联网搜索：auto 优先使用本地无密钥 SearXNG，再使用显式配置的第三方 provider。
    search_provider: SearchProviderName = "auto"
    searxng_base_url: str = "http://127.0.0.1:8082"
    brave_search_api_key: str = ""
    tavily_api_key: str = ""
    web_search_timeout_seconds: float = 8.0
    web_search_max_results: int = 5
    web_search_cache_ttl_seconds: int = 300
    web_search_per_user_limit_per_minute: int = 10

    # 扫码登录：二维码只携带短时挑战和 API 地址，凭据始终由服务端哈希保存。
    qr_login_ttl_seconds: int = 90
    qr_login_poll_after_ms: int = 1000
    qr_login_api_base_url: str = "http://localhost:8000/api/v1"
    qr_login_create_limit: int = 15
    qr_login_attempt_limit: int = 12
    qr_login_rate_limit_window_seconds: int = 300

    # ── Email / SMTP (用于发送邮箱验证码) ─────────────────────────────
    # QQ 邮箱：smtp.qq.com / 465 (SSL) 或 587 (STARTTLS)
    # 授权码在 QQ 邮箱设置→账户→POP3/IMAP/SMTP 服务里生成（16 位字符串），不是登录密码
    smtp_host: str = "smtp.qq.com"
    smtp_port: int = 465
    smtp_user: str = ""
    smtp_password: str = ""
    smtp_from_name: str = "元AI"
    # 验证码有效期（秒）与发送节流间隔（秒）
    verify_code_ttl_seconds: int = 600
    verify_code_send_interval_seconds: int = 60
    # 测试环境后门：非空时跳过真实发送和 Redis 校验，任何 6 位数字都视作正确
    verify_code_debug_bypass: str = ""

    @model_validator(mode="after")
    def _require_separated_execution_node_key(self) -> "Settings":
        """生产模式必须使用独立于 JWT 签名密钥的节点参数加密密钥。"""

        if not self.debug and not self.execution_node_encryption_key:
            raise ValueError(
                "EXECUTION_NODE_ENCRYPTION_KEY must be configured when debug is disabled"
            )
        return self

    # ── 三方登录 / OAuth ──────────────────────────────────────
    # GitHub OAuth App：在 GitHub Settings → Developer settings → OAuth Apps 创建
    # Client Secret 泄漏后立即在 GitHub 页面 revoke，切勿写入代码库
    github_client_id: str = ""
    github_client_secret: str = ""
    # 后端回调 URL；必须与 GitHub OAuth App 中「Authorization callback URL」完全一致
    github_redirect_uri: str = "http://localhost:8000/api/v1/auth/github/callback"
    # Google OAuth 2.0 Client：在 Google Cloud Console → API 和服务 → 凭据 创建「OAuth 客户端 ID」
    # 授权重定向 URI 必须与 google_redirect_uri 完全一致
    google_client_id: str = ""
    google_client_secret: str = ""
    google_redirect_uri: str = "http://localhost:8000/api/v1/auth/google/callback"
    # 原生 Google Sign-In（POST /auth/google/native）允许的 id_token `aud`，逗号分隔。
    # 移动端 id_token 的 aud 取决于客户端配置：配了 serverClientId 时是 Web client id，
    # 否则是 Android / iOS 自身的 client id，所以必须支持配置多个而不能只认一个。
    # google_client_id 始终隐含在允许集合内，无需在此重复填写。
    google_native_client_ids: str = ""
    # 前端回调页面；后端 exchange 完 code 后把 access/refresh token 通过 302 拼在 URL 中
    web_app_url: str = "http://localhost:3000"

    # ── Web Push 推送（VAPID）─────────────────────────────────
    # 用 `uv run python -m py_vapid` 或 pywebpush 生成密钥对；私钥切勿提交代码库
    # 未配置时后端推送链路自动降级为 no-op（前端也不会发起订阅）
    vapid_public_key: str = ""
    vapid_private_key: str = ""
    # VAPID subject：mailto: 或站点 URL，推送服务用它联系发送方
    vapid_subject: str = "mailto:admin@yuanai.example"

    # 运营 Agent 摘要接口允许访问的用户 ID，逗号分隔；为空时默认拒绝。
    agent_admin_user_ids: str = ""

    # Agent 默认关闭；灰度时可通过显式开关或用户 ID allowlist 开启。
    agent_enabled: bool = False
    agent_allowlist_user_ids: str = ""
    # 指标哈希盐只用于避免在日志中写入用户原始标识。
    agent_metrics_hash_salt: str = "yuanai-agent-metrics"

    # 自动化 Webhook 入口：公网未认证端点，三道校验的参数都不允许运行期放宽。
    # 时间戳窗口同时作为重放记录的保留时长下限，窗口越大需要记住的签名越多。
    webhook_timestamp_tolerance_seconds: int = 300
    webhook_max_payload_bytes: int = 64 * 1024
    webhook_rate_limit_per_minute: int = 60
    # 第三方 payload 是不可信输入，进入 Run 目标前必须截断并显式围栏。
    webhook_payload_context_max_chars: int = 2_000

    # ── 治理与多租户─────────────────────────────────
    # 平台管理员引导白名单：逗号分隔的用户 ID（容忍空格）；登录时据此授予
    # platform_admin 角色，取代散落的 is_admin 判断。
    platform_admin_user_ids: str = ""
    # 成本唯一真源是 CNY（model_prices 版本化落库）；USD 指标按该汇率折算展示。
    fx_cny_per_usd: float = 7.2
    # Agent 单次 Run 的默认预算兜底：policy / user_budgets / automation 均未配置时生效。
    agent_default_max_tokens: int = 200_000
    agent_default_max_cost_cny: float = 10.0
    agent_default_max_duration_seconds: int = 900
    # 同一 Run 恢复重投的最大次数，超过后置 failed 并推入 DLQ，禁止自动重放。
    agent_max_reenqueue: int = 3
    # 写接口限流（每用户每分钟）：聊天流发送 / Agent Run 创建
    chat_send_limit_per_minute: int = 30
    agent_run_create_limit_per_minute: int = 10

    # ── 可观测性────────────────────────────────
    # OTel Collector 的 OTLP/HTTP 接收地址（如 http://127.0.0.1:4318）；
    # 为空时追踪完全 no-op，不创建任何 provider 或后台导出线程。
    otel_exporter_otlp_endpoint: str = ""
    # Sentry/GlitchTip DSN；为空时不初始化 sentry_sdk。
    sentry_dsn: str = ""


settings = Settings()  # type: ignore[call-arg]
