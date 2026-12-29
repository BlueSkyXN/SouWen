import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { test } from 'node:test'
import { SouWen, SouWenError } from 'souwen'
import type { ApiReply, ApiTransport } from 'souwen'
import {
  assertDeepEqual,
  assertRejectsCode,
  bodyReply,
  fixtureTransport,
  jsonReply,
  loadParityCase,
} from './helpers.js'

/** 输入校验、能力声明、抓取关闭、取消、限流、超时与上游失败分类。 */

function crossrefBody(items: unknown, totalResults: unknown): unknown {
  return { status: 'ok', message: { 'total-results': totalResults, items } }
}

function sampleItem(doi = '10.1234/souwen-demo'): Record<string, unknown> {
  return {
    DOI: doi,
    title: ['Synthetic study of optical network reliability'],
    abstract: '<jats:p>Illustrative abstract.</jats:p>',
    author: [{ given: 'Ada', family: 'Example' }],
    'published-online': { 'date-parts': [[2025, 4, 2]] },
    type: 'journal-article',
  }
}

test('capabilities lists implemented sources and keeps fetch closed', () => {
  const client = new SouWen()
  assert.deepEqual(client.capabilities.search.slice(0, 4), ['crossref', 'openalex', 'ietf', 'github'])
  assert.equal(client.capabilities.search.length, 32)
  assert.deepEqual(client.capabilities.fetch, [])
  assert.deepEqual(new SouWen({ allowPublicFetch: true }).capabilities.fetch, ['builtin-fetch'])
})

test('published capability notes match the installed registry for both actions', () => {
  const notes = readFileSync(join(__dirname, '..', 'compatibility.md'), 'utf8')
  const disabled = async () => assert.fail('capability checks must not make requests')
  const client = new SouWen({ allowPublicFetch: true, additionalReaders: ['arxiv_fulltext', 'jina_reader', 'wayback'], sourceTransports: {
    epo_ops: disabled, patentsview: disabled, searxng: disabled, uspto_odp: disabled, youtube: disabled,
  } })
  for (const action of ['search', 'fetch'] as const) {
    const row = notes.split('\n').find(line => line.startsWith(`| ${action} | 已实现 |`))
    assert.ok(row, action)
    const sources = Array.from(row.split('|')[3]!.matchAll(/`([\w-]+)`/g), match => match[1])
    assert.deepEqual(sources, client.capabilities[action])
  }
})

test('input validation rejects malformed input before any network activity', async () => {
  const requests: unknown[] = []
  const transport: ApiTransport = async (request) => {
    requests.push(request)
    return jsonReply(crossrefBody([], 0))
  }
  const client = new SouWen({ apiTransport: transport })
  const cases: { input: unknown, code: string }[] = [
    { input: null, code: 'invalid_request' },
    { input: 'query', code: 'invalid_request' },
    { input: { domain: 'paper', query: '' }, code: 'invalid_request' },
    { input: { domain: 'paper', query: '   ' }, code: 'invalid_request' },
    { input: { domain: 'paper' }, code: 'invalid_request' },
    { input: { domain: 'paper', query: 42 }, code: 'invalid_request' },
    {
      input: { domain: 'paper', query: '光'.repeat(4097) },
      code: 'invalid_request',
    },
    {
      input: { domain: 'paper', query: 'x'.repeat(4096) + '光' },
      code: 'invalid_request',
    },
    { input: { domain: 'paper', query: 'ok', limit: 0 }, code: 'invalid_request' },
    { input: { domain: 'paper', query: 'ok', limit: 101 }, code: 'invalid_request' },
    { input: { domain: 'paper', query: 'ok', limit: 2.5 }, code: 'invalid_request' },
    { input: { domain: 'paper', query: 'ok', providers: [] }, code: 'invalid_request' },
    {
      input: { domain: 'paper', query: 'ok', providers: ['crossref', 'crossref'] },
      code: 'invalid_request',
    },
    {
      input: { domain: 'paper', query: 'ok', providers: ['crossref', 'not-registered'] },
      code: 'unsupported_capability',
    },
    {
      input: { domain: 'paper', query: 'ok', providers: ['unknown'] },
      code: 'unsupported_capability',
    },
    {
      input: { domain: 'code', query: 'ok', providers: ['crossref'] },
      code: 'invalid_request',
    },
    { input: { domain: 'unknown', query: 'ok' }, code: 'unsupported_capability' },
    { input: { domain: 'paper', query: 'ok', providers: ['openalex', 'github'] }, code: 'invalid_request' },
    { input: { domain: 'paper', query: 'ok', signal: 'nope' }, code: 'invalid_request' },
  ]
  for (const { input, code } of cases) {
    const error = await assertRejectsCode(client.search(input as never), code, JSON.stringify(input))
    assert.ok(error instanceof SouWenError)
  }
  assert.equal(requests.length, 0, 'no network activity for rejected input')

  // 原始长度（含首尾空白）不超过 4096 个码点是允许边界。
  const { transport: okTransport } = fixtureTransport(loadParityCase())
  const okClient = new SouWen({ apiTransport: okTransport })
  await okClient.search({ domain: 'paper', providers: ['crossref'], query: ` ${'光'.repeat(4094)} ` })
})

test('query length is measured in code points, not UTF-16 units', async () => {
  // 😀 占两个 UTF-16 码元：4096 个码点 = 4097 个码元，合法；再长一位即拒绝。
  const transport: ApiTransport = async () => jsonReply(crossrefBody([], 0))
  const client = new SouWen({ apiTransport: transport })
  await client.search({ domain: 'paper', providers: ['crossref'], query: `😀${'a'.repeat(4095)}` })
  await assertRejectsCode(
    client.search({ domain: 'paper', query: `😀${'a'.repeat(4096)}` }),
    'invalid_request',
  )
})

test('P02 empty result is a success with matched zero', async () => {
  const transport: ApiTransport = async () => jsonReply(crossrefBody([], 0))
  const client = new SouWen({ apiTransport: transport })
  const result = await client.search({ domain: 'paper', query: 'nothing matches', providers: ['crossref'], limit: 5 })
  assert.deepEqual(result.items, [])
  assert.equal(result.meta.partial, false)
  assert.deepEqual(result.meta.succeeded, ['crossref'])
  assert.deepEqual(result.counts, [
    { provider: 'crossref', returned: 0, matched: 0, status: 'reported', relation: 'eq' },
  ])
})

test('P03 malformed upstream responses keep their original classification', async () => {
  const cases: { name: string, reply: ApiReply, code: string }[] = [
    {
      name: 'non-JSON body',
      reply: bodyReply(new Uint8Array(Buffer.from('<html>not json</html>'))),
      code: 'invalid_upstream_response',
    },
    {
      name: 'DOI missing invalidates the whole response',
      reply: jsonReply(crossrefBody([{ title: ['No DOI here'] }], 1)),
      code: 'invalid_upstream_response',
    },
    {
      name: 'DOI with a malformed prefix',
      reply: jsonReply(crossrefBody([sampleItem('not-a-doi')], 1)),
      code: 'invalid_upstream_response',
    },
    {
      name: 'blank title',
      reply: jsonReply(crossrefBody([{ DOI: '10.1234/x', title: ['   '] }], 1)),
      code: 'invalid_upstream_response',
    },
    {
      name: 'total smaller than parsed page',
      reply: jsonReply(crossrefBody([sampleItem()], 0)),
      code: 'invalid_upstream_response',
    },
    {
      name: 'more items than requested rows',
      reply: jsonReply(crossrefBody([sampleItem('10.1234/a'), sampleItem('10.1234/b'), sampleItem('10.1234/c')], 3)),
      code: 'invalid_upstream_response',
    },
    {
      name: 'message is not an object',
      reply: jsonReply({ status: 'ok', message: 7 }),
      code: 'invalid_upstream_response',
    },
    {
      name: 'items is not iterable at all',
      reply: jsonReply(crossrefBody(42, 0)),
      code: 'invalid_upstream_response',
    },
  ]
  for (const { name, reply, code } of cases) {
    const client = new SouWen({ apiTransport: async () => reply })
    await assertRejectsCode(
      // limit 2 使“返回条数多于 rows”的用例可以触发（Python len(results) > limit）。
      client.search({ domain: 'paper', query: 'ok', providers: ['crossref'], limit: 2 }),
      code,
      name,
    )
  }
})

test('string total-results becomes unknown instead of zero', async () => {
  // Python reported_count 只接受非负整数：字符串命中量不可采信，也不判失败。
  const transport: ApiTransport = async () => jsonReply(crossrefBody([], '1'))
  const client = new SouWen({ apiTransport: transport })
  const result = await client.search({ domain: 'paper', query: 'ok', providers: ['crossref'] })
  assert.deepEqual(result.counts, [
    { provider: 'crossref', returned: 0, matched: null, status: 'unknown', relation: null },
  ])
})

test('HTTP status mapping mirrors the Python transport taxonomy', async () => {
  const cases: { name: string, status: number, code: string, headers?: Record<string, string> }[] = [
    { name: '429 without header', status: 429, code: 'rate_limited' },
    { name: '500', status: 500, code: 'provider_unavailable' },
    { name: '503', status: 503, code: 'provider_unavailable' },
    { name: '401', status: 401, code: 'provider_unavailable' },
    { name: '403', status: 403, code: 'provider_unavailable' },
    { name: '400', status: 400, code: 'invalid_upstream_response' },
  ]
  for (const { name, status, code, headers } of cases) {
    const client = new SouWen({ apiTransport: async () => jsonReply({}, status, headers) })
    await assertRejectsCode(
      client.search({ domain: 'paper', query: 'ok', providers: ['crossref'] }),
      code,
      name,
    )
  }
})

test('string items invalidate the response even when the total is valid', async () => {
  const transport: ApiTransport = async () => jsonReply(crossrefBody('nope', 1))
  const client = new SouWen({ apiTransport: transport })
  await assertRejectsCode(client.search({ domain: 'paper', query: 'ok', providers: ['crossref'] }), 'invalid_upstream_response')
})

test('a 404 passed to the Crossref parser still requires a work list', async () => {
  const transport: ApiTransport = async () => jsonReply({ status: 'error' }, 404)
  const client = new SouWen({ apiTransport: transport })
  await assertRejectsCode(client.search({ domain: 'paper', query: 'ok', providers: ['crossref'] }), 'invalid_upstream_response')
})

test('single rate limit keeps retryAfterSeconds and pauses the source', async () => {
  let calls = 0
  const transport: ApiTransport = async () => {
    calls += 1
    return jsonReply({}, 429, { 'retry-after': '30' })
  }
  const client = new SouWen({ apiTransport: transport })
  const error = await assertRejectsCode(
    client.search({ domain: 'paper', query: 'ok', providers: ['crossref'] }),
    'rate_limited',
  )
  assert.equal(error.retryAfterSeconds, 30)
  assert.equal(error.provider, 'crossref')

  // 冷却中的源不再出网。
  const second = await assertRejectsCode(
    client.search({ domain: 'paper', query: 'ok', providers: ['crossref'] }),
    'rate_limited',
  )
  assert.ok(second.retryAfterSeconds !== undefined && second.retryAfterSeconds <= 30)
  assert.ok(second.retryAfterSeconds > 29)
  assert.equal(calls, 1, 'transport called only once')
})

test('retry-after accepts HTTP-date and ignores malformed values', async () => {
  const future = new Date(Date.now() + 20_000).toUTCString()
  const dated: ApiTransport = async () => jsonReply({}, 429, { 'retry-after': future })
  const client = new SouWen({ apiTransport: dated })
  const error = await assertRejectsCode(
    client.search({ domain: 'paper', query: 'ok', providers: ['crossref'] }),
    'rate_limited',
  )
  assert.ok(error.retryAfterSeconds !== undefined && error.retryAfterSeconds > 0)
  assert.ok(error.retryAfterSeconds <= 21, 'HTTP-date delay stays within the requested window')

  const malformed: ApiTransport = async () => jsonReply({}, 429, { 'retry-after': 'soon' })
  const other = new SouWen({ apiTransport: malformed })
  const error2 = await assertRejectsCode(
    other.search({ domain: 'paper', query: 'ok', providers: ['crossref'] }),
    'rate_limited',
  )
  assert.equal(error2.retryAfterSeconds, undefined)
})

test('provider timeout aborts the request and reports deadline_exceeded', async () => {
  const observed: AbortSignal[] = []
  const transport: ApiTransport = async (request) =>
    new Promise<ApiReply>((_resolve, reject) => {
      observed.push(request.signal)
      request.signal.addEventListener('abort', () => {
        reject(new DOMException('The operation was aborted.', 'AbortError'))
      })
    })
  const client = new SouWen({ apiTransport: transport, providerTimeoutMs: 40, timeoutMs: 5000 })
  const startedAt = Date.now()
  const error = await assertRejectsCode(
    client.search({ domain: 'paper', query: 'ok', providers: ['crossref'] }),
    'deadline_exceeded',
  )
  assert.ok(Date.now() - startedAt < 4000, 'timeout honored promptly')
  assert.equal(observed[0]?.aborted, true, 'request signal aborted')
  void error
})

test('caller cancellation aborts the in-flight request and reports cancelled', async () => {
  const observed: AbortSignal[] = []
  const controller = new AbortController()
  const transport: ApiTransport = async (request) =>
    new Promise<ApiReply>((_resolve, reject) => {
      observed.push(request.signal)
      request.signal.addEventListener('abort', () => {
        reject(new DOMException('The operation was aborted.', 'AbortError'))
      })
    })
  const client = new SouWen({ apiTransport: transport })
  const pending = client.search({
    domain: 'paper',
    query: 'ok',
    providers: ['crossref'],
    signal: controller.signal,
  })
  setTimeout(() => controller.abort(), 20)
  const error = await assertRejectsCode(pending, 'cancelled')
  assert.ok(error instanceof SouWenError)
  assert.equal(observed[0]?.aborted, true, 'abort reached the HTTP layer')
})

test('pre-aborted signal cancels before any request', async () => {
  let calls = 0
  const transport: ApiTransport = async () => {
    calls += 1
    return jsonReply(crossrefBody([], 0))
  }
  const controller = new AbortController()
  controller.abort()
  const client = new SouWen({ apiTransport: transport })
  await assertRejectsCode(
    client.search({ domain: 'paper', query: 'ok', providers: ['crossref'], signal: controller.signal }),
    'cancelled',
  )
  assert.equal(calls, 0)
})

test('transport failures map to provider_unavailable', async () => {
  const client = new SouWen({
    apiTransport: async () => {
      throw new Error('ECONNREFUSED-like failure')
    },
  })
  const error = await assertRejectsCode(
    client.search({ domain: 'paper', query: 'ok', providers: ['crossref'] }),
    'provider_unavailable',
  )
  assert.ok(!error.message.includes('ECONNREFUSED'), 'message does not carry internals')
})

test('payload and media-type limits apply to injected transports too', async () => {
  const oversized = new Uint8Array(4 * 1024 * 1024 + 1)
  const bigClient = new SouWen({ apiTransport: async () => bodyReply(oversized) })
  await assertRejectsCode(
    bigClient.search({ domain: 'paper', query: 'ok', providers: ['crossref'] }),
    'payload_too_large',
  )

  const htmlClient = new SouWen({ apiTransport: async () => bodyReply(new Uint8Array(8), 200, 'text/html') })
  await assertRejectsCode(
    htmlClient.search({ domain: 'paper', query: 'ok', providers: ['crossref'] }),
    'unsupported_media_type',
  )

  const missingType = new SouWen({ apiTransport: async () => ({ status: 200, headers: {}, body: new Uint8Array(8) }) })
  await assertRejectsCode(
    missingType.search({ domain: 'paper', query: 'ok', providers: ['crossref'] }),
    'unsupported_media_type',
  )

  const okClient = new SouWen({
    apiTransport: async () => bodyReply(new Uint8Array(Buffer.from(JSON.stringify(crossrefBody([], 0)))), 200, 'application/json; charset=utf-8'),
  })
  const result = await okClient.search({ domain: 'paper', query: 'ok', providers: ['crossref'] })
  assert.deepEqual(result.items, [])
})

test('fetch stays closed and never touches the transport', async () => {
  let calls = 0
  const transport: ApiTransport = async () => {
    calls += 1
    return jsonReply({})
  }
  const client = new SouWen({ apiTransport: transport })
  await assertRejectsCode(client.fetch({ url: 'https://example.com/page' }), 'unsupported_capability')
  assert.equal(calls, 0, 'no request was made')
})

test('error messages stay neutral about URLs and query text', async () => {
  const client = new SouWen({ apiTransport: async () => jsonReply({}, 500) })
  const error = await assertRejectsCode(
    client.search({ domain: 'paper', query: 'secret-query-text', providers: ['crossref'] }),
    'provider_unavailable',
  )
  assert.ok(!error.message.includes('api.crossref.org'))
  assert.ok(!error.message.includes('secret-query-text'))
  assert.ok(!error.message.includes('works?'))
})

test('two-item response keeps source order and ranks after merging', async () => {
  const transport: ApiTransport = async () =>
    jsonReply(
      crossrefBody(
        [
          { ...sampleItem('10.1234/first'), title: ['First synthetic study'] },
          { ...sampleItem('10.1234/second'), title: ['Second synthetic study'] },
        ],
        2,
      ),
    )
  const client = new SouWen({ apiTransport: transport })
  const result = await client.search({ domain: 'paper', query: 'ok', providers: ['crossref'], limit: 2 })
  assert.equal(result.items.length, 2)
  assert.equal(result.items[0]?.rank, 1)
  assert.equal(result.items[0]?.id, 'doi:10.1234/first')
  assert.equal(result.items[1]?.rank, 2)
  assert.equal(result.items[1]?.id, 'doi:10.1234/second')
  assert.equal(result.counts[0]?.returned, 2, 'returned counts the page before merging')
  assert.equal(result.counts[0]?.matched, 2)
  assert.deepEqual(result.meta.succeeded, ['crossref'])
})

test('constructor validates its options', () => {
  assert.throws(() => new SouWen({ timeoutMs: 0 }), /positive integer/)
  assert.throws(() => new SouWen({ timeoutMs: 1.5 }), /positive integer/)
  assert.throws(() => new SouWen({ providerTimeoutMs: -1 }), /positive integer/)
  assert.throws(() => new SouWen({ allowPublicFetch: 'yes' as never }), /boolean/)
  assert.throws(() => new SouWen({ apiTransport: null as never }), /function/)
  assert.throws(() => new SouWen({ htmlExtractor: 'defuddle' as never }), /htmlExtractor/)
  // 合法配置不抛错。
  new SouWen({ timeoutMs: 8000, providerTimeoutMs: 4000 })
})
