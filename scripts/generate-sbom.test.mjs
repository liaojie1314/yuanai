import assert from 'node:assert/strict'
import { mkdtemp, readFile, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import test from 'node:test'

import { buildSbom, parsePnpmLock, parseUvLock } from './generate-sbom.mjs'

test('parsePnpmLock 解析 packages: 段并剥除 peer/补丁后缀', () => {
  const lock = [
    "lockfileVersion: '9.0'",
    '',
    'importers:',
    "  .:",
    '    dependencies:',
    "      react@19.0.0(u7b)':", // importers 段不采集
    '',
    'packages:',
    '',
    '  7zip-bin@5.2.0:',
    '    resolution: {integrity: sha512-xxx}',
    '',
    "  '@babel/core@7.26.0(@babel/generator@7.26.0)':",
    '',
    "  'react-dom@19.0.0(react@19.0.0)(patch_hash)':",
    '',
    'snapshots:',
    '',
    "  'zeta@1.0.0':", // snapshots 段不采集
    '',
  ].join('\n')
  const seen = parsePnpmLock(lock)
  assert.equal(seen.size, 3)
  assert.deepEqual(seen.get('7zip-bin@5.2.0'), { name: '7zip-bin', version: '5.2.0' })
  assert.deepEqual(seen.get('@babel/core@7.26.0'), { name: '@babel/core', version: '7.26.0' })
  assert.deepEqual(seen.get('react-dom@19.0.0'), { name: 'react-dom', version: '19.0.0' })
  assert.ok(!seen.has('zeta@1.0.0'))
})

test('parseUvLock 解析 [[package]] 块且不受子段同名字段干扰', () => {
  const lock = [
    'version = 1',
    '',
    '[[package]]',
    'name = "fastapi"',
    'version = "0.115.0"',
    'source = { registry = "pypi" }',
    '',
    '[package.optional-dependencies]',
    'name = "不应被采集"',
    '',
    '[[package]]',
    'name = "pydantic"',
    'version = "2.9.0"',
    '',
  ].join('\n')
  const seen = parseUvLock(lock)
  assert.equal(seen.size, 2)
  assert.deepEqual(seen.get('fastapi@0.115.0'), { name: 'fastapi', version: '0.115.0' })
  assert.deepEqual(seen.get('pydantic@2.9.0'), { name: 'pydantic', version: '2.9.0' })
})

test('buildSbom 产出排序后的 CycloneDX 1.5 文档', async () => {
  const root = await mkdtemp(join(tmpdir(), 'yuanai-sbom-'))
  const out = join(root, 'sbom.json')
  const npm = new Map([
    ['zeta@1.0.0', { name: 'zeta', version: '1.0.0' }],
    ['alpha@2.0.0', { name: 'alpha', version: '2.0.0' }],
  ])
  const python = new Map([['fastapi@0.115.0', { name: 'fastapi', version: '0.115.0' }]])
  const total = buildSbom(npm, python, out, '1.2.3')

  assert.equal(total, 3)
  const bom = JSON.parse(await readFile(out, 'utf8'))
  assert.equal(bom.bomFormat, 'CycloneDX')
  assert.equal(bom.specVersion, '1.5')
  assert.equal(bom.metadata.component.version, '1.2.3')
  assert.deepEqual(
    bom.components.map((c) => c.name),
    ['alpha', 'fastapi', 'zeta'],
  )
  assert.equal(bom.components[0]?.purl, 'pkg:npm/alpha@2.0.0')
  assert.equal(bom.components[1]?.properties[0]?.value, 'pypi')
})
