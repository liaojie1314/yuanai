#!/usr/bin/env bash
# 只操作脚本本次创建且经过标签校验的隔离演练资源。
set -euo pipefail
cd "$(dirname "$0")/../.."
exec pnpm dr:drill --only object-versions "$@"
