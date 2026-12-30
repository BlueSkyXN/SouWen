import assert from 'node:assert/strict'
import { test } from 'node:test'
import { createFetchTransport, SouWen, SouWenError } from 'souwen'
import type { ApiFetch, ApiReply, ApiRequest } from 'souwen'
import { assertDeepEqual, assertRejectsCode, assertRequestMatches, jsonReply, loadParityCase, loadSearchCases } from './helpers.js'

// 内部模块不经公共 API 暴露：测试在运行时从构建产物直接加载。
const { createNodeApiTransport, TransportLimitError } = require('../dist/transport/nodeFetch.js') as {
  createNodeApiTransport: () => (request: ApiRequest) => Promise<{
    status: number
    headers: Record<string, string>
    body: Uint8Array
  }>
  TransportLimitError: new () => Error
}
const { crossrefProvider } = require('../dist/providers/crossref/source.js') as {
  crossrefProvider: { parseReply(reply: ApiReply, limit: number): { items: { url: string | null }[] } }
}

/**
 * 默认传输的受控响应测试：URL、禁止自动跳转、实际取消与响应字节上限。
 * 通过临时替换 globalThis.fetch 注入受控响应，全部离线执行。
 */

type FetchLike = (url: string | URL, init?: RequestInit) => Promise<Response>

async function withMockedFetch(impl: FetchLike, run: () => Promise<void>): Promise<void> {
  const original = globalThis.fetch
  globalThis.fetch = impl as typeof fetch
  try {
    await run()
  } finally {
    globalThis.fetch = original
  }
}

function baseRequest(overrides: Partial<ApiRequest> = {}): ApiRequest {
  return {
    provider: 'crossref',
    url: 'https://api.crossref.org/works?query=x&rows=2&offset=0',
    method: 'GET',
    headers: { 'user-agent': 'SouWen/1.0' },
    signal: new AbortController().signal,
    maxBytes: 4 * 1024 * 1024,
    ...overrides,
  }
}

const MIB = 1024 * 1024
const input = { domain: 'paper', providers: ['crossref'], query: 'controlled' } as const

test('the public fetch adapter accepts native fetch and a minimal streaming implementation', async () => {
  const native: ApiFetch = globalThis.fetch
  assert.equal(typeof createFetchTransport(native), 'function')
  const calls: Parameters<ApiFetch>[] = []
  const apiTransport = createFetchTransport(async (url, init) => {
    calls.push([url, init])
    return {
      status: 200,
      headers: new Map([['Content-Type', 'application/json']]),
      body: new ReadableStream<Uint8Array>({
        start(controller) {
          controller.enqueue(Buffer.from('{"message":'))
          controller.enqueue(Buffer.from('{"items":[]}}'))
          controller.close()
        },
      }),
    }
  })
  const client = new SouWen({ apiTransport })
  assert.deepEqual((await client.search(input)).items, [])
  await assertRejectsCode(client.fetch({ url: 'https://example.org/' }), 'unsupported_capability')
  assert.equal(calls.length, 1)
  const [url, init] = calls[0]!
  assert.equal(url, 'https://api.crossref.org/works?query=controlled&rows=8&offset=0')
  assert.equal(init.method, 'GET')
  assert.equal(init.redirect, 'manual')
  assert.deepEqual(init.headers, { 'user-agent': 'SouWen/1.0' })
  assert.ok(init.signal instanceof AbortSignal)
})

test('the fetch adapter rejects invalid and pre-aborted requests before calling the host', async () => {
  let calls = 0
  const transport = createFetchTransport(async () => { calls++; return new Response() })
  assert.throws(() => createFetchTransport(null as never), TypeError)
  for (const overrides of [
    { provider: 'github' as const },
    { url: 'https://example.org/works' },
    { url: 'https://api.crossref.org/other' },
    { headers: { host: 'example.org' } },
    { method: 'POST' as never },
  ]) {
    await assertRejectsCode(transport(baseRequest(overrides)), 'policy_blocked')
  }
  await assertRejectsCode(transport(baseRequest({ maxBytes: NaN })), 'invalid_request')
  await assertRejectsCode(transport(baseRequest({ signal: AbortSignal.abort() })), 'cancelled')
  assert.equal(calls, 0)
})

test('the fetch adapter accepts only provider-built DOI detail paths', async () => {
  const calls: string[] = []
  const transport = createFetchTransport(async url => {
    calls.push(url)
    return new Response(null, { status: 404 })
  })
  const client = new SouWen({ apiTransport: transport })
  const query = 'https://doi.org/10.1234/Optics/part%3Fitem%252Fv2?ref=test#section'
  assert.deepEqual((await client.search({ query, match: 'doi' })).items, [])
  assert.deepEqual(calls.sort(), [
    'https://api.crossref.org/works/10.1234/Optics/part%3Fitem%252Fv2',
    'https://api.openalex.org/works/https://doi.org/10.1234/Optics/part%3Fitem%252Fv2',
  ])
  for (const url of [
    'https://api.crossref.org/other/10.1234/example',
    'https://api.openalex.org/works/https://doi.org/10.1234/example',
    'https://api.crossref.org/works/10.1234/../example',
    'https://api.crossref.org/works/10.1234/example?extra=1',
    'https://api.crossref.org/works/10.1234/%2e%2e/example',
    'https://api.crossref.org/works/10.1234/%FF',
  ]) await assertRejectsCode(transport(baseRequest({ url })), 'policy_blocked')
  assert.equal(calls.length, 2)
})

test('the fetch adapter accepts each declared endpoint and GitHub follow-up', async () => {
  const checked = new Set<string>()
  for (const fixture of loadSearchCases()) {
    if (!fixture.expected || fixture.input.providers.length !== 1) continue
    const pending = [...fixture.exchanges]
    const apiTransport = createFetchTransport(async (url, init) => {
      const exchange = pending.shift()!
      const { request, response } = exchange
      const actual = new URL(url)
      assert.equal(actual.origin + actual.pathname, request.origin + request.path)
      assert.deepEqual(Object.fromEntries(actual.searchParams), request.query)
      if (request.headers) assert.deepEqual(init.headers, request.headers)
      checked.add(exchange.provider)
      return new Response(JSON.stringify(response.body), response)
    })
    assert.deepEqual(await new SouWen({ apiTransport }).search(fixture.input), fixture.expected)
    assert.equal(pending.length, 0)
  }
  assert.deepEqual(checked, new Set(['crossref', 'openalex', 'ietf', 'github']))
})

test('the fetch adapter discards already-followed redirects before reading the body', async () => {
  for (const change of [{ redirected: true }, { url: 'https://example.org/redirected' }]) {
    let cancelled = false
    const body = new ReadableStream<Uint8Array>({
      pull() { throw new Error('unexpected body read') },
      cancel() { cancelled = true },
    }, { highWaterMark: 0 })
    const apiTransport = createFetchTransport(async () => ({
      status: 200, headers: new Headers({ 'content-type': 'application/json' }), body, ...change,
    }))
    await assertRejectsCode(new SouWen({ apiTransport }).search(input), 'invalid_upstream_response')
    assert.ok(cancelled)
  }
})

test('the fetch adapter bounds streaming reads and discards late responses after abort', async () => {
  for (const abort of [false, true]) {
    const controller = new AbortController()
    let cancelled = false
    const body = new ReadableStream<Uint8Array>({
      start(stream) { stream.enqueue(Buffer.from('😀')) },
      cancel() { cancelled = true },
    })
    const transport = createFetchTransport(async (_url, init) => {
      assert.equal(init.signal, controller.signal)
      if (abort) controller.abort(new Error('private reason'))
      return new Response(body)
    })
    await assert.rejects(transport(baseRequest({ signal: controller.signal, maxBytes: 3 })), (error) => {
      assert.ok(error instanceof SouWenError)
      assert.equal(error.code, abort ? 'cancelled' : 'payload_too_large')
      assert.doesNotMatch(error.message, /private reason/)
      return true
    })
    assert.equal(body.locked, false)
    assert.equal(cancelled, true)
  }
})

test('the public fetch adapter strips host error details, including stream failures', async () => {
  for (const fetcher of [
    async () => { throw new Error('private fetch detail') },
    async () => new Response(new ReadableStream({
      start(stream) { stream.error(new Error('private stream detail')) },
    })),
  ]) {
    const error = await assertRejectsCode(createFetchTransport(fetcher)(baseRequest()), 'provider_unavailable')
    assert.doesNotMatch(error.message, /private/)
    assert.equal(error.cause, undefined)
  }
})

test('an adapter without a readable byte stream cannot force an unbounded buffered read', async () => {
  let buffered = false
  const fetcher = async () => ({
    status: 200,
    headers: new Headers(),
    async arrayBuffer() { buffered = true; return new ArrayBuffer(0) },
  })
  await assertRejectsCode(createFetchTransport(fetcher as never)(baseRequest()), 'invalid_upstream_response')
  assert.equal(buffered, false)
})

test('default transport sends the validated request without following redirects', async () => {
  const transport = createNodeApiTransport()
  const calls: { url: string | URL, init: RequestInit | undefined }[] = []
  await withMockedFetch(
    async (url, init) => {
      calls.push({ url, init })
      return new Response(JSON.stringify({ ok: true }), {
        status: 200,
        headers: { 'content-type': 'application/json' },
      })
    },
    async () => {
      const reply = await transport(baseRequest())
      assert.equal(reply.status, 200)
      assert.equal(new TextDecoder().decode(reply.body), '{"ok":true}')
      assert.equal(calls.length, 1, 'exactly one fetch call')
      const { url, init } = calls[0]!
      assert.equal(String(url), 'https://api.crossref.org/works?query=x&rows=2&offset=0')
      assert.equal(init?.method, 'GET')
      assert.equal(init?.redirect, 'manual', 'auto redirect disabled')
      assert.ok(init?.signal instanceof AbortSignal, 'cancellation signal passed through')
      const headers = new Headers(init?.headers)
      assert.equal(headers.get('user-agent'), 'SouWen/1.0')
    },
  )
})

test('a redirect status is preserved without following the target', async () => {
  const transport = createNodeApiTransport()
  let calls = 0
  await withMockedFetch(
    async () => {
      calls += 1
      return new Response(null, {
        status: 301,
        headers: { location: 'https://elsewhere.example.org/works' },
      })
    },
    async () => {
      const reply = await transport(baseRequest())
      assert.equal(reply.status, 301, 'redirect not followed')
      assert.equal(calls, 1, 'no second request to the redirect target')
    },
  )
})

test('search rejects 3xx even with a valid JSON page and releases the redirect body', async () => {
  const page = { message: { items: [] } }
  let calls = 0
  let cancelled = false
  await withMockedFetch(
    async (_url, init) => {
      calls++
      assert.equal(init?.redirect, 'manual')
      return new Response(new ReadableStream({
        start(controller) { controller.enqueue(jsonReply(page).body) },
        cancel() { cancelled = true },
      }), {
        status: 302,
        headers: { 'Content-Type': 'application/json', Location: 'https://example.org/redirect' },
      })
    },
    async () => {
      await assertRejectsCode(new SouWen().search(input), 'invalid_upstream_response')
    },
  )
  assert.equal(calls, 1)
  assert.equal(cancelled, true)
  for (const status of [300, 302, 307, 399]) {
    const client = new SouWen({ apiTransport: async () => jsonReply(page, status) })
    await assertRejectsCode(client.search(input), 'invalid_upstream_response')
  }
  const missing = new SouWen({ apiTransport: async () => jsonReply(page, 404) })
  assert.deepEqual((await missing.search(input)).meta.succeeded, ['crossref'])
})

test('fixed-api targets must use HTTPS without credentials', async () => {
  const transport = createNodeApiTransport()
  let calls = 0
  await withMockedFetch(
    async () => {
      calls++
      return new Response()
    },
    async () => {
      for (const url of [
        'http://api.crossref.org/works',
        'https://user@api.crossref.org/works',
        'https://:test@api.crossref.org/works',
        'not a url',
      ]) {
        await assert.rejects(transport(baseRequest({ url })))
      }
    },
  )
  assert.equal(calls, 0)
})

test('bodies above the byte cap are rejected and the stream is released', async () => {
  const transport = createNodeApiTransport()
  let cancelled = false
  const chunk = new Uint8Array(MIB)
  const stream = new ReadableStream<Uint8Array>({
    start(controller) {
      for (let index = 0; index < 5; index += 1) {
        controller.enqueue(chunk)
      }
    },
    cancel() {
      cancelled = true
    },
  })
  await withMockedFetch(
    async () =>
      new Response(stream, { status: 200, headers: { 'content-type': 'application/json' } }),
    async () => {
      await assert.rejects(transport(baseRequest()), (error: unknown) => {
        assert.ok(error instanceof TransportLimitError, `expected TransportLimitError, got ${String(error)}`)
        return true
      })
    },
  )
  assert.equal(cancelled, true, 'underlying stream cancelled after the cap')
})

test('search enforces the 4 MiB limit on actual streamed bytes', async () => {
  const page = JSON.stringify({ message: { items: [] } }).padEnd(4 * MIB)
  let cancelled = false
  let calls = 0
  await withMockedFetch(
    async () => {
      const oversized = ++calls === 2
      return new Response(new ReadableStream({
        start(controller) {
          controller.enqueue(Buffer.from(page))
          if (oversized) controller.enqueue(Buffer.from(' '))
          else controller.close()
        },
        cancel() { cancelled = true },
      }), { headers: { 'Content-Type': 'application/json', 'Content-Length': '1' } })
    },
    async () => {
      const client = new SouWen()
      assert.deepEqual((await client.search(input)).items, [])
      await assertRejectsCode(client.search(input), 'payload_too_large')
    },
  )
  assert.equal(calls, 2)
  assert.equal(cancelled, true)
})

test('caller cancellation reaches fetch and cancels a pending body read', async () => {
  const controller = new AbortController()
  let cancelled = false
  let reading!: () => void
  const started = new Promise<void>((resolve) => { reading = resolve })
  const stream = new ReadableStream<Uint8Array>({
    pull() { reading() },
    cancel() { cancelled = true },
  }, { highWaterMark: 0 })
  let observed: AbortSignal | null | undefined
  await withMockedFetch(
    async (_url, init) => {
      observed = init?.signal
      return new Response(stream, { status: 200, headers: { 'content-type': 'application/json' } })
    },
    async () => {
      const pending = new SouWen().search({ ...input, signal: controller.signal })
      await started
      controller.abort()
      await assertRejectsCode(pending, 'cancelled')
    },
  )
  assert.equal(observed?.aborted, true)
  assert.equal(cancelled, true)
  assert.equal(stream.locked, false)
})

test('only lowercase media and rate-limit headers cross the transport boundary', async () => {
  const transport = createNodeApiTransport()
  await withMockedFetch(
    async () =>
      new Response('{}', {
        status: 200,
        headers: {
          'Content-Type': 'application/json', 'X-RateLimit-Remaining': '9', 'Retry-After': '5',
          'Set-Cookie': 'discard', Location: 'https://example.org', 'X-Internal': 'discard',
        },
      }),
    async () => {
      const reply = await transport(baseRequest())
      assert.deepEqual(reply.headers, {
        'content-type': 'application/json', 'x-ratelimit-remaining': '9', 'retry-after': '5',
      })
    },
  )
})

test('search filters injected headers and user information in result links', async (t) => {
  // Crossref 固定生成 doi.org 链接，在真实解析后替换 URL 以覆盖公共投影的凭据检查。
  const parse = crossrefProvider.parseReply
  let observed: ApiReply['headers'] | undefined
  t.mock.method(crossrefProvider, 'parseReply', (reply: ApiReply, limit: number) => {
    observed = reply.headers
    const page = parse(reply, limit)
    page.items[0]!.url = 'https://user@example.org/paper'
    page.items[1]!.url = 'https://:test@example.org/paper'
    return page
  })
  const client = new SouWen({
    apiTransport: async () => ({
      ...jsonReply({ message: { items: [
        { DOI: '10.1234/one', title: ['One'] },
        { DOI: '10.1234/two', title: ['Two'] },
      ] } }),
      headers: { 'Content-Type': 'application/json', 'Set-Cookie': 'discard' },
    }),
  })
  const result = await client.search(input)
  assert.deepEqual(observed, { 'content-type': 'application/json' })
  assert.deepEqual(result.items.map((item) => item.url), [null, null])
})

test('elapsed parsing time counts towards both deadlines on success and error', async (t) => {
  let now = 0
  t.mock.method(performance, 'now', () => now)
  const parse = crossrefProvider.parseReply
  t.mock.method(crossrefProvider, 'parseReply', (reply: ApiReply, limit: number) => {
    now += 41
    return parse(reply, limit)
  })
  for (const options of [{ timeoutMs: 40 }, { providerTimeoutMs: 40 }]) {
    for (const body of [{ message: { items: [] } }, { message: 7 }]) {
      const client = new SouWen({ ...options, apiTransport: async () => jsonReply(body) })
      await assertRejectsCode(client.search(input), 'deadline_exceeded')
    }
  }
})

test('search rebuilds transport errors from recognized codes without host details', async () => {
  for (const code of [
    'policy_blocked', 'payload_too_large', 'unsupported_media_type', 'invalid_upstream_response',
    'provider_timeout', 'deadline_exceeded', 'rate_limited', 'cancelled',
  ] as const) {
    const hostError = new SouWenError(code, 'host detail', {
      cause: new Error('host detail'), provider: 'github', retryAfterSeconds: 7,
      failures: [{ provider: 'github', code: 'policy_blocked' }],
    })
    const client = new SouWen({ apiTransport: async () => { throw hostError } })
    const error = await assertRejectsCode(client.search(input), code)
    assert.ok(error instanceof SouWenError)
    assert.notEqual(error, hostError)
    assert.equal(error.provider, 'crossref')
    assert.equal(error.cause, undefined)
    assert.deepEqual(error.failures, [])
    assert.doesNotMatch(error.message, /host detail/)
    assert.equal(error.retryAfterSeconds, code === 'rate_limited' ? 7 : undefined)
  }
  const client = new SouWen({
    apiTransport: () => { throw new SouWenError('private-code' as never, 'host detail') },
  })
  const error = await assertRejectsCode(client.search(input), 'provider_unavailable')
  assert.doesNotMatch(error.message, /private-code|host detail/)
})

test('the full client works over the default transport with controlled responses', async () => {
  // 默认直连传输 + 受控响应：从 URL 构造到解析投影的完整 P01 路径。
  const fixtureCase = loadParityCase()
  const exchange = fixtureCase.exchanges[0]!
  let requestUrl: string | undefined
  await withMockedFetch(
    async (url) => {
      requestUrl = String(url)
      return new Response(JSON.stringify(exchange.response.body), {
        status: 200,
        headers: { 'content-type': 'application/json' },
      })
    },
    async () => {
      const client = new SouWen()
      const result = await client.search({
        domain: fixtureCase.input.domain,
        query: fixtureCase.input.query,
        providers: fixtureCase.input.providers as never,
        limit: fixtureCase.input.limit,
      })
      assertDeepEqual(result, fixtureCase.expected, 'default transport path reproduces the sample')
      assertRequestMatches(
        {
          provider: 'crossref',
          url: requestUrl!,
          method: 'GET',
          headers: {},
          signal: new AbortController().signal,
          maxBytes: 0,
        },
        exchange.request,
      )
    },
  )
})
