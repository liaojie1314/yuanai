import assert from 'node:assert/strict'
import { spawnSync } from 'node:child_process'
import test from 'node:test'
import { fileURLToPath } from 'node:url'

test('轮换入口拒绝参数且不回显可能的密钥', () => {
  const result = spawnSync(
    process.execPath,
    [fileURLToPath(new URL('./rotate-secret-key.mjs', import.meta.url)), '--key', 'private-key'],
    { encoding: 'utf8' }
  )
  assert.equal(result.status, 1)
  assert.match(result.stderr, /不接受参数/)
  assert.doesNotMatch(result.stdout + result.stderr, /private-key/)
})
