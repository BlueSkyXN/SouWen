import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'
import { probe } from '../scripts/check-live.mjs'

const samples = JSON.parse(readFileSync(new URL('../../scripts/census/queries.json', import.meta.url), 'utf8'))

test('manual probes reuse the frozen queries and require useful single-source responses', async () => {
  const queries = []
  const rows = await probe({
    async search({ domain, query, providers, limit }) {
      queries.push([domain, query, providers, limit])
      const items = Array.from({ length: samples.min_valid_results }, () => ({ title: 'item', sources: providers }))
      return { items, meta: { succeeded: providers, partial: false } }
    },
    async fetch({ url }) {
      assert.equal(url, samples.fetch_source_probes['builtin-fetch'][0])
      return { sources: ['builtin-fetch'], content: 'x'.repeat(samples.min_fetch_chars) }
    },
  }, samples)
  assert.deepEqual(queries, ['crossref', 'openalex', 'ietf', 'github'].map(id => {
    const { domain, probes } = samples.sources[id]
    return [domain, (probes ?? samples.domains[domain])[0], [id], samples.search_page_limit]
  }))
  assert.deepEqual(rows.map(r => r.outcome), Array(5).fill('PASS'))
})

test('one failure cannot hide later failures or expose their original messages', async () => {
  const rows = await probe({
    async search({ providers: [id] }) {
      if (id === 'crossref') throw Object.assign(new Error('private message'), { code: 'rate_limited' })
      if (id === 'openalex') throw { code: 'private detail' }
      return { meta: { succeeded: [id], partial: false }, items: [] }
    },
    async fetch() { return { sources: ['builtin-fetch'], content: 'short' } },
  }, samples)
  assert.deepEqual(rows.map(r => r.reason), ['rate_limited', 'request_failed', ...Array(3).fill('incomplete_result')])
  assert.ok(rows.every(r => r.outcome === 'FAIL'))
  assert.doesNotMatch(JSON.stringify(rows), /private/)
})
