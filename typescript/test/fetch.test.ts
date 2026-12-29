import assert from 'node:assert/strict'
import dns from 'node:dns/promises'
import { cpSync, mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import net from 'node:net'
import { tmpdir } from 'node:os'
import { dirname, join } from 'node:path'
import tls from 'node:tls'
import { Duplex } from 'node:stream'
import { setImmediate } from 'node:timers/promises'
import { test, type TestContext } from 'node:test'
import { pathToFileURL } from 'node:url'
import { brotliCompressSync, deflateSync, gzipSync } from 'node:zlib'
import { SouWen, SouWenError, type FetchInput, type HtmlExtractor, type SouWenOptions } from 'souwen'
import { assertRejectsCode, jsonReply, wireKeys } from './helpers.js'

const url = 'https://example.org/article'
const address = '1.1.1.1'
const ipv6 = '2606:4700:4700::1111'
const answers = (...addresses: string[]) => addresses.map((address) => ({ address, family: net.isIP(address) }))

function reply(body: string | Buffer, type = 'text/plain', headers: string[] = [], status = 200): Buffer {
  const bytes = Buffer.from(body)
  const head = [
    'HTTP/1.1 ' + status + ' Response', 'Connection: close', 'Content-Length: ' + bytes.length,
    'Content-Type: ' + type, ...headers, '', '',
  ]
  return Buffer.concat([Buffer.from(head.join('\r\n')), bytes])
}

const redirect = (target: string) => reply('', 'text/plain', ['Location: ' + target, 'Set-Cookie: sample=discard'], 302)

// 使用 Node 真实 HTTP 请求与响应解析器，在底层连接处替换网络。任何非预期的套接字连接都拒绝。
function offline(
  t: TestContext,
  replies: (Buffer | null)[] = [],
  options: Pick<SouWenOptions, 'htmlExtractor' | 'timeoutMs' | 'fetchDnsServers' | 'additionalReaders'> = {},
) {
  const fallback = t.mock.method(net.Socket.prototype, 'connect', () => {
    throw new Error('unexpected socket attempt')
  })
  t.after(() => { assert.equal(fallback.mock.callCount(), 0) })
  const lookup = t.mock.method(dns, 'lookup', async () => answers(address))
  const calls: { tls: boolean, options: tls.ConnectionOptions, request: string, socket: Duplex }[] = []
  function open(secure: boolean, options: tls.ConnectionOptions) {
    const data = replies.shift()
    const socket = new Duplex({
      read() {},
      write(chunk: Buffer, _encoding, next) {
        call.request += chunk.toString('latin1')
        next()
        if (data) queueMicrotask(() => socket.push(data))
      },
    })
    const call = { tls: secure, options, request: '', socket }
    calls.push(call)
    if (data === undefined) throw new Error('unexpected request')
    return socket
  }
  t.mock.method(net, 'connect', (options: tls.ConnectionOptions) => open(false, options))
  t.mock.method(tls, 'connect', (options: tls.ConnectionOptions) => open(true, options))
  const api = t.mock.fn(async () => { throw new Error('unexpected search API request') })
  const client = new SouWen({ allowPublicFetch: true, apiTransport: api, ...options })
  t.after(() => { assert.equal(api.mock.callCount(), 0) })
  return { client, calls, lookup }
}

test('special readers need separate authorization', async t => {
  const { client, calls, lookup } = offline(t)
  for (const provider of ['arxiv_fulltext', 'jina_reader', 'wayback'] as const) {
    await assertRejectsCode(client.fetch({ provider, url }), 'unsupported_capability')
  }
  assert.throws(() => new SouWen({ additionalReaders: ['wayback'] }), { code: 'invalid_request' })
  assert.throws(() => new SouWen({ allowPublicFetch: true, additionalReaders: ['unknown'] as never }), { code: 'invalid_request' })
  assert.equal(lookup.mock.callCount(), 0)
  assert.equal(calls.length, 0)
})

test('special readers are never an automatic fallback and honour cancellation before dispatch', async t => {
  const { client, calls, lookup } = offline(t, [reply('', 'text/plain', [], 503)], {
    additionalReaders: ['arxiv_fulltext', 'jina_reader', 'wayback'],
  })
  const cancelled = await assertRejectsCode(client.fetch({ url, provider: 'wayback', signal: AbortSignal.abort() }), 'cancelled')
  assert.equal(cancelled.fetchProvider, undefined)
  const error = await assertRejectsCode(client.fetch({ url }), 'provider_unavailable')
  assert.equal(error.fetchProvider, 'builtin-fetch')
  assert.deepEqual(lookup.mock.calls.map(c => c.arguments[0]), ['example.org'])
  assert.equal(calls.length, 1)
})

test('special readers accept only canonical arXiv paths and keep their version', async t => {
  const html = '<title>Optics</title><article><p>Example article body with several complete sentences. '
    + 'Optical data. '.repeat(40) + '</p></article>'
  const { client, calls } = offline(t, [reply(html, 'text/html')], { additionalReaders: ['arxiv_fulltext'] })
  const provider = 'arxiv_fulltext'
  for (const target of [url, 'http://arxiv.org/abs/2101.01234', 'https://arxiv.org/abs/2101.01234?x=1',
    'https://arxiv.org/abs/2101.01234#section', 'https://arxiv.org:443/abs/2101.01234',
    'https://arxiv.org/other/../abs/2101.01234',
    'https://arxiv.org/pdf/2101.01234', 'https://arxiv.org/abs/not-a-paper']) {
    await assertRejectsCode(client.fetch({ provider, url: target }), 'policy_blocked')
  }
  const result = await client.fetch({ provider, url: 'https://arxiv.org/abs/2101.01234v2', detailed: true })
  assert.deepEqual(result.sources, [provider])
  assert.equal(result.url, 'https://arxiv.org/html/2101.01234v2')
  assert.equal(result.title, 'Optics')
  assert.equal(calls.length, 1)
  assert.match(calls[0]!.request, /^GET \/html\/2101\.01234v2 HTTP/)
})

test('special readers check every original DNS answer before contacting third parties', async t => {
  const { client, calls, lookup } = offline(t, [], { additionalReaders: ['jina_reader', 'wayback'] })
  lookup.mock.mockImplementation(async () => answers(address, '127.0.0.1'))
  for (const provider of ['jina_reader', 'wayback'] as const) {
    await assertRejectsCode(client.fetch({ url, provider }), 'policy_blocked')
    await assertRejectsCode(client.fetch({ url: 'https://127.0.0.1/', provider }), 'policy_blocked')
  }
  assert.equal(calls.length, 0)
})

test('special readers retain Jina Markdown, use the selected provider on failure and paginate by code point', async t => {
  const response = JSON.stringify({ code: 200, data: { title: 'Example', content: '甲😀乙', url } })
  const { client, calls, lookup } = offline(t, [
    reply(response, 'application/json'), redirect('https://example.org/other'),
    reply('{"data":{"url":"https://localhost/","content":"Example"}}', 'application/json'),
    reply('{"data":{"title":"Verify you are human","content":"Please wait"}}', 'application/json'),
  ], { additionalReaders: ['jina_reader'] })
  const provider = 'jina_reader'
  const result = await client.fetch({ url, provider, detailed: true, maxChars: 2 })
  assert.equal(result.content, '甲😀')
  assert.equal(result.nextStart, 2)
  assert.equal(result.meta.format, 'markdown')
  assert.equal(result.title, 'Example')
  assert.deepEqual(lookup.mock.calls.map(c => c.arguments[0]), ['example.org', 'r.jina.ai'])
  assert.match(calls[0]!.request, /^GET \/https:\/\/example\.org\/article HTTP/)
  const err = await assertRejectsCode(client.fetch({ url, provider }), 'invalid_upstream_response')
  assert.equal(err.fetchProvider, provider)
  await assertRejectsCode(client.fetch({ url, provider }), 'policy_blocked')
  await assertRejectsCode(client.fetch({ url, provider }), 'invalid_upstream_response')
  assert.equal(calls.length, 4)
})

test('special readers use only an existing Wayback snapshot and retain its time and original URL', async t => {
  const snapshot = (timestamp: string) => reply(JSON.stringify({
    archived_snapshots: { closest: { timestamp, available: true, status: '200', url: 'https://other.example/' } },
  }), 'application/json')
  const { client, calls } = offline(t, [
    snapshot('20240229123456'), reply('archived content'), snapshot('20230229123456'),
    reply('{"archived_snapshots":{}}', 'application/json'),
  ], { additionalReaders: ['wayback'] })
  const provider = 'wayback'
  const result = await client.fetch({ url, provider, detailed: true })
  assert.equal(result.url, url)
  assert.equal(result.meta.archived, true)
  assert.equal(result.meta.archivedAt, '2024-02-29T12:34:56.000Z')
  assert.equal(result.meta.archiveUrl, 'https://web.archive.org/web/20240229123456/' + url)
  assert.ok(result.messages.some(m => m.code === 'archive_snapshot'))
  assert.match(calls[0]!.request, /^GET \/wayback\/available\?url=https%3A%2F%2Fexample.org%2Farticle HTTP/)
  assert.match(calls[1]!.request, /^GET \/web\/20240229123456id_\/https:\/\/example.org\/article HTTP/)
  assert.equal(calls[1]!.options.servername, 'web.archive.org')
  await assertRejectsCode(client.fetch({ url, provider }), 'invalid_upstream_response')
  await assertRejectsCode(client.fetch({ url, provider }), 'provider_unavailable')
  assert.equal(calls.length, 4)
})

test('P13 pins the real socket to a checked IP and preserves Host, TLS and redirect isolation', async (t) => {
  const { client, calls, lookup } = offline(t, [
    redirect('https://b.example/path?q=2#fragment'), redirect('/relative'), reply('ok'),
  ])
  lookup.mock.mockImplementationOnce(async () => answers(ipv6, address))
  lookup.mock.mockImplementationOnce(async () => answers(ipv6), 1)
  lookup.mock.mockImplementationOnce(async () => answers('8.8.8.8'), 2)
  const page = await client.fetch({ url: 'http://bücher.example:80/start?q=1#part' })
  assert.equal(page.url, 'https://b.example/relative')
  assert.deepEqual(lookup.mock.calls.map((call) => call.arguments[0]), ['xn--bcher-kva.example', 'b.example', 'b.example'])
  assert.deepEqual(calls.map(({ tls, options }) => [tls, options.host, options.port, options.servername]), [
    [false, address, 80, undefined],
    [true, ipv6, 443, 'b.example'],
    [true, '8.8.8.8', 443, 'b.example'],
  ])
  assert.match(calls[0]!.request, /^GET \/start\?q=1 HTTP\/1.1\r\nHost: xn--bcher-kva\.example\r\n/)
  assert.match(calls[1]!.request, /^GET \/path\?q=2 HTTP\/1.1\r\nHost: b\.example\r\n/)
  for (const call of calls) {
    assert.doesNotMatch(call.request, /cookie|authorization|referer|#fragment|#part/i)
    assert.match(call.request, /connection: close/i)
    if (call.tls) {
      assert.equal(call.options.rejectUnauthorized, true)
      const cert = { subjectaltname: 'DNS:b.example' } as tls.DetailedPeerCertificate
      assert.equal(call.options.checkServerIdentity?.('other.example', cert), undefined)
      assert.ok(call.options.checkServerIdentity?.('other.example', { subjectaltname: 'DNS:other.example' } as tls.DetailedPeerCertificate))
    }
  }
})

test('P13 rejects ambiguous URLs, user information, non-default ports and special addresses before DNS', async (t) => {
  const { client, calls, lookup } = offline(t)
  const blocked = [
    'file:///etc/passwd', 'http:///example.org/path', 'https:example.org', 'http://a\\@example.org/',
    'https://user@example.org/', 'https://:sample@example.org/', 'http://@example.org/',
    'https://example.org:80/', 'http://example.org:443/', 'https://example.org:8080/', 'https://example.org:0443/',
    'http://%31.1.1.1/', 'http://2130706433/', 'http://0177.0.0.1/', 'http://0x01010101/',
    'http://1.1/', 'http://1.1.1.1./', 'http://localhost./', 'http://localhost6/', 'http://x.localhost/',
    'http://[fe80::1%25lo0]/', 'http://example.org/\nother', 'http://example.org:invalid/',
    ...['0.0.0.0', '10.0.0.1', '100.64.0.1', '127.0.0.1', '169.254.169.254',
      '172.31.255.255', '192.0.0.1', '192.0.2.1', '192.168.1.1', '198.18.1.1', '198.51.100.1',
      '203.0.113.1', '224.1.1.1', '255.255.255.255', '[::]', '[::1]', '[fd00::1]', '[fe80::1]',
      '[ff02::1]', '[2001:db8::1]', '[::ffff:127.0.0.1]', '[::a00:1]', '[64:ff9b::a00:1]',
      '[2001:0::1]', '[2002:7f00:1::]'].map((host) => 'http://' + host + '/'),
  ]
  for (const target of blocked) {
    await assertRejectsCode(client.fetch({ url: target }), 'policy_blocked', target)
  }
  assert.equal(lookup.mock.callCount(), 0)
  assert.equal(calls.length, 0)
})

test('P13 validates every DNS answer and suppresses resolver internals', async (t) => {
  const { client, calls, lookup } = offline(t)
  for (const values of [
    answers(address, '169.254.169.254'), answers('198.18.1.47'), answers(address, '::ffff:10.0.0.1'),
    answers(ipv6, '2001:db8::1'), answers('invalid'), [{ address, family: 6 }],
  ]) {
    lookup.mock.mockImplementationOnce(async () => values)
    await assertRejectsCode(client.fetch({ url }), 'policy_blocked')
  }
  lookup.mock.mockImplementationOnce(async () => [])
  await assertRejectsCode(client.fetch({ url }), 'provider_unavailable')
  lookup.mock.mockImplementationOnce(async () => { throw new Error('private resolver detail') })
  const error = await assertRejectsCode(client.fetch({ url }), 'provider_unavailable')
  assert.doesNotMatch(error.message, /private resolver|example\.org/)
  assert.equal(calls.length, 0)
})

test('P13 validates public IP literals directly and omits IP-based SNI', async (t) => {
  const { client, calls, lookup } = offline(t, [reply('v4'), reply('v6')])
  await client.fetch({ url: 'https://1.1.1.1' })
  await client.fetch({ url: 'https://[' + ipv6 + ']' })
  assert.equal(lookup.mock.callCount(), 0)
  assert.deepEqual(calls.map(({ options }) => [options.host, options.servername]), [[address, undefined], [ipv6, undefined]])
  assert.match(calls[1]!.request, /Host: \[2606:4700:4700::1111\]/)
})

test('fetchDnsServers accepts only a trusted list of IPs and never enables fetch', async () => {
  for (const servers of [null, '1.1.1.1', [], Array(1), [''], [1], ['a.example'], ['1.1.1.1:53'], ['fe80::1%en0']]) {
    assert.throws(() => new SouWen({ fetchDnsServers: servers as string[] }), { code: 'invalid_request' })
  }
  const client = new SouWen({ fetchDnsServers: [address, ipv6] })
  await assertRejectsCode(client.fetch({ url }), 'unsupported_capability')
})

test('P13 resolves both families per redirect with an isolated resolver and pins the actual socket', async (t) => {
  const servers = [address, ipv6]
  const { client, calls, lookup } = offline(t, [redirect('https://b.example/next'), reply('ok')], { fetchDnsServers: servers })
  servers[0] = '8.8.8.8'
  const set = t.mock.method(dns.Resolver.prototype, 'setServers', () => {})
  const v4 = t.mock.method(dns.Resolver.prototype, 'resolve4', async (host: string) => {
    if (host === 'b.example') throw Object.assign(new Error(), { code: 'ENODATA' })
    return [address]
  })
  const v6 = t.mock.method(dns.Resolver.prototype, 'resolve6', async () => [ipv6])
  assert.equal((await client.fetch({ url })).content, 'ok')
  assert.equal(lookup.mock.callCount(), 0)
  assert.equal(set.mock.callCount(), 2)
  assert.notEqual(set.mock.calls[0]!.this, set.mock.calls[1]!.this)
  for (const call of set.mock.calls) assert.deepEqual(call.arguments[0], [address, ipv6])
  for (const mock of [v4, v6]) {
    assert.deepEqual(mock.mock.calls.map(c => c.arguments[0]), ['example.org', 'b.example'])
  }
  assert.deepEqual(calls.map(c => [c.options.host, c.options.servername]), [[address, 'example.org'], [ipv6, 'b.example']])
  assert.match(calls[1]!.request, /Host: b\.example/)
})

test('P13 fake, private, mixed or incomplete DNS results never trigger a connection or fallback', async (t) => {
  const { client, calls, lookup } = offline(t, [redirect('/next')], { fetchDnsServers: [address] })
  const v4 = t.mock.method(dns.Resolver.prototype, 'resolve4', async () => [address])
  const v6 = t.mock.method(dns.Resolver.prototype, 'resolve6', async () => [ipv6])
  v4.mock.mockImplementationOnce(async () => ['198.18.0.7'])
  await assertRejectsCode(client.fetch({ url }), 'policy_blocked')
  v6.mock.mockImplementationOnce(async () => [ipv6, 'fd00::1'])
  const mixed = await assertRejectsCode(client.fetch({ url }), 'policy_blocked')
  assert.match(mixed.message, /A and AAAA/)
  assert.doesNotMatch(mixed.message, /fd00|example\.org/)
  v6.mock.mockImplementationOnce(async () => { throw Object.assign(new Error('private detail'), { code: 'ETIMEOUT' }) })
  const error = await assertRejectsCode(client.fetch({ url }), 'provider_unavailable')
  assert.doesNotMatch(error.message, /private detail/)
  v4.mock.mockImplementationOnce(async () => [address, '127.0.0.1'], 4)
  await assertRejectsCode(client.fetch({ url }), 'policy_blocked')
  assert.equal(calls.length, 1)
  assert.equal(lookup.mock.callCount(), 0)
  lookup.mock.mockImplementationOnce(async () => answers('198.19.3.4'))
  const blocked = await assertRejectsCode(new SouWen({ allowPublicFetch: true }).fetch({ url }), 'policy_blocked')
  assert.match(blocked.message, /fetchDnsServers/)
  assert.equal(v4.mock.callCount(), 5)
})

test('cancellation and deadline stop private resolver queries before late answers can connect', async (t) => {
  const { client, calls } = offline(t, [], { fetchDnsServers: [address], timeoutMs: 400 })
  t.mock.timers.enable({ apis: ['setTimeout'] })
  let release!: (addresses: string[]) => void
  t.mock.method(dns.Resolver.prototype, 'resolve4', () => new Promise<string[]>(resolve => { release = resolve }))
  t.mock.method(dns.Resolver.prototype, 'resolve6', async () => [ipv6])
  const cancel = t.mock.method(dns.Resolver.prototype, 'cancel', () => {})
  for (const code of ['cancelled', 'deadline_exceeded']) {
    const caller = new AbortController()
    const pending = client.fetch({ url, signal: caller.signal })
    if (code === 'cancelled') caller.abort()
    else t.mock.timers.tick(400)
    await assertRejectsCode(pending, code)
    release([address])
    await setImmediate()
  }
  assert.equal(cancel.mock.callCount(), 2)
  assert.equal(calls.length, 0)
})

test('P13 a private redirect or a changed answer never reaches a second socket', async (t) => {
  const { client, calls, lookup } = offline(t, [
    redirect('//127.0.0.1/admin'), redirect('/same-host'), redirect('http://0x01010101/'),
  ])
  await assertRejectsCode(client.fetch({ url }), 'policy_blocked')
  lookup.mock.mockImplementationOnce(async () => answers('10.0.0.1'), 2)
  await assertRejectsCode(client.fetch({ url }), 'policy_blocked')
  await assertRejectsCode(client.fetch({ url }), 'policy_blocked')
  assert.equal(lookup.mock.callCount(), 4)
  assert.equal(calls.length, 3)
  assert.ok(calls.every((call) => call.options.host === address))
})

test('P13 allows three redirects and denies a fourth before connecting', async (t) => {
  const jumps = [redirect('/1'), redirect('/2'), redirect('/3')]
  const { client, calls } = offline(t, [...jumps, reply('ok'), ...jumps, redirect('/4')])
  assert.equal((await client.fetch({ url })).url, 'https://example.org/3')
  await assertRejectsCode(client.fetch({ url }), 'invalid_upstream_response')
  assert.equal(calls.length, 8)
})

test('invalid fetch arguments and a pre-aborted caller never initiate DNS', async (t) => {
  const { client, calls, lookup } = offline(t)
  for (const input of [
    null, {}, { url: 1 }, { url: ' ' }, { url, start: -1 }, { url, start: 0.5 }, { url, maxChars: 0 },
    { url, maxChars: null }, { url, maxChars: Infinity }, { url, signal: {} },
  ]) await assertRejectsCode(client.fetch(input as FetchInput), 'invalid_request')
  const cancelled = await assertRejectsCode(client.fetch({ url, signal: AbortSignal.abort() }), 'cancelled')
  assert.equal(cancelled.fetchProvider, undefined)
  assert.equal(cancelled.provider, undefined)
  assert.equal(lookup.mock.callCount(), 0)
  assert.equal(calls.length, 0)
})

test('shared detailed fetch matches the Python SDK, CLI and HTTP page', async (t) => {
  const path = join(__dirname, '..', '..', 'tests', 'fixtures', 'parity', 'fetch', 'detailed.json')
  const fixture = JSON.parse(readFileSync(path, 'utf8'))
  const { max_chars: maxChars, ...input } = fixture.input
  const { client, calls } = offline(t, [reply(fixture.response.body, fixture.response.content_type)])
  const page = await client.fetch({ ...input, maxChars, detailed: true })
  const { retrievedAt, ...meta } = page.meta
  const { durationMs, ...stats } = page.stats
  assert.equal(calls.length, 1)
  assert.ok(Number.isFinite(Date.parse(retrievedAt)))
  assert.ok(Number.isInteger(durationMs) && durationMs >= 0)
  assert.deepEqual(wireKeys({ ...page, stats, meta }), fixture.expected)
})

test('shared detailed fetch trims only outer plain text whitespace before paging', async (t) => {
  const body = '  甲😀乙\n'
  const { client } = offline(t, Array.from({ length: 5 }, () => reply(body)))
  const options = { url, detailed: true, maxChars: 2 } as const
  const first = await client.fetch(options)
  assert.deepEqual([first.content, first.totalChars, first.nextStart, first.stats.returnedChars], ['甲😀', 3, 2, 2])
  const last = await client.fetch({ ...options, start: first.nextStart! })
  assert.deepEqual([last.content, last.start, last.nextStart, last.stats.returnedChars], ['乙', 2, null, 1])
  const beyond = await client.fetch({ ...options, start: 4 })
  assert.deepEqual([beyond.content, beyond.start, beyond.nextStart], ['', 3, null])
  const compact = await client.fetch({ url, maxChars: 2 })
  assert.deepEqual([compact.content, compact.totalChars, compact.nextStart], ['  ', 6, 2])
  assert.equal((await client.fetch({ url, start: compact.nextStart! })).content, '甲😀乙\n')
})

test('shared detailed fetch keeps internal Unicode line breaks and preserves compact offsets', async (t) => {
  const body = '\u0085甲\u0085😀乙\u0085'
  const { client } = offline(t, [reply(body), reply(body), reply(body)])
  const options = { url, detailed: true, maxChars: 2 } as const
  const first = await client.fetch(options)
  assert.deepEqual([first.content, first.totalChars, first.nextStart], ['甲\u0085', 4, 2])
  const last = await client.fetch({ ...options, start: first.nextStart! })
  assert.deepEqual([last.content, last.nextStart], ['😀乙', null])
  assert.equal((await client.fetch({ url })).content, body)
})

test('shared detailed fetch counts U+FEFF at either edge and inside UTF-8 text', async (t) => {
  const cases = [
    ['\ufeff甲😀乙', '\ufeff甲😀乙'],
    ['甲😀乙\ufeff', '甲😀乙\ufeff'],
    [' \ufeff甲😀乙\ufeff ', '\ufeff甲😀乙\ufeff'],
    ['甲\ufeff😀乙', '甲\ufeff😀乙'],
    ['\ufeff\ufeff甲', '\ufeff\ufeff甲'],
    ['\ufeff', '\ufeff'],
  ] as const
  const { client } = offline(t, cases.flatMap(([body]) => [reply(body), reply(body)]))
  for (const [body, expected] of cases) {
    const points = Array.from(expected)
    const first = await client.fetch({ url, detailed: true, maxChars: 2 })
    assert.equal(first.content, points.slice(0, 2).join(''), body)
    assert.equal(first.totalChars, points.length)
    assert.equal(first.nextStart, points.length > 2 ? 2 : null)
    const rest = await client.fetch({ url, detailed: true, start: first.nextStart ?? first.totalChars })
    assert.equal(first.content + rest.content, expected)
    assert.equal(rest.nextStart, null)
  }
})

test('shared detailed fetch leaves legacy decoding, HTML and media checks intact', async (t) => {
  const { client } = offline(t, [
    reply('\ufeff甲😀乙\ufeff'), reply('\ufeff'), reply('\ufeff<p>甲😀乙</p>', 'text/html'),
    reply('\ufeff%PDF-1.4'), reply('\ufeff甲\u001f乙'),
  ])
  assert.equal((await client.fetch({ url })).content, '甲😀乙\ufeff')
  await assertRejectsCode(client.fetch({ url }), 'invalid_upstream_response')
  assert.equal((await client.fetch({ url, detailed: true })).content, '甲😀乙')
  await assertRejectsCode(client.fetch({ url, detailed: true }), 'unsupported_media_type')
  await assertRejectsCode(client.fetch({ url, detailed: true }), 'unsupported_media_type')
})

test('shared detailed fetch uses the declared byte order before counting code points', async (t) => {
  const path = join(__dirname, '..', '..', 'tests', 'fixtures', 'parity', 'fetch', 'charsets.json')
  const cases: { charset: string | null, content_type?: string, hex: string, text: string }[] = JSON.parse(readFileSync(path, 'utf8'))
  const replies = cases.flatMap(({ charset, content_type, hex }) => {
    const response = reply(Buffer.from(hex, 'hex'), content_type ?? 'text/plain; charset=' + charset)
    return [response, response]
  })
  const { client } = offline(t, replies)
  for (const { charset, text } of cases) {
    const first = await client.fetch({ url, detailed: true, maxChars: 3 })
    assert.equal(first.meta.charset, charset?.toLowerCase() ?? null)
    assert.equal(first.content, Array.from(text).slice(0, 3).join(''), charset ?? 'no charset')
    assert.equal(first.totalChars, Array.from(text).length)
    assert.equal(first.nextStart, 3)
    const last = await client.fetch({ url, detailed: true, start: first.nextStart })
    assert.equal(first.content + last.content, text)
    assert.equal(last.nextStart, null)
  }
})

test('shared detailed fetch keeps explicit UTF-16 markers without changing compact mode', async (t) => {
  const body = reply(Buffer.from('\ufeff甲😀乙', 'utf16le'), 'text/plain; charset=utf-16le')
  const { client } = offline(t, [body, body])
  assert.equal((await client.fetch({ url })).content, '甲😀乙')
  assert.equal((await client.fetch({ url, detailed: true })).content, '\ufeff甲😀乙')
})

test('shared detailed fetch rejects host context while compact fetch ignores it', async (t) => {
  const extras = [
    { requestId: 'ctx' }, { traceId: 'ctx' }, { metadata: { start: 0, tag: 'ctx' } },
    { requestId: 'ctx', traceId: 'ctx' }, { detailed: false, traceId: 'ctx' }, { clientTag: 'ctx' },
  ]
  const { client, calls, lookup } = offline(t, Array.from({ length: extras.length * 2 }, () => reply('abcd')))
  const input = { url, start: 1, maxChars: 2 }
  for (const bad of [
    { detailed: 'true' }, { detaled: false }, { maxChar: 2 }, { max_chars: 2 }, { start: '1' },
    { openAccess: false }, { open_access: false }, { yearFrom: 2020 }, { language: 'en' },
  ]) {
    await assertRejectsCode(client.fetch({ ...input, ...bad } as FetchInput), 'invalid_request')
  }
  for (const extra of extras) {
    await assertRejectsCode(client.fetch({ ...input, ...extra, detailed: true }), 'invalid_request')
  }
  assert.equal(lookup.mock.callCount(), 0)
  for (const reader of [client, new (await import('souwen')).SouWen({ allowPublicFetch: true })]) {
    for (const extra of extras) {
      const page = await reader.fetch({ ...input, ...extra })
      assert.equal(page.content, 'bc')
      assert.doesNotMatch(JSON.stringify(page), /ctx/)
    }
  }
  assert.equal(calls.length, extras.length * 2)
  for (const call of calls) assert.doesNotMatch(call.request, /ctx|requestId|traceId|metadata/)
})

test('shared detailed fetch rate limits retain the source and Retry-After', async (t) => {
  const path = join(__dirname, '..', '..', 'tests', 'fixtures', 'parity', 'fetch', 'rate-limited.json')
  const fixture = JSON.parse(readFileSync(path, 'utf8'))
  t.mock.method(Date, 'now', () => Date.parse(fixture.now))
  const replies = fixture.cases.map(({ header }: { header: string | null }) =>
    reply('ignored', 'text/plain', header === null ? [] : ['Retry-After: ' + header], 429))
  const { client, calls } = offline(t, [...replies, ...replies, ...replies, ...replies])
  const esm = await import('souwen')
  for (const reader of [client, new esm.SouWen({ allowPublicFetch: true })]) {
    for (const detailed of [false, true]) {
      for (const { header, seconds } of fixture.cases) {
        const error = await assertRejectsCode(reader.fetch({ ...fixture.input, detailed }), fixture.error.code)
        assert.equal(error.provider, undefined)
        assert.deepEqual({
          code: error.code, provider: error.fetchProvider, retryable: error.retryable, failed: error.failures,
          retry_after_seconds: error.retryAfterSeconds ?? null,
        }, { ...fixture.error, retry_after_seconds: seconds }, String(header))
      }
    }
  }
  assert.equal(calls.length, 4 * fixture.cases.length)
})

test('shared detailed fetch rejects partial pages and names the source of response errors', async (t) => {
  const path = join(__dirname, '..', '..', 'tests', 'fixtures', 'parity', 'fetch', 'rejected.json')
  const fixture = JSON.parse(readFileSync(path, 'utf8'))
  const replies = fixture.cases.map((c: { body?: string, media?: string, headers?: Record<string, string>, status: number }) =>
    reply(c.body ?? 'X'.repeat(256), c.media ?? 'text/plain',
      Object.entries(c.headers ?? {}).map(([name, value]) => name + ': ' + value), c.status))
  const { client, calls } = offline(t, replies)
  for (const c of fixture.cases) {
    const error = await assertRejectsCode(client.fetch({ ...fixture.input, detailed: true }), c.code, c.name)
    assert.equal(error.provider, undefined, c.name)
    assert.equal(error.fetchProvider, 'builtin-fetch', c.name)
    assert.equal(error.retryable, c.retryable ?? false, c.name)
    assert.equal(error.retryAfterSeconds, undefined, c.name)
  }
  assert.equal(calls.length, fixture.cases.length)
})

test('detailed reads distinguish page length from source quality and count Unicode code points', async (t) => {
  const html = '<html lang="zh"><head><meta name="author" content="Ada"><meta property="og:site_name" content="Test">' +
    '<meta property="article:published_time" content="2025-04-01"></head><body>甲😀' + '乙'.repeat(198) + '</body></html>'
  const { client, lookup } = offline(t, [reply(html, 'text/html; charset=UTF-8'), reply('甲😀乙')])
  await assertRejectsCode(client.fetch({ url, maxChars: 200001, detailed: true }), 'invalid_request')
  await assertRejectsCode(client.fetch({ url, detailed: true, language: 'en' } as FetchInput), 'invalid_request')
  assert.equal(lookup.mock.callCount(), 0)
  const page = await client.fetch({ url, provider: 'builtin-fetch', detailed: true, maxChars: 2 })
  assert.deepEqual([page.totalChars, page.stats.returnedChars, page.content, page.nextStart], [200, 2, '甲😀', 2])
  assert.equal(page.meta.quality, 'high')
  assert.equal(page.meta.cached, false)
  assert.ok(!page.truncated && !page.meta.partial && !page.meta.archived)
  assert.equal(page.meta.author, 'Ada')
  assert.equal(page.meta.language, 'zh')
  assert.equal(page.meta.siteName, 'Test')
  assert.equal(page.meta.publishedDate, '2025-04-01')
  assert.equal(page.meta.mediaType, 'text/html')
  assert.deepEqual(page.messages.map(m => m.code), ['more_content'])
  const short = await client.fetch({ url, detailed: true, start: 2 })
  assert.equal(short.stats.returnedChars, 1)
  assert.equal(short.meta.charset, null)
  assert.ok(short.meta.partial && short.meta.quality === 'low')
  assert.deepEqual(short.messages.map(m => m.code), ['low_quality'])
})

test('P12 Unicode offsets are independent of UTF-16 and no body is shared across calls', async (t) => {
  const { client, calls } = offline(t, [
    reply('甲😀乙'), reply('甲😀乙'), reply('甲😀乙'), reply(''), reply('a'.repeat(20001)), reply('new'),
  ])
  const first = await client.fetch({ url, maxChars: 2 })
  assert.deepEqual(first, {
    url, title: null, content: '甲😀', start: 0, totalChars: 3, nextStart: 2, truncated: false,
    egress: 'direct', sources: ['builtin-fetch'],
  })
  const last = await client.fetch({ url, start: first.nextStart!, maxChars: 2 })
  assert.equal(first.content + last.content, '甲😀乙')
  assert.equal(last.nextStart, null)
  const beyond = await client.fetch({ url, start: 999 })
  assert.deepEqual([beyond.start, beyond.content, beyond.nextStart], [3, '', null])
  await assertRejectsCode(client.fetch({ url }), 'invalid_upstream_response')
  const defaults = await client.fetch({ url })
  assert.deepEqual([defaults.content.length, defaults.nextStart, defaults.truncated], [20_000, 20_000, false])
  assert.equal((await new SouWen({ allowPublicFetch: true }).fetch({ url })).content, 'new')
  assert.equal(calls.length, 6)
})

test('extracts static article text, paragraphs, lists and safe links without executing page code', async (t) => {
  const html = `<title>Example &amp; test</title><nav>navigation</nav>
    <main>other content<article><h1>正文</h1><p>甲 &amp; 乙</p>
    <p>Read <a href="/guide">the guide</a>.</p>
    <ul><li>first</li><li>second</li></ul>
    <script>throw new Error('script')</script><style>style</style><nav>menu</nav>
    <a href="javascript:alert(1)">label</a> <a href="https://user@example.org">account</a>
    <a href="http://127.0.0.1">local</a><aside>sidebar</aside><span hidden>private</span>
    </article></main><footer>footer</footer>`
  const { client, calls } = offline(t, [
    reply(html, 'text/html; charset=UTF-8'),
    reply('<nav>skip</nav><main><h1>Heading</h1><p>Short article</p></main>', 'text/html'),
    reply('<title>CAPTCHA - Wikipedia</title><article>' + 'This is an article. '.repeat(15) + '</article>', 'text/html'),
  ])
  const page = await client.fetch({ url })
  assert.equal(page.title, 'Example & test')
  assert.equal(page.content, '正文\n甲 & 乙\nRead [the guide](https://example.org/guide).\n- first\n- second\nlabel account local')
  assert.equal((await client.fetch({ url })).content, 'Heading\nShort article')
  assert.match((await client.fetch({ url })).content, /This is an article/)
  assert.equal(calls.length, 3)
})

test('P14 rejects logins, challenge pages, JS shells, non-text and incomplete responses', async (t) => {
  const html = [
    '<title>Sign in to continue</title><p>Account</p>',
    '<form><input type="password"></form><p>Continue</p>',
    '<title>Just a moment...</title><p>Wait</p>', '<div id="root"></div><script>init()</script>',
    '<nav>Menu</nav><main>Loading...</main>', '<p>Verify you are human</p>', '<h1>请完成安全验证</h1>',
    '<p>环境异常</p><p>当前环境异常，完成验证后即可继续访问。</p>',
    '<div>'.repeat(300) + 'deeply nested',
  ]
  const cases: [Buffer, string][] = [
    ...html.map((value): [Buffer, string] => [reply(value, 'text/html'), 'invalid_upstream_response']),
    [reply('Please complete the CAPTCHA to continue.'), 'invalid_upstream_response'],
    [reply('Just a moment...\nChecking your browser'), 'invalid_upstream_response'],
    [reply('  \n\t'), 'invalid_upstream_response'],
    [reply('<title>Access Denied</title><p>Access to this resource is restricted.</p>' + 'Footer links '.repeat(100), 'text/html'), 'invalid_upstream_response'],
    [reply('pdf', 'application/pdf'), 'unsupported_media_type'],
    [reply(Buffer.from([0, 1])), 'unsupported_media_type'],
    [reply('text', 'text/plain; charset=unknown-charset'), 'unsupported_media_type'],
    [reply('text', 'text/plain', ['Content-Encoding: unknown']), 'unsupported_media_type'],
    [reply('text', 'text/plain', ['Content-Type: text/html']), 'invalid_upstream_response'],
    [reply('partial', 'text/plain', [], 206), 'invalid_upstream_response'],
    [reply('restricted', 'text/html', [], 403), 'policy_blocked'],
    [reply('wait', 'text/plain', [], 429), 'rate_limited'],
  ]
  const { client } = offline(t, cases.map(([data]) => data))
  for (const [index, [, code]] of cases.entries()) await assertRejectsCode(client.fetch({ url }), code, String(index))
})

test('P14 limits actual wire and decoded bytes, including concatenated gzip members', async (t) => {
  const cap = 4 * 1024 * 1024
  const gzip = (bytes: Buffer) => reply(bytes, 'text/plain', ['Content-Encoding: gzip'])
  const { client } = offline(t, [
    reply('x'.repeat(cap)), reply('x'.repeat(cap + 1)),
    gzip(Buffer.concat([gzipSync('x'.repeat(cap)), gzipSync('x')])),
    gzip(gzipSync('broken').subarray(0, -3)),
    gzip(gzipSync('gzip')), reply(deflateSync('deflate'), 'text/plain', ['Content-Encoding: deflate']),
    reply(brotliCompressSync('brotli'), 'text/plain', ['Content-Encoding: br']),
  ])
  assert.equal((await client.fetch({ url })).totalChars, cap)
  await assertRejectsCode(client.fetch({ url }), 'payload_too_large')
  await assertRejectsCode(client.fetch({ url }), 'payload_too_large')
  await assertRejectsCode(client.fetch({ url }), 'invalid_upstream_response')
  for (const body of ['gzip', 'deflate', 'brotli']) assert.equal((await client.fetch({ url })).content, body)
})

test('aborting or expiring during DNS prevents all late connections', async (t) => {
  const { calls, lookup } = offline(t)
  t.mock.timers.enable({ apis: ['setTimeout'] })
  for (const code of ['cancelled', 'deadline_exceeded']) {
    let release!: (result: ReturnType<typeof answers>) => void
    lookup.mock.mockImplementationOnce(() => new Promise<ReturnType<typeof answers>>((resolve) => { release = resolve }))
    const controller = new AbortController()
    const client = new SouWen({ allowPublicFetch: true, timeoutMs: 400 })
    const pending = client.fetch({ url, signal: controller.signal })
    if (code === 'cancelled') controller.abort()
    else t.mock.timers.tick(400)
    const error = await assertRejectsCode(pending, code)
    assert.equal(error.fetchProvider, undefined)
    assert.equal(error.provider, undefined)
    release(answers(address))
    await setImmediate()
  }
  assert.equal(calls.length, 0)
})

for (const code of ['cancelled', 'deadline_exceeded']) {
  test('shared detailed fetch attributes an in-flight ' + code + ' in both modes', async (t) => {
    t.mock.timers.enable({ apis: ['setTimeout'] })
    const { client, calls } = offline(t, [null, null], { timeoutMs: 1000 })
    for (const detailed of [false, true]) {
      const controller = new AbortController()
      const pending = client.fetch({ url, detailed, provider: 'builtin-fetch', signal: controller.signal })
      await setImmediate()
      const call = calls.at(-1)!
      assert.match(call.request, /^GET /)
      assert.equal(call.socket.destroyed, false)
      if (code === 'cancelled') controller.abort()
      else t.mock.timers.tick(1000)
      const error = await assertRejectsCode(pending, code)
      assert.equal(call.socket.destroyed, true)
      assert.equal(error.fetchProvider, 'builtin-fetch')
      assert.equal(error.provider, undefined)
      assert.equal(error.retryable, code === 'deadline_exceeded')
      assert.equal(error.retryAfterSeconds, undefined)
    }
    assert.equal(calls.length, 2)
  })
}

test('P13 fails closed when direct TLS socket control is unavailable', async (t) => {
  const { client, calls, lookup } = offline(t)
  const connect = tls.connect
  try {
    Reflect.set(tls, 'connect', undefined)
    await assertRejectsCode(client.fetch({ url }), 'unsupported_capability')
  } finally {
    Reflect.set(tls, 'connect', connect)
  }
  assert.equal(lookup.mock.callCount(), 0)
  assert.equal(calls.length, 0)
})

test('P13 all redirect lookups use one monotonic deadline', async (t) => {
  const { calls, lookup } = offline(t, [redirect('/second'), redirect('/third')])
  let now = 0
  t.mock.method(performance, 'now', () => now)
  lookup.mock.mockImplementation(async () => {
    now += 40
    return answers(address)
  })
  const client = new SouWen({ allowPublicFetch: true, timeoutMs: 100 })
  const error = await assertRejectsCode(client.fetch({ url }), 'deadline_exceeded')
  assert.equal(error.fetchProvider, 'builtin-fetch')
  assert.equal(lookup.mock.callCount(), 3)
  assert.equal(calls.length, 2)
})

test('P14 aborting during body streaming tears down the socket', async (t) => {
  const { client, calls } = offline(t, [reply('partial page').subarray(0, -4)])
  const controller = new AbortController()
  const pending = client.fetch({ url, signal: controller.signal })
  await setImmediate()
  assert.equal(calls[0]!.socket.destroyed, false)
  controller.abort()
  const error = await assertRejectsCode(pending, 'cancelled')
  assert.equal(error.fetchProvider, 'builtin-fetch')
  assert.equal(calls[0]!.socket.destroyed, true)
})

test('P14 technical headings and quoted prompts remain readable', async (t) => {
  const article = 'The following examples explain the response. '.repeat(20)
  const { client } = offline(t, [
    reply('<title>Show more posts from example</title><article>' + article + '</article>', 'text/html'),
    reply('<title>环境异常</title><p>遇到「当前环境异常，完成验证后即可继续访问」的提示时，请先检查网络。</p>', 'text/html'),
    reply('<title>403 Forbidden</title><article><p>403 is an HTTP response. ' + article + '</p><p>' + article + '</p></article>', 'text/html'),
    reply('  \nPlain text  \n'),
  ])
  assert.match((await client.fetch({ url })).content, /examples explain/)
  assert.match((await client.fetch({ url })).content, /请先检查网络/)
  assert.match((await client.fetch({ url })).content, /HTTP response/)
  assert.equal((await client.fetch({ url })).content, '  \nPlain text  \n')
})

const article = '<title>Default</title><article><p>Built-in text</p></article>'

test('both entries, search and plain text work before the first HTML parser import', async (t) => {
  // 隔离模块缓存，给编译后的 SDK 放一个一加载就会失败的解析器。
  const dir = mkdtempSync(join(tmpdir(), 'souwen-lazy-html-'))
  t.after(() => rmSync(dir, { recursive: true, force: true }))
  cpSync(dirname(require.resolve('souwen')), join(dir, 'dist'), { recursive: true })
  const parser = join(dir, 'node_modules', 'parse5')
  mkdirSync(parser, { recursive: true })
  writeFileSync(join(parser, 'index.js'), 'throw new Error("parser unavailable")')
  const cjs = require(join(dir, 'dist', 'index.js')) as typeof import('souwen')
  const esm = await import(pathToFileURL(join(dir, 'dist', 'esm.mjs')).href) as typeof import('souwen')
  assert.equal(cjs.SouWen, esm.SouWen)
  offline(t, [reply('Plain'), reply(article, 'text/html')])
  const client = new esm.SouWen({
    allowPublicFetch: true,
    apiTransport: async () => jsonReply({ message: { items: [] } }),
  })
  await client.search({ domain: 'paper', providers: ['crossref'], query: 'example' })
  assert.equal((await client.fetch({ url })).content, 'Plain')
  await assertRejectsCode(client.fetch({ url }), 'provider_unavailable')
})

test('an HTML extractor sees the final page only and its text uses Unicode pagination', async (t) => {
  const seen: Parameters<HtmlExtractor>[0][] = []
  const html = reply(article, 'text/html')
  const { client, calls } = offline(t, [redirect('/final'), html, html, html, html], {
    async htmlExtractor(input) {
      seen.push(input)
      if (seen.length === 3) return null
      if (seen.length === 4) return { title: null, content: 'Untitled' }
      return { content: '甲😀乙', url: 'https://other.example/', sources: ['ignored'] }
    },
  })
  const first = await client.fetch({ url, maxChars: 2 })
  assert.deepEqual(first, {
    title: 'Default', content: '甲😀', totalChars: 3, start: 0, nextStart: 2, truncated: false,
    egress: 'direct', url: 'https://example.org/final', sources: ['builtin-fetch'],
  })
  assert.deepEqual(Object.keys(seen[0]!).sort(), ['html', 'signal', 'url'])
  assert.equal(seen[0]!.html, article)
  assert.equal(seen[0]!.url, first.url)
  assert.ok(seen[0]!.signal instanceof AbortSignal)
  const last = await client.fetch({ url: first.url, start: first.nextStart! })
  assert.equal(last.content, '乙')
  assert.equal(last.nextStart, null)
  const fallback = await client.fetch({ url })
  assert.deepEqual([fallback.title, fallback.content], ['Default', 'Built-in text'])
  assert.equal((await client.fetch({ url })).title, null)
  assert.equal(seen.length, 4)
  assert.equal(calls.length, 5)
})

test('plain text, disallowed targets and rejected HTML never reach an extractor', async (t) => {
  const extractor = t.mock.fn(() => ({ content: 'unexpected' }))
  const { client } = offline(t, [
    reply(article),
    redirect('https://127.0.0.1/'),
    reply('<form><input type=password></form><p>Login</p>', 'text/html'),
    reply('<title>Just a moment...</title><article>Wait</article>', 'text/html'),
    reply('<script>load()</script>', 'text/html'),
    reply('<div>'.repeat(300) + 'nested', 'text/html'),
    reply('x'.repeat(4 * 1024 * 1024 + 1), 'text/html'),
  ], { htmlExtractor: extractor })
  assert.equal((await client.fetch({ url })).content, article)
  await assertRejectsCode(client.fetch({ url }), 'policy_blocked')
  for (let index = 0; index < 4; index++) await assertRejectsCode(client.fetch({ url }), 'invalid_upstream_response')
  await assertRejectsCode(client.fetch({ url }), 'payload_too_large')
  assert.equal(extractor.mock.callCount(), 0)
})

test('extractor failures are neutral and invalid output cannot override the page checks', async (t) => {
  const secret = 'private extractor detail'
  const attempts: (() => unknown)[] = [
    () => { throw new SouWenError('policy_blocked', secret) },
    async () => { throw new Error(secret) },
    () => ({ get content() { throw new Error(secret) } }),
    () => undefined, () => [], () => ({}), () => ({ content: 5 }),
    () => ({ title: {}, content: secret }), () => ({ content: '   ' }),
    () => ({ title: 'Sign in to continue', content: secret }),
    () => ({ content: 'Loading...' }), () => ({ content: 'binary\x00text' }),
  ]
  const replies = attempts.map(() => reply(article, 'text/html'))
  const { client } = offline(t, replies, {
    htmlExtractor: () => attempts.shift()!() as ReturnType<HtmlExtractor>,
  })
  const count = attempts.length
  for (let i = 0; i < count; i++) {
    const error = await assertRejectsCode(client.fetch({ url }), 'invalid_upstream_response')
    assert.ok(error instanceof SouWenError)
    assert.equal(error.cause, undefined)
    assert.doesNotMatch(error.message, /private extractor detail|example\.org/)
  }
  assert.equal(attempts.length, 0)
})

test('the combined extracted title and text are limited by UTF-8 bytes before slicing', async (t) => {
  const content = '😀'.repeat(1024 * 1024)
  const { client } = offline(t, [reply(article, 'text/html'), reply(article, 'text/html')], {
    htmlExtractor: ({ url: target }) => ({ title: target === url ? 'x' : null, content }),
  })
  await assertRejectsCode(client.fetch({ url, maxChars: 1 }), 'payload_too_large')
  assert.equal((await client.fetch({ url: url + '/boundary', maxChars: 1 })).content, '😀')
})

for (const code of ['cancelled', 'deadline_exceeded']) {
  test('an uncooperative HTML extractor cannot delay ' + code, async (t) => {
    t.mock.timers.enable({ apis: ['setTimeout'] })
    const caller = new AbortController()
    let entered!: (signal: AbortSignal) => void
    const started = new Promise<AbortSignal>((resolve) => { entered = resolve })
    let finish!: () => void
    const { client } = offline(t, [reply(article, 'text/html')], {
      timeoutMs: 1000,
      htmlExtractor: ({ signal }) => new Promise((resolve, reject) => {
        entered(signal)
        finish = () => code === 'cancelled' ? reject(new Error('late failure')) : resolve({ content: 'late' })
      }),
    })
    const pending = client.fetch({ url, signal: caller.signal })
    const signal = await started
    if (code === 'cancelled') caller.abort()
    else t.mock.timers.tick(1000)
    const error = await assertRejectsCode(pending, code)
    assert.equal(error.fetchProvider, 'builtin-fetch')
    assert.equal(signal.aborted, true)
    finish()
    await setImmediate()
  })
}

test('a synchronous extractor cannot return a result past the shared deadline', async (t) => {
  let now = 0
  t.mock.method(performance, 'now', () => now)
  const { client } = offline(t, [reply(article, 'text/html')], {
    timeoutMs: 1000,
    htmlExtractor() {
      now = 1001
      return { content: 'late' }
    },
  })
  await assertRejectsCode(client.fetch({ url }), 'deadline_exceeded')
})
