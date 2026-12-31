import assert from 'node:assert/strict'
import test from 'node:test'

import { checkedDockerEndpoint, localServiceUrl, parseEnvironment } from './observability.mjs'

test('环境文件保留字面字符而不执行 shell 内容', () => {
  assert.deepEqual(
    parseEnvironment("# comment\nPORT=8000\nTOKEN='$(touch /tmp/never)'\nKEY=a=b\n"),
    {
      PORT: '8000',
      TOKEN: '$(touch /tmp/never)',
      KEY: 'a=b',
    }
  )
})

test('采集器只接受环回数据库并转换 Docker 主机地址', () => {
  const url = localServiceUrl('postgresql+asyncpg://user:password@127.0.0.1:5433/test', [
    'postgresql:',
  ])
  assert.equal(url.hostname, 'host.docker.internal')
  assert.equal(url.pathname, '/test')
  assert.throws(
    () => localServiceUrl('postgresql://user@production/database', ['postgresql:']),
    /本地/
  )
  assert.throws(() => localServiceUrl('https://localhost/database', ['postgresql:']), /本地/)
})

test('远程context不能被本地host覆盖，明确本地context可以忽略其他host', () => {
  assert.throws(
    () =>
      checkedDockerEndpoint(
        { DOCKER_CONTEXT: 'production', DOCKER_HOST: 'unix:///var/run/docker.sock' },
        'ssh://production'
      ),
    /本机/
  )
  assert.equal(
    checkedDockerEndpoint(
      { DOCKER_CONTEXT: 'local', DOCKER_HOST: 'ssh://production' },
      'unix:///var/run/docker.sock'
    ),
    'unix:///var/run/docker.sock'
  )
})
