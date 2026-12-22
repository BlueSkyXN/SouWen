// 从独立消费项目加载归档，与 Python、ESM 使用相同输入和期望。
const assert = require('node:assert/strict')
const sdk = require('souwen')
const { SouWen, SouWenError } = sdk
const optional = require('souwen/optional')
const checkHost = require('./check-host.cjs')
const { assertSearchCase, loadSearchCases } = require('./build/helpers.js')

async function main() {
  await checkHost(sdk, optional)
  const cases = loadSearchCases()
  for (const fixture of cases) await assertSearchCase(SouWen, SouWenError, fixture)
  console.log(`require: ${cases.length} shared cases passed`)

  // 同入口的异常执行 instanceof。
  let calls = 0
  const client = new SouWen({
    apiTransport: async () => {
      calls += 1
      return { status: 500, headers: {}, body: new Uint8Array(0) }
    },
  })
  await assert.rejects(
    client.search({ domain: 'paper', query: 'ok', providers: ['crossref'] }),
    (error) => error instanceof SouWenError && error.code === 'provider_unavailable',
  )
  assert.equal(calls, 1)
  console.log('CJS error instanceof: OK')

  // fetch 默认关闭。显式开启后，受限网址也必须在连接前被拒绝。
  await assert.rejects(
    () => client.fetch({ url: 'https://example.com/' }),
    (error) => error instanceof SouWenError && error.code === 'unsupported_capability',
  )
  assert.equal(calls, 1)
  const enabled = new SouWen({ allowPublicFetch: true })
  assert.deepEqual(enabled.capabilities.fetch, ['builtin-fetch'])
  await assert.rejects(
    enabled.fetch({ url: 'https://127.0.0.1/' }),
    (error) => error instanceof SouWenError && error.code === 'policy_blocked',
  )
  console.log('fetch gate: OK')
}

main().then(
  () => console.log('consumer.cjs done'),
  (error) => {
    console.error(error)
    process.exitCode = 1
  },
)
