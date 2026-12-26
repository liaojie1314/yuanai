#!/usr/bin/env node
/** 使用部署环境的双密钥执行后端原子重加密，密钥不得通过命令行传递。 */
import { fileURLToPath } from 'node:url'

import { err, run } from './_utils.mjs'

if (process.argv.length !== 2) {
  err('轮换命令不接受参数；请通过部署环境配置主密钥与上一把密钥。')
}

run('uv', ['run', 'python', '-m', 'app.commands.rotate_secret_key'], {
  cwd: fileURLToPath(new URL('../backend/', import.meta.url)),
})
