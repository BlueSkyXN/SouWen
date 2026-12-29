#!/usr/bin/env node
// test:pack：打一次 .tgz，按白名单检查归档内容，安装进独立目录的真实消费者，
// 用 require 与 import 各自回放共享样本，并检查真实安装包的声明解析。
// 只安装本地归档：禁止安装脚本、审计联网和访问外部搜索服务。
import assert from 'node:assert/strict'
import { execFileSync, spawnSync } from 'node:child_process'
import { cpSync, lstatSync, mkdirSync, mkdtempSync, readdirSync, readFileSync, renameSync, rmSync, writeFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { tmpdir } from 'node:os'
import { dirname, join, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const packageRoot = resolve(dirname(fileURLToPath(import.meta.url)), '..')
const repoRoot = resolve(packageRoot, '..')
const keep = process.env.SOUWEN_KEEP_PACK === '1'

function step(title) {
  process.stdout.write(`\n== ${title}\n`)
}

function run(command, args, options = {}) {
  const result = spawnSync(command, args, {
    cwd: options.cwd ?? packageRoot,
    encoding: 'utf8',
    shell: false,
    env: { ...process.env, NODE_PATH: '' },
  })
  if (result.status !== 0) {
    process.stderr.write(`command failed: ${command} ${args.join(' ')}\n`)
    process.stderr.write(result.stdout ?? '')
    process.stderr.write(result.stderr ?? '')
    throw result.error ?? new Error(`${command} exited with ${result.status ?? result.signal}`)
  }
  return result
}

const workDir = mkdtempSync(join(tmpdir(), 'souwen-pack-'))
const consumerDir = join(workDir, 'consumer')
const tgzDir = join(workDir, 'tgz')

try {
  mkdirSync(tgzDir)
  mkdirSync(consumerDir)
  step('npm pack --json --ignore-scripts')
  const packResult = run('npm', ['pack', '--json', '--ignore-scripts', '--pack-destination', tgzDir])
  const packInfo = JSON.parse(packResult.stdout)[0]
  const archivePath = join(tgzDir, packInfo.filename)
  assert.equal(packInfo.name, 'souwen')
  console.log(`archive: ${packInfo.filename}`)

  step('archive content whitelist')
  const listing = execFileSync('tar', ['-tzf', archivePath], { encoding: 'utf8' })
    .split('\n')
    .filter((line) => line !== '')
  const allowedDist = /^package\/dist\/[\w/.-]+\.(js|d\.ts|mjs|d\.mts)$/
  const allowedTop = new Set(['package/package.json', 'package/README.md', 'package/LICENSE'])
  for (const path of listing) {
    const allowed = allowedTop.has(path) || allowedDist.test(path)
    assert.ok(allowed, `unexpected file in archive: ${path}`)
  }
  for (const required of ['package/package.json', 'package/README.md', 'package/LICENSE']) {
    assert.ok(listing.includes(required), `missing required archive file: ${required}`)
  }
  assert.ok(listing.some((path) => path === 'package/dist/index.js'), 'missing CJS entry')
  assert.ok(listing.some((path) => path === 'package/dist/index.d.ts'), 'missing CJS declaration')
  assert.ok(listing.some((path) => path === 'package/dist/esm.mjs'), 'missing ESM entry')
  assert.ok(listing.some((path) => path === 'package/dist/esm.d.mts'), 'missing ESM declaration')
  assert.ok(listing.includes('package/dist/optional.js'), 'missing optional entry')
  assert.ok(listing.includes('package/dist/optional.d.ts'), 'missing optional declaration')
  const forbidden = listing.filter(
    (path) =>
      /\.py[c]?$/i.test(path) ||
      /node_modules/.test(path) ||
      /(^|\/)(test|tests|fixtures|scripts)(\/|$)/.test(path),
  )
  assert.deepEqual(forbidden, [], 'archive must not carry tests, fixtures, scripts or Python files')
  console.log(`archive paths verified: ${listing.length}`)

  step('package manifest hygiene')
  const manifest = JSON.parse(
    execFileSync('tar', ['-xOzf', archivePath, 'package/package.json'], { encoding: 'utf8' }),
  )
  assert.equal(manifest.name, packInfo.name)
  assert.equal(manifest.version, packInfo.version)
  assert.equal(manifest.types, './dist/index.d.ts')
  assert.equal(manifest.private, true, 'local sample package stays private')
  const lock = JSON.parse(readFileSync(join(packageRoot, 'package-lock.json'), 'utf8'))
  assert.equal(manifest.version, lock.packages[''].version)
  for (const hook of ['preinstall', 'install', 'postinstall', 'prepack', 'prepare', 'postpack']) {
    assert.ok(!(hook in (manifest.scripts ?? {})), `archive must not define the ${hook} hook`)
  }
  assert.deepEqual(Object.keys(manifest.dependencies), ['parse5', 'saxes'])
  assert.deepEqual(manifest.dependencies, lock.packages[''].dependencies)
  const optionalPeers = [
    '@markdownee/trafilaturacore', '@mozilla/readability', 'defuddle', 'impers', 'impit', 'linkedom', 'undici',
  ]
  assert.deepEqual(Object.keys(manifest.peerDependencies).sort(), optionalPeers)
  assert.deepEqual(Object.keys(manifest.peerDependenciesMeta).sort(), optionalPeers)
  for (const name of optionalPeers) {
    assert.equal(manifest.peerDependenciesMeta[name].optional, true, `${name} must stay optional`)
  }
  assert.deepEqual(manifest.peerDependencies, lock.packages[''].peerDependencies)
  assert.deepEqual(manifest.peerDependenciesMeta, lock.packages[''].peerDependenciesMeta)
  assert.deepEqual(Object.keys(manifest.optionalDependencies ?? {}), [])

  step('install into a standalone consumer (offline, no scripts, no audit)')
  // 干净 CI 的 npm ci 只缓存锁定的 tarball，未必缓存了注册表的版本列表。
  // 消费项目只沿用运行依赖的锁记录，SDK 本身必须来自刚验过的归档。
  const tarball = `file:../tgz/${packInfo.filename}`
  const consumer = {
    name: 'souwen-pack-consumer',
    version: '1.0.0',
    private: true,
    dependencies: { [manifest.name]: tarball },
  }
  const packages = Object.fromEntries(
    Object.entries(lock.packages).filter(([path, pkg]) => path && !pkg.dev),
  )
  assert.deepEqual(Object.keys(packages).sort(), ['node_modules/entities', 'node_modules/parse5', 'node_modules/saxes', 'node_modules/xmlchars'])
  packages[''] = consumer
  packages[`node_modules/${manifest.name}`] = {
    version: manifest.version,
    resolved: tarball,
    integrity: packInfo.integrity,
    dependencies: manifest.dependencies,
    peerDependencies: manifest.peerDependencies,
    peerDependenciesMeta: manifest.peerDependenciesMeta,
  }
  writeFileSync(join(consumerDir, 'package.json'), JSON.stringify(consumer))
  writeFileSync(join(consumerDir, 'package-lock.json'), JSON.stringify({ lockfileVersion: 3, packages }))
  // 只复制测试工具和数据，保持 helpers.js 到样本的相对路径。两个消费者只从归档加载 SDK。
  const fixtures = join('tests', 'fixtures', 'parity')
  cpSync(join(repoRoot, fixtures), join(workDir, fixtures), { recursive: true })
  mkdirSync(join(consumerDir, 'build'))
  cpSync(join(packageRoot, 'build', 'helpers.js'), join(consumerDir, 'build', 'helpers.js'))
  const consumersSource = join(packageRoot, 'scripts', 'pack-consumers')
  for (const name of ['consumer.cjs', 'consumer.mjs', 'consumer.ts', 'consumer.mts', 'check-host.cjs']) {
    cpSync(join(consumersSource, name), join(consumerDir, name))
  }
  run(
    'npm',
    ['ci', '--offline', '--ignore-scripts', '--no-audit', '--no-fund'],
    { cwd: consumerDir },
  )
  const expectedTree = ['entities', 'parse5', 'saxes', manifest.name, 'xmlchars']
  const installedNames = readdirSync(join(consumerDir, 'node_modules')).filter(name => !name.startsWith('.'))
  assert.deepEqual(installedNames.sort(), expectedTree, 'default install must exclude all optional adapters')
  for (const name of expectedTree) {
    const dir = join(consumerDir, 'node_modules', name)
    assert.ok(lstatSync(dir).isDirectory())
    const installed = JSON.parse(readFileSync(join(dir, 'package.json'), 'utf8'))
    assert.equal(installed.name, name)
    assert.equal(installed.version, packages[`node_modules/${name}`].version)
    for (const hook of ['preinstall', 'install', 'postinstall']) {
      assert.ok(!(hook in (installed.scripts ?? {})), `${name} must not define the ${hook} hook`)
    }
  }
  console.log('verified default HTML and XML dependencies')

  step('CJS and ESM consumers replay the shared search cases without the HTML parser')
  // 仅移动临时消费项目的副本。两个独立进程都从冷启动检查搜索路径。
  const parser = join(consumerDir, 'node_modules', 'parse5')
  const parked = join(workDir, 'parked-parse5')
  renameSync(parser, parked)
  try {
    const consumerRequire = createRequire(join(consumerDir, 'consumer.cjs'))
    assert.throws(() => consumerRequire.resolve('parse5'), { code: 'MODULE_NOT_FOUND' })
    for (const script of ['consumer.cjs', 'consumer.mjs']) {
      const { stdout } = run('node', [script], { cwd: consumerDir })
      // 未完成的 Promise 不能阻止 Node 退出，必须确认实际运行到最后一项断言。
      assert.ok(stdout.trim().endsWith(`${script} done`), `${script} did not complete`)
      console.log(stdout.trim())
    }
  } finally {
    renameSync(parked, parser)
  }

  step('installed SDK replays the full source catalog through CommonJS and ESM')
  cpSync(join(packageRoot, 'build', 'catalog.test.js'), join(consumerDir, 'build', 'catalog.test.js'))
  const catalog = run('node', ['--test', '--test-reporter=tap', 'build/catalog.test.js'], { cwd: consumerDir })
  assert.match(catalog.stdout, /^# pass [1-9]\d*$/m)

  step('installed SDK checks publication dates, incomplete results and per-source failures')
  cpSync(join(packageRoot, 'build', 'detailed.test.js'), join(consumerDir, 'build', 'detailed.test.js'))
  const details = run('node', ['--test', '--test-reporter=tap', 'build/detailed.test.js'], { cwd: consumerDir })
  assert.match(details.stdout, /^# pass [1-9]\d*$/m)

  step('installed SDK replays shared fetch pages, response errors and rate limits')
  cpSync(join(packageRoot, 'build', 'fetch.test.js'), join(consumerDir, 'build', 'fetch.test.js'))
  const fetchCase = run('node', [
    '--test', '--test-reporter=tap', '--test-name-pattern=^(shared detailed fetch|special readers)', 'build/fetch.test.js',
  ], { cwd: consumerDir })
  assert.match(fetchCase.stdout, /^ok \d+ - special readers use only an existing Wayback snapshot/m)
  assert.match(fetchCase.stdout, /^ok \d+ - shared detailed fetch matches the Python SDK, CLI and HTTP page$/m)
  assert.match(fetchCase.stdout, /^ok \d+ - shared detailed fetch rate limits retain the source and Retry-After$/m)
  assert.match(fetchCase.stdout, /^ok \d+ - shared detailed fetch rejects partial pages and names the source of response errors$/m)

  step('TypeScript consumers resolve both declaration branches')
  const tsc = join(packageRoot, 'node_modules', '.bin', 'tsc')
  const tscFlags = [
    '--noEmit',
    '--strict',
    '--target',
    'es2022',
    '--lib',
    'es2022',
    '--typeRoots',
    join(packageRoot, 'node_modules', '@types'),
    '--types',
    'node',
    '--listFiles',
  ]
  for (const [format, resolution, source, declaration] of [
    ['commonjs', 'node10', 'consumer.ts', 'index.d.ts'],
    ['preserve', 'bundler', 'consumer.ts', 'esm.d.mts'],
    ['node16', 'node16', 'consumer.ts', 'index.d.ts'],
    ['node16', 'node16', 'consumer.mts', 'esm.d.mts'],
  ]) {
    const args = [...tscFlags, '--module', format, '--moduleResolution', resolution, source]
    const { stdout } = run(tsc, args, { cwd: consumerDir })
    const files = stdout.replaceAll('\\', '/').split(/\r?\n/)
    assert.ok(files.some((path) => path.endsWith(`/node_modules/souwen/dist/${declaration}`)))
    assert.ok(files.some((path) => path.endsWith('/node_modules/souwen/dist/optional.d.ts')))
    console.log(`${format}/${resolution} ${source} → ${declaration}`)
  }

  // 只交出已经通过实际安装、调用与声明检查的同一份归档。
  if (process.env.SOUWEN_PACK_OUTPUT) {
    const output = resolve(process.env.SOUWEN_PACK_OUTPUT)
    mkdirSync(output, { recursive: true })
    const saved = join(output, packInfo.filename)
    cpSync(archivePath, saved, { force: false, errorOnExist: true })
    console.log(`Verified archive: ${saved}`)
  }
  step('result')
  console.log(`PACK VERIFICATION OK — archive ${packInfo.filename} under Node ${process.version}`)
} finally {
  if (keep) {
    console.log(`workdir kept for inspection: ${workDir}`)
  } else {
    rmSync(workDir, { recursive: true, force: true })
  }
}
