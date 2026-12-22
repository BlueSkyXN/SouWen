// 静态导入安装后的真实归档，验证两个入口共享同一实现与异常类。
import assert from 'node:assert/strict'
import { createRequire } from 'node:module'
import { SouWen, SouWenError, createFetchTransport } from 'souwen'
import * as optional from 'souwen/optional'
import checkHost from './check-host.cjs'
import helpers from './build/helpers.js'

const cjs = createRequire(import.meta.url)('souwen')

async function main() {
  assert.equal(cjs.SouWen, SouWen, 'both entries share one SouWen class')
  assert.equal(cjs.SouWenError, SouWenError, 'both entries share one SouWenError class')
  assert.equal(cjs.createFetchTransport, createFetchTransport)
  await checkHost({ SouWen, SouWenError, createFetchTransport }, optional)

  const cases = helpers.loadSearchCases()
  for (const fixture of cases) await helpers.assertSearchCase(SouWen, SouWenError, fixture)
  console.log(`import: ${cases.length} shared cases passed`)

  const cjsClient = new cjs.SouWen()
  assert.ok(cjsClient instanceof SouWen, 'CJS instance passes the ESM instanceof check')
  const esmInstance = new SouWen()
  assert.ok(esmInstance instanceof cjs.SouWen, 'ESM instance passes the CJS instanceof check')
  console.log('cross-entry instanceof: OK')

  // 一端实际抛错，另一端执行 instanceof。
  let thrown
  try {
    await new cjs.SouWen({
      apiTransport: async () => ({ status: 503, headers: { 'content-type': 'application/json' }, body: new Uint8Array(0) }),
    }).search({ domain: 'paper', query: 'ok', providers: ['crossref'] })
  } catch (error) {
    thrown = error
  }
  assert.ok(thrown instanceof SouWenError, 'CJS-thrown error passes the ESM instanceof check')
  assert.equal(thrown.code, 'provider_unavailable')
  console.log('cross-entry error instanceof: OK')
}

await main()
console.log('consumer.mjs done')
