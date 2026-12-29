// 只用宿主提供的标准 Response 回放 P01，验证归档公开入口和实际请求参数。
const assert = require('node:assert/strict')
const { assertDetailedCase, assertRequestMatches, loadParityCase } = require('./build/helpers.js')

module.exports = async function checkHost({ SouWen, SouWenError, createFetchTransport }, optional) {
  await assertDetailedCase(SouWen)
  console.log('detailed search parity: OK')
  // 导入独立入口无需安装增强库；只有调用所选工厂时才报告缺失能力。
  const unavailable = error => error instanceof SouWenError && error.code === 'unsupported_capability'
  assert.equal(typeof optional.createProxyTransport, 'function')
  assert.equal(typeof optional.createImpersTransport, 'function')
  await assert.rejects(optional.createImpitTransport(), unavailable)
  await assert.rejects(optional.createHtmlExtractor('defuddle'), unavailable)
  console.log('optional adapters unavailable on demand: OK')

  const fixture = loadParityCase()
  const [{ request, response }] = fixture.exchanges
  const calls = []
  const apiTransport = createFetchTransport(async (url, init) => {
    calls.push({ ...init, url: String(url) })
    return new Response(JSON.stringify(response.body), { status: response.status, headers: response.headers })
  })
  const client = new SouWen({ apiTransport, htmlExtractor: () => assert.fail('unexpected HTML extraction') })
  assert.deepEqual(client.capabilities.fetch, [])
  const input = { ...fixture.input, requestId: 'host-only', traceId: 'host-only', metadata: { id: 'host-only' } }
  await assert.rejects(client.search({ ...input, detailed: true }), { code: 'invalid_request' })
  assert.deepEqual(await client.search(input), fixture.expected)
  assert.equal(calls.length, 1)
  assertRequestMatches(calls[0], request)
  assert.doesNotMatch(JSON.stringify(calls[0]), /host-only/)
  assert.equal(calls[0].redirect, 'manual')
  assert.ok(calls[0].signal instanceof AbortSignal)
  console.log('host fetch transport: OK')
}
