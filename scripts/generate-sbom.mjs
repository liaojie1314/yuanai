/**
 * 离线生成 CycloneDX SBOM（Phase 8 安全工程）。
 *
 * 数据源只有仓库内两份锁文件，**不发起任何网络请求**：
 * - npm 生态：解析 `pnpm-lock.yaml` 的 packages: 段（完整依赖图）
 * - Python 生态：解析 `backend/uv.lock` 的 [package] 块（name/version）
 *
 * 用法：node scripts/generate-sbom.mjs [--out <路径>]
 * 默认输出 ./sbom.cdx.json（生成物，不入仓）。
 */
import { readFileSync, writeFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

import { err, log, ok } from './_utils.mjs'

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..')

/**
 * 遍历 pnpm ls --json 的依赖树，收集去重后的 {name, version}。
 *
 * @param {unknown} node 依赖树节点（递归结构 {dependencies: {...}}）
 * @param {Map<string, string>} seen 以 name@version 为键的去重表
 */
function collectNpm(node, seen) {
  if (node === null || typeof node !== 'object') return
  const deps = /** @type {Record<string, Record<string, unknown>>} */ (node).dependencies
  if (deps === null || typeof deps !== 'object') return
  for (const [name, info] of Object.entries(deps)) {
    const version = typeof info?.version === 'string' ? info.version : ''
    if (version) seen.set(`${name}@${version}`, { name, version })
    collectNpm(info, seen)
  }
}

/**
 * 解析 pnpm-lock.yaml 的 packages: 段，收集全部第三方 name@version。
 *
 * 不用 `pnpm ls --json --depth Infinity`：pnpm 10 在大型 workspace（如 apps/mobile）
 * 上会 OOM 崩溃（V8 堆耗尽，exit 134）。锁文件本身即完整依赖图，直接解析。
 * 键形如 `name@version` / `'@scope/name@version'`，可带 `(peer@x)` 对等后缀与
 * `(patch_hash)` 补丁后缀，全部剥除；版本必须以数字开头，借以跳过段内字段行。
 *
 * @param {string} lockText pnpm-lock.yaml 原文
 * @returns {Map<string, {name: string, version: string}>} 以 name@version 为键
 */
function parsePnpmLock(lockText) {
  const seen = new Map()
  let section = ''
  for (const rawLine of lockText.split('\n')) {
    if (/^[A-Za-z][\w-]*:/.test(rawLine)) {
      section = rawLine.split(':')[0] ?? ''
      continue
    }
    if (section !== 'packages') continue
    const match = /^  (.+):$/.exec(rawLine)
    const rawKey = match?.[1]
    if (rawKey === undefined || rawKey === '') continue
    let key = rawKey.replace(/^'|'$/g, '')
    if (key === '' || /^\s/.test(key)) continue
    // 剥除全部 (…) 后缀（peer 解析与补丁哈希），可能嵌套/重复
    for (let prev = ''; prev !== key;) {
      prev = key
      key = key.replace(/\([^()]*\)$/, '')
    }
    const at = key.lastIndexOf('@')
    if (at <= 0) continue
    const name = key.slice(0, at)
    const version = key.slice(at + 1)
    if (name === '' || !/^\d/.test(version)) continue
    seen.set(`${name}@${version}`, { name, version })
  }
  return seen
}

/**
 * 解析 uv.lock 中的全部 [[package]] 块。
 *
 * uv.lock 的每个 [[package]] 段都含 name 与 version 两行；用分段而非逐行状态机，
 * 避免 [package.optional-dependencies] 等子段的同名字段混入。
 *
 * @param {string} lockText uv.lock 原文
 * @returns {Map<string, {name: string, version: string}>} 以 name@version 为键
 */
function parseUvLock(lockText) {
  const seen = new Map()
  for (const block of lockText.split(/^\[\[package\]\]/m).slice(1)) {
    // name/version 是段直属键，取段内第一个 `[` 前的内容即可
    const own = block.split(/^\[/m)[0] ?? block
    const name = /^name\s*=\s*"([^"]+)"/m.exec(own)?.[1]
    const version = /^version\s*=\s*"([^"]+)"/m.exec(own)?.[1]
    if (name && version) seen.set(`${name}@${version}`, { name, version })
  }
  return seen
}

/**
 * 组装 CycloneDX 1.5 文档并写盘。
 *
 * @param {Map<string, {name: string, version: string}>} npm
 * @param {Map<string, {name: string, version: string}>} python
 * @param {string} outPath 输出路径
 * @param {string} appVersion 应用版本号（取根 package.json）
 */
function buildSbom(npm, python, outPath, appVersion) {
  const toComponent = (item, ecosystem) => ({
    type: 'library',
    'bom-ref': `pkg:${ecosystem}/${item.name}@${item.version}`,
    name: item.name,
    version: item.version,
    purl: `pkg:${ecosystem}/${item.name}@${item.version}`,
    properties: [{ name: 'yuanai:ecosystem', value: ecosystem }],
  })
  const components = [
    ...[...npm.values()].map((i) => toComponent(i, 'npm')),
    ...[...python.values()].map((i) => toComponent(i, 'pypi')),
  ].sort((a, b) => `${a.name}@${a.version}`.localeCompare(`${b.name}@${b.version}`))
  const bom = {
    bomFormat: 'CycloneDX',
    specVersion: '1.5',
    serialNumber: `urn:uuid:${crypto.randomUUID()}`,
    version: 1,
    metadata: {
      timestamp: new Date().toISOString(),
      component: { type: 'application', name: 'yuanai', version: appVersion },
    },
    components,
  }
  writeFileSync(outPath, `${JSON.stringify(bom, null, 2)}\n`, 'utf8')
  return components.length
}

function main() {
  const outFlag = process.argv.indexOf('--out')
  const outPath = resolve(
    ROOT,
    outFlag > 0 && process.argv[outFlag + 1] ? process.argv[outFlag + 1] : 'sbom.cdx.json'
  )

  log('解析 pnpm-lock.yaml（完整依赖图，无网络请求）')
  const npm = parsePnpmLock(readFileSync(resolve(ROOT, 'pnpm-lock.yaml'), 'utf8'))
  if (npm.size === 0) err('pnpm-lock.yaml 未解析到任何 packages 条目')

  log('解析 backend/uv.lock')
  const python = parseUvLock(readFileSync(resolve(ROOT, 'backend/uv.lock'), 'utf8'))
  if (python.size === 0) err('uv.lock 未解析到任何 [package] 块')

  const appVersion =
    JSON.parse(readFileSync(resolve(ROOT, 'package.json'), 'utf8')).version ?? '0.0.0'
  const total = buildSbom(npm, python, outPath, appVersion)
  ok(`SBOM 已生成：${outPath}（npm ${npm.size} + pypi ${python.size} = ${total} 个组件）`)
}

if (process.argv[1] && resolve(process.argv[1]) === fileURLToPath(import.meta.url)) main()

export { parsePnpmLock, parseUvLock, buildSbom }
