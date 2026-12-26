# SecretStore 主密钥轮换

本文说明 `DatabaseSecretStore` 的双密钥过渡与原子重加密流程。适用范围是数据库中
`db://` 引用的租户 Secret（MFA、Webhook 签名密钥、MCP 与工具连接凭据等）；
`env://` 环境变量 Secret 由部署直接管理，不参与本次重加密。

## 原理与安全约束

- 密文继续保持既有 AES-256-GCM 格式，AAD 绑定 `owner_id:secret_id`，引用、归属与记录 ID
  不变。
- 轮换窗口内，`SECRET_STORE_ENCRYPTION_KEY` 是新主密钥，只用于写入和新密文读取；
  `SECRET_STORE_PREVIOUS_ENCRYPTION_KEY` 是旧主钥，只用于读取尚未迁移的旧密文。
- `pnpm secrets:rotate` 在一个数据库事务中扫描并重加密全部旧密文，同时写入
  `secret.rotate` 审计事件。任意密文损坏、密钥不匹配、表锁超时或成功审计失败都会回滚
  整批更新；失败审计使用独立事务保存固定错误码。
- 命令只从部署环境读取密钥，不接受命令行参数，不输出凭据、密文、SQL 参数或数据库
  连接串。
- 两把密钥均不得与 `JWT_SECRET_KEY`、`EXECUTION_NODE_ENCRYPTION_KEY` 等其他密钥复用。

## 操作前准备

1. **确认当前版本与备份**：确认所有后端实例使用当前 `SECRET_STORE_ENCRYPTION_KEY`，
   并对数据库做可回滚备份。不要在仍有旧进程写入时切换主密钥。
2. **生成新主密钥**：在可信终端生成高熵随机值，例如：

   ```bash
   openssl rand -hex 32
   ```

3. **准备维护窗口**：轮换时会对 `secret_records` 加表锁并阻止并发写，应用读取仍可继续；
   应在无大量并发写入维护期间执行，并确保 API、Worker 与所有写进程都能在失败后统一切回。

## 轮换步骤

1. 在所有会读写 SecretStore 的部署环境中同时设置：

   ```dotenv
   SECRET_STORE_ENCRYPTION_KEY=<新主密钥>
   SECRET_STORE_PREVIOUS_ENCRYPTION_KEY=<当前旧主密钥>
   ```

   逐台滚动重启 API、Worker 与管理进程，确认所有进程都已加载新主钥与前钥；不要只更新
   单一进程，否则旧进程写出的密文会使用错误主钥，且其他进程无法一致判断读取结果。

2. 验证过渡窗口：在新进程读取一个现存 `db://` Secret 成功，并确认新写入使用新主钥
   （读路径会优先尝试主钥，再尝试前钥）。

3. 执行重加密命令：

   ```bash
   pnpm secrets:rotate
   ```

   成功时命令输出 JSON 计数，例如 `{"status":"success","rotated":3}`。再次执行应为
   `rotated: 0`，这是幂等行为，不会重写已使用新主钥的密文。并发执行会由表锁串行化。

4. 核对结果：
   - 检查审计日志存在成功的 `action=secret.rotate` 事件，`resource_type=secret_store`，
     `detail.rotated` 与命令输出一致；审计哈希链应可通过 `verify_chain` 验证。
   - 用新密钥验证现存引用可读取、租户隔离仍拒绝跨租户引用；确认没有业务进程使用旧主钥
     独自写入。
   - 确认命令未输出任何 Secret 值或连接串。

5. 退役旧主钥：只有在所有密文已成功迁移、所有进程已切换到新主钥、并且确认没有回滚需要后，
   从部署环境移除 `SECRET_STORE_PREVIOUS_ENCRYPTION_KEY`，再次滚动重启所有进程。之后读取
   旧密钥加密的残留密文应按预期 fail closed。

## 失败处理与回滚

命令失败时退出码非零，仅输出安全错误码；数据库中的旧密文保持不变（事务已回滚），并写入
带 `outcome=failure`、`detail.error_code` 的审计记录。常见错误码：

| 错误码                               | 含义                                                 |
| ------------------------------------ | ---------------------------------------------------- |
| `SECRET_ROTATION_KEYS_INVALID`       | 主钥缺失、前钥缺失或两把密钥相同                     |
| `SECRET_ROTATION_CIPHERTEXT_INVALID` | 存在无法用当前/前钥解密的密文、格式损坏或 AAD 不匹配 |
| `SECRET_ROTATION_DATABASE_ERROR`     | 表锁等待超时、审计写入失败或其他数据库错误           |
| `SECRET_ROTATION_ARGUMENTS_REJECTED` | 向管理命令传入了命令行参数                           |
| `SECRET_ROTATION_FAILED`             | 启动、配置或数据库连接失败（命令层固定安全码）       |

修复配置或损坏密文后可直接重试；重加密是幂等的，已迁移的数据不会被再次改写。

若需在移除旧主钥前回滚到旧主钥：把 `SECRET_STORE_ENCRYPTION_KEY` 改回旧主钥、把
`SECRET_STORE_PREVIOUS_ENCRYPTION_KEY` 设为新主钥并滚动重启，此时新旧密文仍都可读，
新写入会回到旧主钥；确认恢复后可在下次窗口重新执行同一流程。不要在仍有旧密文时直接删除
数据库记录或手工改写 `secret_records.ciphertext`。

## 自动化验证

仓库回归覆盖：

- 过渡窗口旧密文可读、新写入只用主钥、前钥退役后 fail closed；
- 跨租户、引用与归属保持不变；幂等重复执行和并行轮换串行化；
- 跨多个游标批次时坏密文、交换密文、错误前钥或成功审计失败均整批回滚；
- 表锁冲突与审计锁冲突有界失败，失败审计不包含凭据；
- 独立管理命令的真实进程执行、参数拒绝、配置/解密失败与输出脱敏。

运行聚焦回归（需要 PostgreSQL）：

```bash
cd backend
uv run pytest tests/integration/test_secret_store_rotation.py -q
uv run pytest tests/integration/test_secret_store.py -q
```

管理命令的入口是根目录 `package.json` 的 `secrets:rotate`，它先执行运行时检查，再调用
`backend/app/commands/rotate_secret_key.py`。不要在脚本或 CI 日志中回显密钥。
