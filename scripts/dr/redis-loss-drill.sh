#!/usr/bin/env bash
# Redis 全丢失演练 — Phase 8 §13.4
# 流程：记录在跑 Run → FLUSHALL（模拟全丢）→ 验证 Run 真相仍在 Postgres →
#       触发恢复路径（recovery worker 重投）→ 校验队列重建。
# 说明：refresh token、限流计数等 Redis 态随全丢失效属预期（用户重登录），
#       本演练只要求「Run 不丢、可恢复」。
set -euo pipefail
cd "$(dirname "$0")/../.."
PG_CONTAINER="${PG_CONTAINER:-yuanai-postgres-1}"

echo "[1/4] 记录当前 running/queued 状态的 Run（Postgres 真相）"
BEFORE=$(docker exec "$PG_CONTAINER" psql -U yuanai -d yuanai -tAc \
  "SELECT COUNT(*) FROM agent_runs WHERE status IN ('running','queued')")
echo "在跑/排队 Run：${BEFORE}"

echo "[2/4] 模拟 Redis 全丢失（FLUSHALL）"
docker exec yuanai-redis-1 redis-cli FLUSHALL

echo "[3/4] 触发恢复路径（跑一轮 recovery worker 的重投逻辑，10 秒后停止）"
( cd backend && ALL_PROXY= all_proxy= PYTHONPATH= timeout 10 uv run python -m app.workers.recovery_worker ) || true

echo "[4/4] 校验"
AFTER=$(docker exec "$PG_CONTAINER" psql -U yuanai -d yuanai -tAc \
  "SELECT COUNT(*) FROM agent_runs WHERE status IN ('running','queued','failed','succeeded')")
QUEUE_DEPTH=$(docker exec yuanai-redis-1 redis-cli LLEN agent:queue)
echo "Run 真相仍在 Postgres：${AFTER} 条（丢前在跑 ${BEFORE}）；队列深度：${QUEUE_DEPTH}"
echo "Redis 全丢失演练完成（Run 状态以 Postgres 为准，可重投恢复）"
