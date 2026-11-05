# 灾难恢复演练记录（Phase 8 §13.4）

> 演练脚本在 `scripts/dr/`，本页记录**实测结果**（RPO/RTO 与结论）。
> 每次重跑演练后当次更新本页数据。

## 演练一：PostgreSQL 时间点恢复（PITR）

- 脚本：`scripts/dr/pitr-drill.sh`（前提：主 compose postgres 开 WAL 归档）
- 实测日期：**待填（T19）**
- 基础备份耗时：**待填** · 恢复就绪耗时（RTO）：**待填**
- RPO：恢复目标时间取「灾难写入前一刻」，标记行恢复 = 是，灾难行被排除 = **待填**

## 演练二：Redis 全丢失后从 DB 恢复 Run

- 脚本：`scripts/dr/redis-loss-drill.sh`
- 实测日期：**待填（T19）**
- 结论：Run 真相以 Postgres 为准，recovery 路径可重投；**待填**

## 演练三：对象存储版本恢复

- 脚本：`scripts/dr/minio-version-restore.sh`
- 实测日期：**待填（T19）**
- 结论：按 version-id 取回旧版本内容一致；**待填**

## 演练四：审计归档验证（哈希链完整性）

- 脚本：`scripts/dr/audit-verify.sh`
- 实测日期：**待填（T19）**
- 链长与结果：**待填**
