#!/usr/bin/env bash
# MinIO 对象版本恢复演练 — Phase 8 §13.4
# 流程：确认桶已开版本化 → 写 v1 → 覆盖写 v2 → 用版本 id 取回 v1 → 校验内容一致。
# 使用容器内 mc（MinIO Client 镜像按需拉起）；只操作 yuanai 桶下 dr-drill/ 前缀。
set -euo pipefail

MC="docker run --rm --network host -e MC_HOST_yuanai=http://minioadmin:minioadmin@127.0.0.1:9000 --entrypoint /usr/bin/mc"
KEY="dr-drill/version-restore-$(date +%s).txt"
V1="hello-v1"; V2="hello-v2"

echo "[1/5] 确认桶版本化已开启"
$MC version info yuanai 2>/dev/null || { echo "桶未开版本化，先开启"; $MC version enable yuanai; }

echo "[2/5] 写入 v1 并记录版本 id"
echo "$V1" | $MC pipe "yuanai/$KEY"
V1_ID=$($MC stat "yuanai/$KEY" --json | sed -n 's/.*"versionId":"\([^"]*\)".*/\1/p')

echo "[3/5] 覆盖写入 v2"
echo "$V2" | $MC pipe "yuanai/$KEY"

echo "[4/5] 按版本 id 取回 v1"
GOT=$($MC cat "yuanai/$KEY" --version-id "$V1_ID")

echo "[5/5] 校验"
echo "取回内容：${GOT}（期望 ${V1}）"
[ "$GOT" = "$V1" ] && echo "对象版本恢复演练通过" || { echo "对象版本恢复演练失败"; exit 1; }
$MC rm "yuanai/$KEY" >/dev/null
