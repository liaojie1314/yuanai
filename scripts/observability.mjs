import { spawn } from 'node:child_process'
import { randomBytes } from 'node:crypto'
import { chmod, copyFile, mkdir, readFile, readdir, writeFile } from 'node:fs/promises'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath, pathToFileURL } from 'node:url'

const root = resolve(dirname(fileURLToPath(import.meta.url)), '..')
const runtime = join(root, '.codex', 'observability')
const envFile = join(runtime, 'config.env')
const project = 'yuanai-observability'
let dockerEndpoint

/** Docker context 优先于 host；验证后固定使用本机 socket。 */
export function checkedDockerEndpoint(environment, contextEndpoint) {
  const endpoint =
    environment.DOCKER_CONTEXT || !environment.DOCKER_HOST
      ? contextEndpoint
      : environment.DOCKER_HOST
  if (!/^(unix:\/\/\/|npipe:\/\/\/\/\.\/pipe\/)/.test(endpoint))
    throw new Error('只允许本机 Docker context')
  return endpoint
}

/** 只解析本地配置的键值，不执行 shell 展开或输出凭据。 */
export function parseEnvironment(text) {
  return Object.fromEntries(
    text.split('\n').flatMap((line) => {
      const match = /^([A-Z][A-Z0-9_]*)=(.*)$/.exec(line.trim())
      if (!match) return []
      const value = match[2].replace(/^(['"])(.*)\1$/, '$2')
      return [[match[1], value]]
    })
  )
}

/** 拒绝非环回应用地址，采集不会意外连接到生产服务。 */
export function localServiceUrl(value, protocol) {
  const url = new URL(value.replace('postgresql+asyncpg:', 'postgresql:'))
  if (
    !protocol.includes(url.protocol) ||
    !['localhost', '127.0.0.1', '[::1]'].includes(url.hostname)
  ) {
    throw new Error('观测采集仅接受本地服务地址')
  }
  url.hostname = 'host.docker.internal'
  return url
}

function command(binary, args, { capture = false, env = process.env } = {}) {
  return new Promise((resolvePromise, reject) => {
    const childEnv =
      binary === 'docker'
        ? Object.fromEntries(
            Object.entries(env).filter(
              ([key]) =>
                ![
                  'DOCKER_CONTEXT',
                  'DOCKER_HOST',
                  'DOCKER_TLS_VERIFY',
                  'DOCKER_CERT_PATH',
                ].includes(key)
            )
          )
        : env
    const child = spawn(
      binary,
      binary === 'docker' && dockerEndpoint ? ['--host', dockerEndpoint, ...args] : args,
      {
        cwd: root,
        env: childEnv,
        stdio: capture ? ['ignore', 'pipe', 'pipe'] : 'inherit',
        shell: false,
      }
    )
    const output = []
    const errors = []
    child.stdout?.on('data', (chunk) => output.push(chunk))
    child.stderr?.on('data', (chunk) => errors.push(chunk))
    child.once('error', reject)
    child.once('exit', (code) => {
      if (code === 0) resolvePromise(Buffer.concat(output).toString().trim())
      else
        reject(
          new Error(
            `${binary} ${args[0]} 退出 ${code}${capture ? `: ${Buffer.concat(errors).toString().trim()}` : ''}`
          )
        )
    })
  })
}

async function prepareConfiguration(options) {
  await mkdir(runtime, { recursive: true, mode: 0o700 })
  let values
  try {
    values = parseEnvironment(await readFile(envFile, 'utf8'))
  } catch (error) {
    if (error.code !== 'ENOENT') throw error
    values = Object.fromEntries(
      [
        'POSTGRES_PASSWORD',
        'REDIS_PASSWORD',
        'MINIO_PASSWORD',
        'CLICKHOUSE_PASSWORD',
        'AUTH_SECRET',
        'SALT',
        'ENCRYPTION_KEY',
        'ADMIN_PASSWORD',
      ].map((key) => [`OBS_${key}`, randomBytes(32).toString('hex')])
    )
    values.OBS_RUN_ID = `yuanai-observability-${randomBytes(6).toString('hex')}`
    values.OBS_LANGFUSE_PUBLIC_KEY = `pk-lf-${randomBytes(16).toString('hex')}`
    values.OBS_LANGFUSE_SECRET_KEY = `sk-lf-${randomBytes(16).toString('hex')}`
  }
  values.OBS_RUNTIME_DIR = runtime
  values.OBS_DOCKER_ENDPOINT = dockerEndpoint
  values.OBS_LANGFUSE_OTLP_AUTH = Buffer.from(
    `${values.OBS_LANGFUSE_PUBLIC_KEY}:${values.OBS_LANGFUSE_SECRET_KEY}`
  ).toString('base64')
  values.OBS_POSTGRES_EXPORTER_DSN = `postgresql://observability:${values.OBS_POSTGRES_PASSWORD}@telemetry-postgres:5432/yuanai_observability_probe?sslmode=disable`
  values.OBS_REDIS_EXPORTER_ADDR = 'redis://telemetry-redis:6379'
  values.OBS_REDIS_EXPORTER_PASSWORD = values.OBS_REDIS_PASSWORD
  let redisDatabase = '2'
  if (options.appEnv) {
    const app = parseEnvironment(await readFile(resolve(root, options.appEnv), 'utf8'))
    values.OBS_POSTGRES_EXPORTER_DSN = localServiceUrl(app.DATABASE_URL, ['postgresql:']).toString()
    const redis = localServiceUrl(app.REDIS_URL, ['redis:', 'rediss:'])
    values.OBS_REDIS_EXPORTER_ADDR = redis.toString()
    values.OBS_REDIS_EXPORTER_PASSWORD = decodeURIComponent(redis.password)
    redisDatabase = redis.pathname.slice(1) || '0'
    if (!/^\d+$/.test(redisDatabase)) throw new Error('Redis database 必须是整数')
  }
  values.OBS_REDIS_CHECK_KEYS = [
    'agent:queue',
    'agent:processing',
    'agent:dlq',
    ...[
      'agent_worker',
      'recovery_worker',
      'memory_worker',
      'automation_scheduler',
      'node_sweeper',
    ].map((name) => `worker:heartbeat:${name}`),
  ]
    .map((key) => `db${redisDatabase}=${key}`)
    .join(',')
  await writeFile(
    envFile,
    Object.entries(values)
      .map(([key, value]) => `${key}=${value}`)
      .join('\n') + '\n',
    { mode: 0o600 }
  )
  await chmod(envFile, 0o600)
  await writeFile(
    join(runtime, 'backend-targets.json'),
    JSON.stringify([{ targets: [`host.docker.internal:${options.backendPort}`] }]) + '\n'
  )
  const dashboards = join(runtime, 'dashboards')
  await mkdir(dashboards, { recursive: true })
  for (const name of await readdir(join(root, 'observability/grafana/dashboards'))) {
    if (name.endsWith('.json'))
      await copyFile(join(root, 'observability/grafana/dashboards', name), join(dashboards, name))
  }
  const runbooks = [
    'alert-run-failure',
    'alert-approval-stall',
    'kill-switch',
    'provider-circuit',
    'dlq-reconciliation',
  ]
  const panels = await Promise.all(
    runbooks.map(async (name, index) => ({
      id: index + 1,
      title: name,
      type: 'text',
      gridPos: { h: 20, w: 24, x: 0, y: index * 20 },
      options: {
        mode: 'markdown',
        content: await readFile(join(root, 'docs/runbooks', `${name}.md`), 'utf8'),
      },
    }))
  )
  await writeFile(
    join(dashboards, 'runbooks.json'),
    JSON.stringify(
      { uid: 'yuanai-runbooks', title: 'YuanAI 运行手册', schemaVersion: 39, panels },
      null,
      2
    ) + '\n'
  )
  return values
}

async function main(args) {
  const options = { backendPort: 8000, appEnv: null, stop: false }
  for (let i = 0; i < args.length; i += 1) {
    if (args[i] === '--') continue
    if (args[i] === '--stop') options.stop = true
    else if (args[i] === '--backend-port') options.backendPort = Number(args[++i])
    else if (args[i] === '--app-env') options.appEnv = args[++i]
    else throw new Error(`未知参数：${args[i]}`)
  }
  if (
    !Number.isInteger(options.backendPort) ||
    options.backendPort < 1024 ||
    options.backendPort > 65535
  )
    throw new Error('后端端口无效')
  const context = JSON.parse(
    await command(
      'docker',
      ['context', 'inspect', ...(process.env.DOCKER_CONTEXT ? [process.env.DOCKER_CONTEXT] : [])],
      { capture: true }
    )
  )[0]
  dockerEndpoint = checkedDockerEndpoint(process.env, context.Endpoints.docker.Host)
  const values = options.stop
    ? parseEnvironment(await readFile(envFile, 'utf8'))
    : await prepareConfiguration(options)
  const compose = [
    'compose',
    '-p',
    project,
    '--env-file',
    envFile,
    '-f',
    join(root, 'docker-compose.observability.yml'),
  ]
  if (options.stop) {
    const ids = (await command('docker', [...compose, 'ps', '-a', '-q'], { capture: true }))
      .split('\n')
      .filter(Boolean)
    for (const id of ids) {
      const [container] = JSON.parse(await command('docker', ['inspect', id], { capture: true }))
      if (container.Config.Labels['org.yuanai.observability'] !== values.OBS_RUN_ID)
        throw new Error('拒绝停止不属于本配置的容器')
    }
    await command('docker', [...compose, 'down'])
    console.log('可观测容器已停止，数据卷保留。')
    return
  }
  await command('docker', [...compose, 'config', '--quiet'])
  await command('docker', [
    ...compose,
    'up',
    '-d',
    '--wait',
    '--wait-timeout',
    '120',
    '--pull',
    'never',
    'telemetry-postgres',
    'telemetry-redis',
    'telemetry-minio',
    'clickhouse',
  ])
  await command('uv', [
    '--directory',
    'backend',
    'run',
    'python',
    '../scripts/observability_bootstrap.py',
    '--bucket',
  ])
  await command('docker', [
    ...compose,
    'up',
    '-d',
    '--wait',
    '--wait-timeout',
    '180',
    '--pull',
    'never',
  ])
  await command('uv', [
    '--directory',
    'backend',
    'run',
    'python',
    '../scripts/observability_bootstrap.py',
    '--glitchtip',
  ])
  const langfusePort = values.OBS_LANGFUSE_PORT || '3001'
  const prometheusPort = values.OBS_PROMETHEUS_PORT || '9090'
  console.log(
    `可观测栈已启动：Langfuse http://127.0.0.1:${langfusePort}，Grafana http://127.0.0.1:3002，GlitchTip http://127.0.0.1:3003，Prometheus http://127.0.0.1:${prometheusPort}。`
  )
  console.log(`本地引导凭据保存在 ${envFile}，权限 600。`)
}

if (process.argv[1] && import.meta.url === pathToFileURL(resolve(process.argv[1])).href) {
  main(process.argv.slice(2)).catch((error) => {
    console.error(error.message)
    process.exitCode = 1
  })
}
