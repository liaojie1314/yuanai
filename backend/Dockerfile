# yuanai 后端 — FastAPI + uv 多阶段构建
# 构建上下文为 backend/ 目录：
#   docker build -f backend/Dockerfile -t localhost:5000/yuanai/server:v<version> backend/
# 运行需通过环境变量注入 Postgres / Redis 连接（见 backend/app/core/config.py），
# 迁移用镜像内的 alembic：docker run ... alembic upgrade head

# ---------- 依赖与项目安装 ----------
# base 与 Python 包索引可通过 --build-arg 覆盖（网络受限地区：
#   --build-arg PYTHON_IMAGE=docker.1ms.run/library/python:3.12-slim-bookworm
#   --build-arg UV_DEFAULT_INDEX=https://pypi.tuna.tsinghua.edu.cn/simple
#   --build-arg APT_MIRROR=mirrors.tuna.tsinghua.edu.cn）
# uv 版本与 .github/workflows/ci.yml 的 UV_VERSION 保持一致
ARG PYTHON_IMAGE=python:3.12-slim-bookworm

FROM ${PYTHON_IMAGE} AS builder

ARG UV_DEFAULT_INDEX=https://pypi.org/simple
ENV UV_DEFAULT_INDEX=${UV_DEFAULT_INDEX} \
    UV_PYTHON_DOWNLOADS=never \
    UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy

RUN pip install --no-cache-dir -i ${UV_DEFAULT_INDEX} uv==0.11.3

WORKDIR /app

# 依赖层单独缓存：uv.lock 不变时跳过重新解析下载
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project

COPY app ./app
COPY alembic ./alembic
COPY alembic.ini pyproject.toml ./
RUN uv sync --frozen --no-dev

# ---------- 运行时 ----------
FROM ${PYTHON_IMAGE}

ARG APT_MIRROR=deb.debian.org
# curl 供 HEALTHCHECK 使用；tzdata 供容器内时间戳正确
RUN sed -i "s|deb.debian.org|${APT_MIRROR}|g" /etc/apt/sources.list.d/debian.sources \
 && apt-get update \
 && apt-get install -y --no-install-recommends curl tzdata \
 && rm -rf /var/lib/apt/lists/* \
 && useradd --uid 10001 --create-home --shell /usr/sbin/nologin yuanai

WORKDIR /app
COPY --from=builder /app/.venv /app/.venv
COPY --from=builder /app/app /app/app
COPY --from=builder /app/alembic /app/alembic
COPY --from=builder /app/alembic.ini /app/alembic.ini
COPY --from=builder /app/pyproject.toml /app/pyproject.toml

ENV PATH="/app/.venv/bin:$PATH" \
    PYTHONUNBUFFERED=1

USER yuanai

EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=3s --start-period=10s --retries=3 \
    CMD curl -fsS http://localhost:8000/health || exit 1

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]
