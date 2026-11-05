#!/usr/bin/env bash
# PITR（时间点恢复）演练 — Phase 8 §13.4
# 前提：docker-compose.yml 的 postgres 已开 WAL 归档（archive_mode=on + /wal_archive 卷）
# 流程：基础备份 → 打标记 → 切 WAL → 从备份起一个 scratch 实例恢复到标记之后的时间点
#       → 校验标记存在且「灾难后写入」不存在 → 记录 RPO/RTO。
# 只读作用于主库；恢复实例是全新 scratch 容器，不动主库数据。
set -euo pipefail

PG_CONTAINER="${PG_CONTAINER:-yuanai-postgres-1}"
SCRATCH="${PG_CONTAINER}-pitr-drill"
TS_BEGIN=$(date +%s)

echo "[1/6] 基础备份（pg_basebackup，写入 wal_backup 卷）"
docker exec "$PG_CONTAINER" rm -rf /wal_backup/base
docker exec "$PG_CONTAINER" pg_basebackup -D /wal_backup/base -Fp -Xs -P -U yuanai

echo "[2/6] 打标记（灾难前最后一批合法数据）"
MARKER="pitr-drill-$(date +%s)"
docker exec "$PG_CONTAINER" psql -U yuanai -d yuanai -q \
  -c "INSERT INTO tenants (id, name, namespace, kind, created_at) VALUES (gen_random_uuid(), '${MARKER}', '${MARKER}', 'personal', now())"
# 灾难模拟数据（恢复目标时间之后写入，恢复后不应存在）
sleep 1
DISASTER_AT=$(date -u +%Y-%m-%dT%H:%M:%SZ)
docker exec "$PG_CONTAINER" psql -U yuanai -d yuanai -q \
  -c "INSERT INTO tenants (id, name, namespace, kind, created_at) VALUES (gen_random_uuid(), 'disaster-row', 'disaster-'||gen_random_uuid()::text, 'personal', now())"

echo "[3/6] 强制切 WAL 并等待归档"
docker exec "$PG_CONTAINER" psql -U yuanai -d yuanai -q -c 'SELECT pg_switch_wal()'
sleep 3

echo "[4/6] 从备份起恢复实例（恢复到 ${DISASTER_AT}，端口 5499）"
docker rm -f "$SCRATCH" >/dev/null 2>&1 || true
docker run -d --name "$SCRATCH" \
  -v yuanai_wal_archive:/wal_archive:ro \
  -v yuanai_wal_backup:/wal_backup:ro \
  -e POSTGRES_PASSWORD=password \
  -p 127.0.0.1:5499:5432 \
  "$(docker inspect --format '{{.Config.Image}}' "$PG_CONTAINER")" >/dev/null
# 用备份替换空数据目录并配置恢复
docker exec -u postgres "$SCRATCH" bash -lc '
  pkill postgres || true; sleep 2
  rm -rf /var/lib/postgresql/data/* 2>/dev/null || true
  cp -a /wal_backup/base/. /var/lib/postgresql/data/
  chmod 700 /var/lib/postgresql/data
  echo "restore_command = '\''cp /wal_archive/%f %p'\''" >> /var/lib/postgresql/data/postgresql.auto.conf
  echo "recovery_target_time = '\'''${DISASTER_AT}''\''" >> /var/lib/postgresql/data/postgresql.auto.conf
  echo "recovery_target_action = '\''promote'\''" >> /var/lib/postgresql/data/postgresql.auto.conf
  touch /var/lib/postgresql/data/recovery.signal
  exec postgres
' >/dev/null 2>&1 &

echo "[5/6] 等待恢复实例就绪"
for i in $(seq 1 60); do
  if docker exec "$SCRATCH" pg_isready -U yuanai >/dev/null 2>&1; then break; fi
  sleep 2
done
TS_READY=$(date +%s)

echo "[6/6] 校验"
MARKER_HIT=$(docker exec "$SCRATCH" psql -U yuanai -d yuanai -tAc "SELECT COUNT(*) FROM tenants WHERE name = '${MARKER}'")
DISASTER_HIT=$(docker exec "$SCRATCH" psql -U yuanai -d yuanai -tAc "SELECT COUNT(*) FROM tenants WHERE name = 'disaster-row'")
echo "标记行存在：${MARKER_HIT}（期望 1）；灾难行存在：${DISASTER_HIT}（期望 0）"
echo "RTO（备份+恢复全程）：$(( TS_READY - TS_BEGIN )) 秒；RPO：恢复目标 ${DISASTER_AT}（灾难前一刻）"
docker rm -f "$SCRATCH" >/dev/null
[ "$MARKER_HIT" = "1" ] && [ "$DISASTER_HIT" = "0" ] && echo "PITR 演练通过" || { echo "PITR 演练失败"; exit 1; }
