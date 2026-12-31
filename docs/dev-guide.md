# 开发运行指南

## 固定运行时

所有开发机必须使用 **Node.js 22.21.1** 与 **pnpm 10.22.0**；锁文件对应
**Turborepo 2.10.7**。先切换 Node.js 版本，再运行：

```bash
corepack enable
corepack prepare pnpm@10.22.0 --activate
pnpm check:runtime
pnpm install --frozen-lockfile
```

`.nvmrc`、`.node-version` 与 `package.json` 的 Volta 配置均锁定相同版本。没有 Corepack
时使用 `volta install node@22.21.1 pnpm@10.22.0`，不要用其他 pnpm 主版本重新生成锁文件。

## 两种模式对比

| 特性         | Mock 模式                       | 真实接口模式          |
| ------------ | ------------------------------- | --------------------- |
| 需要启动后端 | ✗ 不需要                        | ✓ 需要                |
| 需要 Docker  | ✗ 不需要                        | ✓ 需要                |
| 数据持久化   | ✗ 刷新后丢失                    | ✓ 持久化到 PostgreSQL |
| 真实 AI 回复 | ✗ 预设文本                      | ✓ 调用真实 AI API     |
| 适合场景     | UI 开发 / 无网络环境            | 功能联调 / 测试       |
| 登录账号     | `demo@yuanai.dev` / `Demo1234!` | 任意注册账号          |

---

## 模式一：Mock 模式（仅前端）

无需后端服务，所有 API 请求由 [MSW](https://mswjs.io/) 在浏览器中拦截并返回 mock 数据。

### 启动步骤

```bash
# 安装依赖（首次）
pnpm install

# 一键启动 mock 模式
pnpm dev:mock
```

> 等价于 `NEXT_PUBLIC_MOCK=true pnpm --filter @yuanai/web dev`

访问 [http://localhost:3000](http://localhost:3000)

### mock 账号

| 字段 | 值                |
| ---- | ----------------- |
| 邮箱 | `demo@yuanai.dev` |
| 密码 | `Demo1234!`       |

### mock 数据说明

- 预置 4 条会话（置顶、今天、昨天、本周各一条）
- 前两条会话有历史消息
- 发送消息会触发流式输出（30ms/字符，随机选用 3 条预设回复）
- **数据仅存在于当次 Service Worker 的内存中，刷新页面后 session 保留，但重开标签后重置**

---

## 模式二：真实接口模式（全栈）

### 前提条件

- Docker Desktop 已安装并运行
- 已在 `backend/.env` 中配置至少一个 AI 提供商的 API Key → 详见 [AI 大模型接入指南](ai-providers.md)
- 音乐生成默认使用本机 MusicGen；歌词歌曲需另外启动本机 ACE-Step 服务。两种模式都固定
  30 秒，任务默认只读已缓存模型并有界超时，安装、GPU/CPU 配置、ACE-Step 启动和远程实验
  方案见 [媒体生成与音乐配置](media-generation.md)

### 环境变量

```bash
cd backend
cp .env.example .env
```

`backend/.env` 的关键项（Docker 默认值可直接使用，**生产环境必须改掉 JWT 密钥与所有默认凭据**）：

```env
# 数据库（注意宿主机端口是 5433，不是 5432）
DATABASE_URL=postgresql+asyncpg://yuanai:password@localhost:5433/yuanai
REDIS_URL=redis://localhost:6379/0

# JWT（本地开发可保持默认，生产环境必须修改）
JWT_SECRET_KEY=change-me-in-production
JWT_ALGORITHM=HS256
ACCESS_TOKEN_EXPIRE_MINUTES=15
REFRESH_TOKEN_EXPIRE_DAYS=30

# AI 供应商 API Key（至少填一个）→ 详见 ai-providers.md
OPENAI_API_KEY=sk-...
ANTHROPIC_API_KEY=sk-ant-...
DEEPSEEK_API_KEY=sk-...
AGNES_API_KEY=sk-...

# 联网搜索（默认 auto 优先使用本地 SearXNG）
SEARCH_PROVIDER=auto # auto | searxng | brave | tavily | disabled
BRAVE_SEARCH_API_KEY=
TAVILY_API_KEY=

# MinIO / S3（Docker 默认值可直接使用）
S3_ENDPOINT_URL=http://localhost:9000
S3_ACCESS_KEY=minioadmin
S3_SECRET_KEY=minioadmin
S3_BUCKET_NAME=yuanai-files
S3_PUBLIC_URL=http://localhost:9000/yuanai-files
```

前端各 app 的 env 见下方[切换模式](#切换模式)；存储配置见[文件上传与对象存储](#文件上传与对象存储)。

### 启动步骤

```bash
# 一键启动 Docker Compose 基础设施、迁移、FastAPI 和 Web
pnpm dev:real
```

`pnpm dev:real` 会启动 PostgreSQL（宿主机 `5433`）、Redis、MinIO 和 SearXNG，然后执行
迁移并启动后端和 Web。后端集成测试使用同一个 Compose PostgreSQL 中的 `yuanai_test` 数据库；
测试前先让真实栈运行，不要把连接地址改回宿主机 `5432`。歌词音乐还需要另开终端执行
`ACE_STEP_DIR=/absolute/path/to/ACE-Step-1.5 pnpm dev:ace-step`。低显存 GPU 无法完成 ACE-Step
推理时，不要反复重试同一任务；改用[媒体生成与音乐配置](media-generation.md#设备与低显存配置)
中的 CPU-only 启动命令。

### 常驻 worker（`pnpm dev:real` 不会启动）

后端有五个独立的常驻进程，`pnpm dev:real` **一个都不启动**，各自另开终端：

```bash
pnpm agent:worker           # 执行 Agent Run；同时把完成的 Run 投进记忆抽取队列
pnpm agent:recovery-worker  # 回收中断的 Run
pnpm automation:scheduler   # 到点触发自动化
pnpm memory:worker          # 消费 Redis 队列 memory:extract，从 Run 抽取记忆
pnpm node:sweeper           # 把心跳过期的执行节点置为 offline
```

（`app/workers/mcp_stdio_worker.py` 不在此列：它由 MCP 子系统按需拉起，无需手工启动。）

不启动会**静默缺功能而不是报错**，容易被误判成 bug：

| 未启动                  | 表现                                                           |
| ----------------------- | -------------------------------------------------------------- |
| `agent:worker`          | Agent Run 一直排队不执行；记忆抽取也不会发生（投递点在它里面） |
| `memory:worker`         | Run 正常结束但从不产生任何记忆，记忆中心永远是空的             |
| `node:sweeper`          | 桌面执行节点掉线后仍显示在线，本地记忆检索要等任务超时才失败   |
| `agent:recovery-worker` | 进程重启前中断的 Run 永久停在运行中                            |
| `automation:scheduler`  | 自动化到点不触发                                               |

调记忆相关功能时，`agent:worker` 与 `memory:worker` 必须同时在跑，缺一个链路就断。

### 隔离灾备演练

使用已安装的后端依赖与本机 Docker，提前准备 `scripts/dr/drill.py` 中指定的精确版本及
digest 镜像。演练命令不会拉取镜像，也不接受现有数据库、Redis 或对象存储作为目标。

```bash
pnpm test:dr                            # 隔离与清理护栏测试
pnpm dr:drill                           # 四项演练
pnpm dr:drill --only pitr               # PostgreSQL 时间点恢复
pnpm dr:drill --only redis-loss         # Redis 丢失后的队列恢复
pnpm dr:drill --only object-versions    # 对象版本恢复
pnpm dr:drill --only audit              # 审计归档恢复、续写和不可变约束
```

命令创建仅绑定环回地址的专属容器，在新数据库执行当前迁移并写入合成数据。
PITR 的 WAL 归档只在演练实例开启，无需改动日常 Compose 数据库。结束时按本轮随机名称
及标签核对后清理资源；任何检查或清理失败都会返回非零。`PG_CONTAINER` 等旧外部目标
参数会被拒绝，避免把灾难注入业务实例。
结果写入 `.codex/dr-drills/<运行标识>/report.json`，最新可分享结果见[灾备演练记录](dr-drills.md)。

### 本地可观测栈

OTel Collector、Langfuse、Prometheus、Grafana、GlitchTip 和基础设施 exporter 使用独立
`docker-compose.observability.yml`，镜像均固定版本与 digest，不随 `dev:real` 自动启动。
启动前准备已钉版镜像；脚本使用 `--pull never`，只接受经校验的本机 Docker。

```bash
pnpm dev:observability --app-env backend/.env  # 采集本地业务库和 Redis，API 默认端口 8000
pnpm observability:stop                       # 停止容器，保留数据卷
```

`--app-env` 仅读取本地连接配置，不覆盖业务环境文件；非本地采集地址会被拒绝。
首次生成的凭据位于 `.codex/observability/config.env`，权限为 600，后续启动复用。
默认 Langfuse、Grafana、GlitchTip、Prometheus 分别在环回端口 3001、3002、3003、9090；
若端口被其他项目占用，可在 `config.env` 中设置 `OBS_LANGFUSE_PORT` / `OBS_PROMETHEUS_PORT`
后重新启动。
API 与 Worker 需设置 `OTEL_EXPORTER_OTLP_ENDPOINT=http://127.0.0.1:4318`，再通过原项目
scripts 启动；异常采集分别设置后端 `SENTRY_DSN`、Web 与 Admin 的
`NEXT_PUBLIC_SENTRY_DSN` / `SENTRY_DSN`。
未配置时 SDK 不采集。不要将密钥、DSN 或真实用户内容提交到仓库。

业务指标通过 OTLP 汇总 API 和 Worker；Prometheus 不重复计入兼容 `/metrics` 中的同名
业务序列。四个版本化仪表盘加一个从现有文档生成的 Runbook 面板，覆盖运行、费用、HTTP、
队列/基础设施及处置手册；五条告警自动加载。默认配置 `yuanai-local-webhook` 接收器与路由策略，
探针通过 Grafana 接收器测试接口验证告警能投递到本地 `host.docker.internal:19100/yuanai-alerts`；
这不代表真实告警规则触发、外部通知网关或生产 SLO 已达标。

完整的本地合成探针使用独立 API 端口及隔离数据库：

```bash
pnpm dev:observability --backend-port 8108
pnpm observability:probe
pnpm observability:stop
```

未指定 `--app-env` 时 exporter 指向专属探针环境。探针创建随机数据库、使用初始为空且
带归属标记的专用 Redis 2 号库，启动 API、Agent Worker 和 Recovery Worker 三个进程；
真实 Provider 凭据清空。它验证零预算等待、本人 API 解除限制、恢复入队、审批、工具执行、
Langfuse 链路、指标/账本一致性、Grafana 配置与本地 webhook 告警投递及新增 GlitchTip 脱敏异常。
完成后只清理本轮进程、探针库、Redis 数据和临时凭据，保留可观测卷中的验收结果。
报告在 `.codex/observability/probe-<标识>/report.json`；浏览器到 GlitchTip 的链路需另行验收。

### SecretStore 主密钥轮换

`DatabaseSecretStore` 使用独立的部署主密钥加密数据库中的租户 Secret。轮换时在部署环境中
同时配置 `SECRET_STORE_ENCRYPTION_KEY`（新主钥）和 `SECRET_STORE_PREVIOUS_ENCRYPTION_KEY`
（只读旧主钥），滚动重启所有 API / Worker 后执行：

```bash
pnpm secrets:rotate
```

命令不接受命令行参数，成功只输出 `{"status":"success","rotated":N}`，并把
`secret.rotate` 写入审计；整次重加密与成功审计同事务，失败会回滚并保留安全错误码。
验证完成后移除前钥配置并再次滚动重启；环境变量 Secret 不参与轮换。

完整顺序、回滚方式、错误码与验证要求见
[SecretStore 主密钥轮换](security/secret-key-rotation.md)。

### 启动移动端

保持基础设施与后端运行，另开终端：

```bash
pnpm dev:mobile          # 启动 Expo Dev Server（显示 QR 码）
pnpm dev:mobile:mock     # 不需要后端的 mock 模式
```

进入 `apps/mobile` 后可选择运行目标：

| 命令           | 目标                   |
| -------------- | ---------------------- |
| `pnpm android` | Android 模拟器 / 真机  |
| `pnpm ios`     | iOS 模拟器（仅 macOS） |
| `pnpm web`     | 浏览器中运行           |

**真机运行（Expo Go）**：手机安装 [Expo Go](https://expo.dev/go)，运行 `pnpm dev:mobile`
后用 Expo Go 扫描终端 QR 码。真机连接后端需把 `apps/mobile/.env.local` 的 API 地址改成
本机局域网 IP（`hostname -I` 查看），`localhost` 在真机上指向手机自己。

排障见[移动端排障](guides/mobile-troubleshooting.md)。

### 启动桌面端

桌面端不使用浏览器 MSW；它通过 Electron 主进程读取经过校验的运行时配置并请求
真实 FastAPI。保持上述基础设施与后端运行，在另一个终端执行：

```bash
# macOS / Linux
YUANAI_API_URL=http://localhost:8000/api/v1 pnpm --filter @yuanai/desktop dev

# Windows PowerShell
$env:YUANAI_API_URL = 'http://localhost:8000/api/v1'
pnpm --filter @yuanai/desktop dev
```

桌面端默认 API 地址已是 `http://localhost:8000/api/v1`，显式设置有助于区分本地、
测试和生产环境。`YUANAI_WEB_URL` 默认 `http://localhost:3000`；只有在使用其他
Web 域名生成分享链接时才需要修改。非回环 API 或 Web 地址必须使用 HTTPS。

生产资源验证与针对性测试：

```bash
pnpm --filter @yuanai/desktop build
pnpm --filter @yuanai/desktop preview
pnpm --filter @yuanai/desktop test:unit
pnpm --filter @yuanai/desktop test:integration
```

桌面执行节点的真实 Electron E2E 还需要后端 API 在 `YUANAI_API_URL`（默认
`http://localhost:8000/api/v1`）可用、测试账号可创建或已配置登录凭据，以及 Linux 上已解锁且
可用的桌面钥匙串。使用项目脚本运行，不要直接调用底层 Electron 或 Playwright 启动器：

```bash
pnpm --filter @yuanai/desktop test:e2e
```

该 E2E 必须在可用的图形会话下运行，且后端可达。后端不可达、safeStorage 不可用或测试被 skip
时**均不算通过**，也不能仅凭 Desktop 单元/集成测试记录为真实验收。最新的运行结果见
[交付状态总表](master-plan.md)，完整边界见
[执行节点验收记录](../apps/desktop/tests/e2e/execution-node-acceptance.md)。

Browser Worker 的浏览器二进制必须来自已有系统安装或显式 `executablePath`，优先使用
`/usr/bin/google-chrome`；不要运行 `playwright install` 下载浏览器。系统 Chrome 不存在时，记录
环境阻塞并保留依赖与模型缓存。

### 访问地址

| 服务               | 地址                                                                      |
| ------------------ | ------------------------------------------------------------------------- |
| Web 前端           | [http://localhost:3000](http://localhost:3000)                            |
| 后端 API           | [http://localhost:8000](http://localhost:8000)                            |
| API 文档 (Swagger) | [http://localhost:8000/docs](http://localhost:8000/docs)                  |
| API 文档 (ReDoc)   | [http://localhost:8000/redoc](http://localhost:8000/redoc)                |
| MinIO 控制台       | [http://localhost:9001](http://localhost:9001)（minioadmin / minioadmin） |

### 基础设施端口

| 服务          | 主机端口 | 容器端口 |
| ------------- | -------- | -------- |
| PostgreSQL    | 5433     | 5432     |
| Redis         | 6379     | 6379     |
| MinIO S3      | 9000     | 9000     |
| MinIO Console | 9001     | 9001     |

> **注意**：PostgreSQL 映射到宿主机 5433 端口（非标准 5432），以避免与本机已有的 PostgreSQL 实例冲突。

MinIO 的宿主机端口可通过启动环境中的 `MINIO_API_PORT` 和 `MINIO_CONSOLE_PORT`
覆盖，默认分别为 `9000` 和 `9001`；容器端口保持 `9000` / `9001`。
`pnpm dev:real` 的启动提示使用 `MINIO_CONSOLE_PORT` 显示控制台地址。
覆盖 S3 端口时，还需同步后端的 `S3_ENDPOINT_URL` 与 `S3_PUBLIC_URL`，使其指向
所选的 `MINIO_API_PORT`；端口变量不修改已有 MinIO 数据卷。

### 注册第一个账号

直接访问 [http://localhost:3000/register](http://localhost:3000/register) 注册。  
密码规则：最少 8 位，需含大写字母、小写字母、数字。

---

## 文件上传与对象存储

### 存储后端选择

`backend/.env` 中的 `STORAGE_BACKEND` 决定文件（头像、聊天附件）的落盘位置：

| 值      | 用途            | 说明                                                                   |
| ------- | --------------- | ---------------------------------------------------------------------- |
| `s3`    | 默认（推荐）    | 走 `docker compose` 起的 MinIO，兼容 AWS S3；分片上传使用 S3 multipart |
| `local` | 无 MinIO / 测试 | 直接写 `LOCAL_UPLOADS_DIR`（默认 `./uploads`），后端挂载到 `/uploads`  |

集成测试固定用 `local`（在 `backend/tests/conftest.py` 设置），无需 MinIO。

### S3 / MinIO 相关配置

```dotenv
STORAGE_BACKEND=s3
S3_ENDPOINT_URL=http://localhost:9000
S3_ACCESS_KEY=minioadmin
S3_SECRET_KEY=minioadmin
S3_BUCKET_NAME=yuanai-files
S3_PUBLIC_URL=http://localhost:9000/yuanai-files

# 大小限制（可选，均有默认值）
MAX_UPLOAD_SIZE_BYTES=524288000        # 500 MB，分片上传总大小上限
MAX_DIRECT_UPLOAD_BYTES=10485760       # 10 MB，超过则必须走分片
UPLOAD_CHUNK_SIZE_BYTES=5242880        # 5 MB，S3 多段上传要求 ≥ 5 MB
```

### bucket 公开读策略（AccessDenied 排查）

MinIO / S3 的 bucket **默认拒绝匿名 GET**，导致 `<img src="…/avatars/…">` 报：

```xml
<Error>
  <Code>AccessDenied</Code>
  <Message>Access Denied.</Message>
  ...
</Error>
```

后端在 `lifespan` 启动阶段会自动调用 `storage.ensure_bucket()`，
除 `HeadBucket` / `CreateBucket` 之外，还会 `PutBucketPolicy` 授予
`avatars/*` 与 `files/*` 前缀匿名 GET 权限（见
`backend/app/services/storage_service.py:_PUBLIC_READ_PREFIXES`）。

如果启动时策略写入失败（权限不足、后端未就绪等），可通过 MinIO 客户端 `mc` 手动配置：

```bash
# 一次性：安装 mc 客户端后
mc alias set local http://localhost:9000 minioadmin minioadmin
mc anonymous set-json - local/yuanai-files <<'JSON'
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Principal": {"AWS": ["*"]},
      "Action": ["s3:GetObject"],
      "Resource": [
        "arn:aws:s3:::yuanai-files/avatars/*",
        "arn:aws:s3:::yuanai-files/files/*"
      ]
    }
  ]
}
JSON
```

或在 MinIO 控制台（[http://localhost:9001](http://localhost:9001)） →
Buckets → yuanai-files → Access Rules，添加：

| Prefix     | Access   |
| ---------- | -------- |
| `avatars/` | readonly |
| `files/`   | readonly |

> ⚠️ 生产环境私有文件应使用签名 URL 而非公开读；当前策略适合 MVP。

### 分片上传 / 断点续传 / 秒传

前端 `packages/core/src/hooks/useFileUpload.ts` 的 `uploadFileSmart(file)` 会自动：

1. 计算 SHA-256 → `POST /files/check-hash` 命中则秒传返回
2. 文件 ≤ 10 MB → `POST /files/upload` 直传
3. 否则按 5 MB 切片；localStorage 记录 `hash → sessionId`，下次同 hash
   自动 `GET /files/upload-session/{id}` 拉回已上传分片续传
4. 全部分片就绪后 `POST /complete` 触发 S3 multipart 合并

后端会话表：`file_upload_sessions`（迁移 `e7f2b3d4c5a6`）。

---

## 切换模式

### 从真实模式切换到 mock 模式

```bash
echo "NEXT_PUBLIC_MOCK=true" > apps/web/.env.local
# 重启 Next.js 开发服务器使 env 生效
```

### 从 mock 模式切换到真实模式

```bash
echo "NEXT_PUBLIC_API_URL=http://localhost:8000/api/v1" > apps/web/.env.local
# 确保 docker compose up -d 和后端已启动
# 重启 Next.js 开发服务器
```

---

## 运行测试

```bash
# 后端：单元 + 集成测试（需 docker compose up -d）
cd backend
uv run pytest tests/ -v

# 后端：lint + type check
uv run ruff check app/ tests/
uv run mypy app/ --ignore-missing-imports

# 前端：单元测试
pnpm test:unit

# 前端：覆盖率阈值（防退化棘轮，阈值取当前实测值）
pnpm test:coverage

# 全部测试（从根目录）
pnpm test
```

### 桌面端打包

桌面安装包只能通过 `apps/desktop/package.json` 脚本生成：

```bash
pnpm --filter @yuanai/desktop build:unpack
pnpm --filter @yuanai/desktop package:linux
pnpm --filter @yuanai/desktop package:win
pnpm --filter @yuanai/desktop package:mac
pnpm package:desktop
```

`pnpm package:desktop` 会根据当前操作系统只列出本机可执行的目标，并复用根目录中
已有的 `package:desktop:linux`、`package:desktop:win` 或 `package:desktop:mac` 脚本。
打包结果须在目标操作系统安装验证。Electron 发布包会随安装包上传对应的更新源元数据：
Windows 为 `latest.yml` 与 NSIS `.exe.blockmap`，macOS 为 `latest-mac.yml`，Linux
AppImage 为 `latest-linux.yml`。Windows 的签名嵌入 `.exe`，不会生成独立 `.sig`；签名证书
和目标平台安装验收不是本地开发启动的前置条件。

### 发版与 CI/CD

版本与跨平台构建流程见 [发版与 CI/CD](release.md)。正式发版前必须先在本地完成
`pnpm release:dry` 和 Linux 打包，确认后再按维护者授权合并到 `master` 并执行 release-it；
GitHub Actions 会在 `v*` tag 上构建 Web 与 Electron 安装包，Android 使用本机
`pnpm package:mobile:android` 构建后通过 `pnpm release:upload:android -- v<version>` 上传。

---

## 常见问题

**Q: `docker compose up -d` 后后端报 "Connection refused"**  
A: PostgreSQL 启动需要几秒钟。等待约 5 秒后再启动后端，或用 `docker compose ps` 确认 postgres 状态为 `healthy`。

**Q: mock 模式下发送消息没有流式效果**  
A: 确认浏览器 DevTools → Application → Service Workers 中已注册 `mockServiceWorker`。首次访问可能需要刷新一次页面。

**Q: 想修改 mock 数据或回复内容**  
A: 编辑 `apps/web/src/mocks/handlers.ts` 中的 `MOCK_RESPONSES` 和初始 `conversations` / `messages` 对象，无需重启（Next.js 热重载会重新加载 handlers）。

**Q: 后端端口冲突**  
A: 编辑 `docker-compose.yml` 修改 `5433:5432` 中的宿主机端口，同步更新 `backend/.env` 中的 `DATABASE_URL`。

## 独立运营后台

运营后台位于 `apps/admin`，默认端口为 `3004`，后端继续使用 `/api/v1/admin`。
先按上文启动真实后端，再运行：

```bash
pnpm dev:admin
pnpm build:admin
pnpm --filter @yuanai/admin start
pnpm --filter @yuanai/admin typecheck
pnpm --filter @yuanai/admin lint
pnpm --filter @yuanai/admin test:unit
pnpm --filter @yuanai/admin test:coverage
```

开发服务与生产构建共用构建目录；运行 `build:admin` 前先停止后台开发服务，构建完成后可用
`pnpm --filter @yuanai/admin start` 在相同端口预览。后端服务可持续运行。

后台有独立的密码登录、MFA 首次绑定与恢复码交付流程。账号必须具有后台权限；导航和
直接访问页面都使用 `/admin/session` 返回的权限。用户 Web 与后台通过各自浏览器源正常登录，
不通过 URL 传递令牌。后台语言和主题单独保存，复用共享 UI 的明暗主题 token。
`NEXT_PUBLIC_API_URL` 可覆盖 API 地址；后端 CORS 须显式允许部署后的后台源。
旧 Web `/admin/agent-runs` 会跳转至独立后台的 `/agent-runs`，服务端 `ADMIN_URL` 可指定
后台站点源，默认指向本地端口 `3004`。

15 个页面覆盖运行诊断、用户/租户、审批、工具/MCP、节点、模型、成本、自动化、队列/死信、
安全事件、审计、开关及健康。策略版本和紧急诊断工单位于安全事件页；紧急访问的批准需要
另一名具有批准权限的管理员和当前六位 TOTP。诊断参数只在服务端授予的截止时间前显示，
到期与退出会清除敏感缓存。节点历史上未记录的登记协议版本显示未知，要求协议版本单独展示。
成本来源是已结算模型调用账本的估算值；尚未结算的预留在总览单列。

总览提供最近 24 小时或 7 天的运行结果环图与失败热点条形图；费用页按模型、用户、助理或
自动化分组，并保留完整数值表格。条形图最多展示数值最高的 8 项，没有记录或零费用时显示
空状态。图表直接使用聚合接口响应，不生成模拟趋势；明暗主题、中英文和跟随系统的主题选择
可从右上角菜单切换，刷新后保留。

真实浏览器验收使用已有 Chrome，不下载浏览器。先运行隔离真实后端与 `pnpm dev:admin`，
在本地环境提供已绑定 MFA 的合成平台管理员凭据：`ADMIN_E2E_EMAIL`、
`ADMIN_E2E_PASSWORD`、`ADMIN_E2E_TOTP_SECRET`，然后执行：

```bash
pnpm --filter @yuanai/admin test:e2e
```

可用 `ADMIN_BASE_URL` 覆盖后台测试地址，或用 `PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH`
指定已有浏览器。未提供凭据时该真实测试明确跳过，不计为验收通过。不要把凭据、TOTP 密钥
或恢复码提交到仓库。截图在成功登录后的总览页生成，登录过程不录制 trace。

## 用户权限中心

在 Web 对话页的「设置与账号 → 权限总览」进入 `/agent/permissions`。页面按工具授权、
连接、设备、记忆和自动化分页展示自己的授权范围、执行位置、有效期与最近运行；管理入口
返回已有工具、记忆或自动化中心。没有历史使用记录时显示「未记录」。

「暂停全部 Agent」阻断当前账户的新任务和后续执行步骤，可通过同一入口恢复。
「撤销全部连接」停用连接及已接入的 MCP 服务；「撤销全部设备」使设备配对和会话凭据
失效，并取消尚未开始的节点任务。三项操作均先确认，再显示服务端实际结果和更新后的列表。

页面沿用 Web 设置中的语言与明暗主题。真实验收使用专用合成账户（未暂停且没有连接），
在本地环境设置 `PERMISSIONS_E2E_EMAIL`、`PERMISSIONS_E2E_PASSWORD` 和已有系统浏览器的
`PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH` 后运行：

```bash
pnpm --filter @yuanai/web test:e2e permissions-real --project=chromium
```

该用例创建并清理自己的合成连接，核对暂停恢复、撤销反馈、英文文档语言以及窄屏表格。
未提供专用账户时明确跳过；登录过程关闭录像和 trace，截图只在权限页生成。

## 默认助理设置

Web `/settings/agent` 读取后端默认助理。保存会更新服务端的默认标记并刷新助理列表，
同时保存当前浏览器是否显示 Agent 模式的偏好；不会覆盖助理的模型、人格等其他设置。
保存失败时显示错误，本机偏好保持原值。界面支持中英文与明暗主题。

使用本地隔离库中的合成账户设置 `AGENT_SETTINGS_E2E_EMAIL`、
`AGENT_SETTINGS_E2E_PASSWORD` 及已有浏览器的 `PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH`，运行：

```bash
pnpm --filter @yuanai/web test:e2e agent-settings-real --project=chromium
```

用例创建第二个助理，验证保存和刷新后回读，并在结束时恢复原默认项、删除合成助理。
登录过程不录像或记录 trace，不调用模型。

## 用量与预算中心

在 Web 对话页的「设置与账号 → 用量与预算」进入 `/agent/usage`，查看按 UTC 周期汇总的
模型账本、未结算预留、工具调用次数及当前文件占用，并按模型、助理、自动化切换费用明细。
当前费用仅覆盖 Agent 模型调用，未计入的非模型收费会在页面明确提示。

个人预算支持每日/月度金额、月度 Token 和软提醒阈值；自动化可选择单个定义设置单次、
每日、月度上限。金额最多四位小数，留空表示移除该项个人限制，`0` 表示零额度；
平台与上层策略的更严格限制仍生效。保存失败保留输入并显示错误，成功后刷新后端配置。

设置本地隔离合成账户的 `USAGE_E2E_EMAIL`、`USAGE_E2E_PASSWORD` 和已有浏览器的
`PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH` 后，可运行：

```bash
pnpm --filter @yuanai/web test:e2e usage-real --project=chromium
```

用例验证保存、清空、刷新、分组、双语与窄屏主题。它创建一个未来触发且立即暂停的
合成自动化，结束后删除该定义并恢复原个人预算；不会运行自动化或调用付费模型。

## 数据与设备中心

Web 账号菜单中的「数据导出与删除」和「设备与本机数据」分别进入 `/agent/data` 与
`/agent/devices`。页面沿用 Web 的语言和主题，可生成七类 JSON 导出包、查看下载与任务进度、
按类型删除数据、设置保留期限，以及管理保存本机记忆的设备。

数据任务和保留清理由 API 生命周期中的 worker 自动处理，运行 `pnpm dev:real` 即可启用，
不需要另起数据清理进程。任务进度持久化，API 重启后可继续；导出完成后 24 小时过期。
保留期限清空只移除用户配置，产物本身的有效期仍生效；删除不可撤回。

整账户删除会先拒绝新登录、暂停自动化，并清理账户业务数据及对象存储历史版本。
如仍有未结束任务、上传或未结算费用，会提示先处理这些工作。受理后浏览器转到公开的
`/data-deletion` 回执页，无需已失效的登录态；回执仅能查询这一项删除任务，不能下载数据。
计费、安全与不可变审计记录按治理规则保留，页面明确提示这些边界。

本机清除需要所属节点在线并允许删除记忆。页面显示真实条数；节点未报告的字节量显示未知。
离线失败时保留云端索引，不能把「已发出清除请求」当作磁盘已清除。

真实浏览器测试需专用隔离账户、已有系统 Chrome，以及测试对应的合成数据：

```bash
pnpm --filter @yuanai/web test:e2e data-rights-real --project=chromium
pnpm --filter @yuanai/web test:e2e data-node-real --project=chromium
pnpm --filter @yuanai/web test:e2e data-pages-real --project=chromium
```

在本地环境提供 `DATA_E2E_EMAIL`、`DATA_E2E_PASSWORD`；注销测试另外提供可被真实删除的
`DATA_DELETE_E2E_EMAIL`、`DATA_DELETE_E2E_PASSWORD`。保留用例需要已过期合成会话
`DATA_E2E_EXPIRED_CONVERSATION`；节点用例需要实际运行的专用节点及其 `DATA_NODE_E2E_ID`、
`DATA_NODE_E2E_NAME`。已有浏览器通过 `PLAYWRIGHT_CHROMIUM_EXECUTABLE_PATH` 指定。
缺少相应前提时用例明确跳过，不计为验收。登录与回执凭据不录入截图、录像或 trace。
