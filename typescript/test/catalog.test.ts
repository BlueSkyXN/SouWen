import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { test } from 'node:test'
import { SouWen, createFetchTransport, type ApiTransport, type Domain, type SourceId } from 'souwen'
import { assertRejectsCode, bodyReply, jsonReply } from './helpers.js'

interface Exchange {
  endpoint: string
  params: Record<string, string | string[]>
  post?: string | object
  media?: string
  headers?: Record<string, string>
  body: unknown
}

interface Sample extends Exchange {
  source: SourceId
  domain: Domain
  configured?: boolean
  next?: Exchange
  id?: string
  url: string
  year?: number
  matched?: number
  relation?: string
}

const catalog: Sample[] = JSON.parse(readFileSync(
  join(__dirname, '../../tests/fixtures/parity/search/catalog.json'), 'utf8',
))

function canned(sample: Exchange) {
  const text = typeof sample.body === 'string' ? sample.body : JSON.stringify(sample.body)
  return { body: Buffer.from(text), status: 200,
    headers: { 'content-type': sample.media ?? 'application/json', ...sample.headers } }
}

for (const sample of catalog) {
  const { source, domain, configured, next } = sample
  test('catalog request and projection: ' + source, async () => {
    const requests: { url: string, method: string, body?: string }[] = []
    const exchanges = next ? [sample, next] : [sample]
    const replay: ApiTransport = async request => {
      const response = canned(exchanges[requests.length]!)
      requests.push(request)
      return response
    }
    const normal = createFetchTransport(async (url, init) => {
      const response = canned(exchanges[requests.length]!)
      requests.push({ url, ...init })
      return new Response(response.body, response)
    })
    const apiTransport: ApiTransport = configured ? async () => assert.fail('unexpected fallback') : normal
    const options = { apiTransport, sourceTransports: configured ? { [source]: replay } : {} }
    const input = { query: 'optics', domain, providers: [source], limit: 2, detailed: true as const }
    for (const Client of [SouWen, (await import('souwen')).SouWen]) {
      requests.length = 0
      const result = await new Client(options).search(input)
      assert.equal(requests.length, exchanges.length)
      for (const [index, expected] of exchanges.entries()) {
        const req = requests[index]!
        assert.equal(req.url.split('?')[0], expected.endpoint)
        assert.equal(req.method, expected.post ? 'POST' : 'GET')
        const params = new URL(req.url, 'https://example.org').searchParams
        assert.deepEqual([...params.keys()].sort(), Object.entries(expected.params)
          .flatMap(([k, v]) => Array.isArray(v) ? v.map(() => k) : [k]).sort())
        for (const [key, value] of Object.entries(expected.params)) {
          assert.deepEqual(params.getAll(key), Array.isArray(value) ? value : [value])
        }
        assert.deepEqual(typeof expected.post === 'object' ? JSON.parse(req.body!) : req.body, expected.post)
      }
      const [item] = result.items
      assert.equal(result.items.length, 1)
      assert.equal(item!.title, 'Optics')
      assert.equal(item!.url, sample.url)
      assert.equal(item!.year, sample.year ?? null)
      if (sample.id) assert.equal(item!.id, sample.id)
      assert.deepEqual(item!.sources, [source])
      assert.deepEqual(result.meta.attempted, [source])
      assert.equal(result.counts[0]!.matched, sample.matched ?? null)
      assert.equal(result.counts[0]!.relation, sample.matched ? sample.relation ?? 'eq' : null)
    }
  })

  test('catalog rejects malformed pages: ' + source, async () => {
    const invalid: ApiTransport = async () => canned({ ...sample, body: sample.media ? '<html>Sign in</html>' : {} })
    const client = new SouWen({ apiTransport: invalid, sourceTransports: configured ? { [source]: invalid } : {} })
    await assertRejectsCode(client.search({ query: 'optics', domain, providers: [source] }), 'invalid_upstream_response')
  })
}

test('configured sources are absent until explicitly connected and never fall back to other transports', async () => {
  let calls = 0
  const provider = async () => { calls++; return jsonReply({}) }
  const client = new SouWen({ apiTransport: provider })
  for (const sample of catalog.filter(item => item.configured)) {
    assert.ok(!client.capabilities.search.includes(sample.source))
    await assertRejectsCode(client.search({ domain: sample.domain, providers: [sample.source], query: 'x' }),
      'unsupported_capability')
  }
  await assertRejectsCode(client.search({ domain: 'web', providers: ['baidu', 'searxng'], query: 'x' }),
    'unsupported_capability')
  assert.equal(calls, 0)
  assert.throws(() => new SouWen({ sourceTransports: { youtube: 'invalid' } as never }), { code: 'invalid_request' })
  assert.equal(new Set(catalog.map(c => c.source)).size, 33)
})

test('shared DOI collapses three distinct native records without adding their upstream counts', async () => {
  const client = new SouWen({ apiTransport: async request => canned(catalog.find(c => c.source === request.provider)!) })
  const result = await client.search({
    query: 'optics', detailed: true, providers: ['datacite', 'zenodo', 'openaire'],
  })
  assert.deepEqual(result.items[0]!.sources, ['datacite', 'zenodo', 'openaire'])
  assert.equal(result.stats.duplicates, 2)
  assert.deepEqual(result.counts.map(c => c.matched), [5, 20, 8])
})

test('ERIC alone accepts its text/plain JSON response and still validates the collection', async () => {
  const response = (text: string) => async () => bodyReply(Buffer.from(text), 200, 'text/plain;charset=utf-8')
  const valid = response(JSON.stringify(catalog.find(row => row.source === 'eric')!.body))
  const client = new SouWen({ apiTransport: valid })
  const request = { query: 'optics', domain: 'paper', providers: ['eric'] } as const
  assert.equal((await client.search(request)).items[0]?.id, 'eric:ED12345')
  await assertRejectsCode(client.search({ ...request, providers: ['crossref'] }), 'unsupported_media_type')
  await assertRejectsCode(new SouWen({ apiTransport: response('not JSON') }).search(request), 'invalid_upstream_response')
})

test('untrusted XML declarations, oversized nesting and wrong media are rejected', async () => {
  for (const text of [
    '<!DOCTYPE rss [<!ENTITY demo "example">]><rss><channel/></rss>',
    '<rss>' + '<n>'.repeat(70) + '</n>'.repeat(70) + '<channel/></rss>',
    '<rss><channel><item><title>Optics</title><link>javascript:x</link></item></channel></rss>',
  ]) {
    const client = new SouWen({ apiTransport: async () => bodyReply(Buffer.from(text), 200, 'application/xml') })
    await assertRejectsCode(client.search({ query: 'x', domain: 'news', providers: ['bing_news'] }),
      'invalid_upstream_response')
  }
  const client = new SouWen({ apiTransport: async () => jsonReply({}) })
  await assertRejectsCode(client.search({ query: 'x', domain: 'news', providers: ['bing_news'] }), 'unsupported_media_type')
})

test('Stack Overflow backoff is scoped to this client and preserves the first page', async () => {
  let calls = 0
  const apiTransport = async () => { calls++; return jsonReply({ items: [], backoff: 60 }) }
  const client = new SouWen({ apiTransport })
  const input = { query: 'optics', domain: 'code', providers: ['stackoverflow'] } as const
  assert.equal((await client.search(input)).items.length, 0)
  await assertRejectsCode(client.search(input), 'rate_limited')
  await new SouWen({ apiTransport }).search(input)
  assert.equal(calls, 2)
})
