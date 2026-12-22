import assert from 'node:assert/strict'
import { test } from 'node:test'
import { setImmediate } from 'node:timers/promises'
import { SouWen, SouWenError, type ApiReply, type SourceId } from 'souwen'
import { assertRejectsCode, jsonReply } from './helpers.js'

const paper = { domain: 'paper', query: 'observation', limit: 1 } as const
const both = { ...paper, providers: ['crossref', 'openalex'] } as const
const doi = '10.1234/shared'
const crossref = jsonReply({ message: { items: [{ DOI: doi, title: ['First'] }], 'total-results': 8 } })
const openalex = jsonReply({
  results: [{ id: 'https://openalex.org/W123', doi, display_name: 'Second' }], meta: { count: 9 },
})

test('P06 default paper sources keep selection order when responses arrive in reverse', async () => {
  async function run(first: SourceId) {
    const pending = new Map<SourceId, (reply: ApiReply) => void>()
    const client = new SouWen({
      apiTransport: ({ provider }) => new Promise((resolve) => { pending.set(provider, resolve) }),
    })
    const query = client.search(paper)
    assert.deepEqual([...pending.keys()], ['crossref', 'openalex'])
    const order = first === 'crossref' ? ['crossref', 'openalex'] as const : ['openalex', 'crossref'] as const
    for (const provider of order) {
      pending.get(provider)!(provider === 'crossref' ? crossref : openalex)
      await setImmediate()
    }
    return query
  }
  const result = await run('openalex')
  assert.deepEqual(result, await run('crossref'))
  assert.equal(result.items.length, 1)
  assert.equal(result.items[0]?.title, 'First')
  assert.deepEqual(result.items[0]?.sources, ['crossref', 'openalex'])
  assert.deepEqual(result.counts.map(({ returned, matched }) => [returned, matched]), [[1, 8], [1, 9]])
})

test('P07 cooldown starts on the 429 even when the other source is still running', async (t) => {
  let now = 0
  t.mock.method(performance, 'now', () => now)
  let calls = 0
  let finish!: (reply: ApiReply) => void
  const client = new SouWen({
    apiTransport: async ({ provider }) => {
      if (provider === 'openalex') return new Promise((resolve) => { finish = resolve })
      return ++calls === 1 ? jsonReply({}, 429, { 'retry-after': '5' }) : crossref
    },
  })
  const pending = client.search(both)
  await setImmediate()
  now = 1000
  const single = { ...paper, providers: ['crossref'] } as const
  const blocked = await assertRejectsCode(client.search(single), 'rate_limited')
  assert.equal(blocked.retryAfterSeconds, 4)
  assert.equal(calls, 1)
  now = 3000
  finish(openalex)
  const result = await pending
  assert.equal(result.meta.partial, true)
  assert.deepEqual(result.meta.failed, [{ provider: 'crossref', code: 'rate_limited' }])
  assert.deepEqual(result.counts.map(c => c.provider), ['openalex'])
  now = 5000
  assert.equal((await client.search(single)).items.length, 1)
  assert.equal(calls, 2)
})

test('P07 all-failed searches retain ordered errors, policy, timeout and longest wait', async () => {
  for (const [left, right, expected] of [
    ['policy_blocked', 'policy_blocked', 'policy_blocked'],
    ['provider_timeout', 'deadline_exceeded', 'deadline_exceeded'],
    ['invalid_upstream_response', 'policy_blocked', 'provider_unavailable'],
    ['rate_limited', 'rate_limited', 'rate_limited'],
  ] as const) {
    const client = new SouWen({
      apiTransport: async ({ provider }) => {
        const first = provider === 'crossref'
        throw new SouWenError(first ? left : right, 'internal', { retryAfterSeconds: first ? 10 : 50 })
      },
    })
    const error = await assertRejectsCode(client.search(both), expected)
    assert.deepEqual(error.failures.map(f => f.provider), both.providers)
    assert.equal(error.retryAfterSeconds, expected === 'rate_limited' ? 50 : undefined)
  }
})

test('P08–P09 only default searches cancel slow peers after a 500 ms grace period', async (t) => {
  let now = 0
  t.mock.method(performance, 'now', () => now)
  t.mock.timers.enable({ apis: ['setTimeout'] })
  for (const named of [false, true]) {
    let slow!: AbortSignal
    let finish!: (reply: ApiReply) => void
    const client = new SouWen({
      apiTransport: async ({ provider, signal }) => {
        if (provider === 'crossref') return crossref
        slow = signal
        return new Promise((resolve) => { finish = resolve })
      },
    })
    const pending = client.search(named ? both : paper)
    await setImmediate()
    now += 499
    t.mock.timers.tick(499)
    await setImmediate()
    assert.equal(slow.aborted, false)
    now += 1
    t.mock.timers.tick(1)
    await setImmediate()
    assert.equal(slow.aborted, !named)
    finish(openalex)
    const { meta } = await pending
    assert.deepEqual(meta.succeeded, named ? both.providers : ['crossref'])
    assert.deepEqual(meta.failed, [])
    assert.equal(meta.partial, false)
  }
})

test('P09 demotion changes default order, explicit lookup stays available and recovery resets it', async (t) => {
  let now = 0
  t.mock.method(performance, 'now', () => now)
  const tried: SourceId[] = []
  let healthy = false
  const client = new SouWen({
    apiTransport: async ({ provider }) => {
      tried.push(provider)
      if (provider === 'openalex') return openalex
      return healthy ? crossref : jsonReply({}, 503)
    },
  })
  const single = { ...paper, providers: ['crossref'] } as const
  for (let i = 0; i < 3; i++) await assertRejectsCode(client.search(single), 'provider_unavailable')
  tried.length = 0
  now = 599_999
  assert.equal((await client.search(paper)).meta.partial, false)
  assert.deepEqual(tried, ['openalex'])
  now = 600_000
  tried.length = 0
  await client.search(paper)
  assert.deepEqual(tried, ['crossref', 'openalex'])
  for (let i = 0; i < 2; i++) await assertRejectsCode(client.search(single), 'provider_unavailable')
  healthy = true
  await client.search(single)
  tried.length = 0
  await client.search(paper)
  assert.deepEqual(tried, ['crossref', 'openalex'])
})

test('P09 second batch runs only when deduplication leaves too few distinct results', async (t) => {
  // 四个合成声明仅替换该测试的选源结果，不对用户开放自定义 URL 或来源注入。
  const registry = require('../dist/providers/index.js')
  const provider = registry.getSearchProvider('crossref')
  const ids = ['crossref', 'openalex', 'ietf', 'github'] as const
  t.mock.method(registry, 'defaultSearchOrder', () => ids.map((id, index) => ({
    ...provider, id, defaultPriority: index + 1,
    parseReply(reply: ApiReply, limit: number) {
      const page = provider.parseReply(reply, limit)
      for (const item of page.items) item.provider = id
      return page
    },
  })))
  const calls: SourceId[] = []
  const client = new SouWen({
    apiTransport: async ({ provider }) => {
      calls.push(provider)
      return provider === 'github'
        ? jsonReply({ message: { items: [{ DOI: '10.1234/other', title: ['Other'] }] } })
        : crossref
    },
  })
  const merged = await client.search({ ...paper, limit: 2 })
  assert.deepEqual(calls, ids)
  assert.deepEqual(merged.items.map(item => item.sources), [ids.slice(0, 3), ['github']])
  assert.deepEqual(merged.items.map(item => item.rank), [1, 2])
  calls.splice(0)
  const full = await client.search(paper)
  assert.deepEqual(calls, ids.slice(0, 3))
  assert.equal(full.meta.partial, false)
  assert.deepEqual(full.meta.failed, [])
})

test('P11 a second repository query shares the first request deadline and signal', async (t) => {
  const signals: AbortSignal[] = []
  let now = 0
  t.mock.method(performance, 'now', () => now)
  const client = new SouWen({
    providerTimeoutMs: 100,
    apiTransport: async ({ signal }) => {
      signals.push(signal)
      now += 60
      return jsonReply({ items: [], total_count: 0, incomplete_results: false })
    },
  })
  await assertRejectsCode(client.search({ domain: 'code', query: 'plain words' }), 'deadline_exceeded')
  assert.equal(signals.length, 2)
  assert.equal(signals[1], signals[0])
  assert.equal(signals[0]!.aborted, true)
})
