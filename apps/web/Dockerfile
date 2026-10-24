# yuanai Web — Next.js standalone 多阶段构建
# 构建上下文为仓库根（web 依赖 workspace 内的 @yuanai/core|types|ui）：
#   docker build -f apps/web/Dockerfile -t localhost:5000/yuanai/web:v<version> .
# NEXT_PUBLIC_API_URL 在构建期内联进客户端代码，默认 http://localhost:8000/api/v1，
# 部署到其他地址时用 --build-arg 重新构建。

# ---------- 依赖与构建 ----------
# base 与 npm 源可通过 --build-arg 覆盖（网络受限地区：
#   --build-arg NODE_IMAGE=docker.m.daocloud.io/library/node:22.21.1-bookworm-slim
#   --build-arg NPM_REGISTRY=https://registry.npmmirror.com/）
ARG NODE_IMAGE=node:22.21.1-bookworm-slim

FROM ${NODE_IMAGE} AS builder

# 注意：NPM_REGISTRY 不要带尾部斜杠，corepack 拼 URL 时会出双斜杠导致 404
ARG NPM_REGISTRY=https://registry.npmjs.org
ENV npm_config_registry=${NPM_REGISTRY} \
    COREPACK_NPM_REGISTRY=${NPM_REGISTRY}

RUN corepack enable \
 && corepack prepare pnpm@10.22.0 --activate

WORKDIR /repo

# 先只拷贝清单做依赖层缓存；锁定文件含全部 workspace importer，
# 因此 mobile/desktop 的 package.json 也要在场，配合 --filter 跳过其依赖安装
COPY package.json pnpm-lock.yaml pnpm-workspace.yaml .npmrc ./
COPY patches ./patches
COPY packages/types/package.json packages/types/package.json
COPY packages/core/package.json packages/core/package.json
COPY packages/ui/package.json packages/ui/package.json
COPY apps/web/package.json apps/web/package.json
COPY apps/mobile/package.json apps/mobile/package.json
COPY apps/desktop/package.json apps/desktop/package.json
RUN pnpm install --frozen-lockfile --filter @yuanai/web...

COPY packages ./packages
COPY apps/web ./apps/web
COPY tsconfig.base.json ./tsconfig.base.json

ARG NEXT_PUBLIC_API_URL=http://localhost:8000/api/v1
ENV NEXT_PUBLIC_API_URL=${NEXT_PUBLIC_API_URL} \
    NEXT_TELEMETRY_DISABLED=1
RUN pnpm --filter @yuanai/web build

# ---------- 运行时 ----------
FROM ${NODE_IMAGE}

ENV NODE_ENV=production \
    NEXT_TELEMETRY_DISABLED=1

WORKDIR /app
COPY --from=builder /repo/apps/web/.next/standalone ./
COPY --from=builder /repo/apps/web/.next/static ./apps/web/.next/static
COPY --from=builder /repo/apps/web/public ./apps/web/public

USER node

EXPOSE 3000

CMD ["node", "apps/web/server.js"]
