import assert from 'node:assert/strict'
import { test } from 'node:test'
import { SouWen } from 'souwen'
import { assertRejectsCode, jsonReply } from './helpers.js'

function search(provider: 'openalex' | 'ietf' | 'github', body: unknown, limit = 2) {
  const client = new SouWen({ apiTransport: async () => jsonReply(body) })
  return client.search({
    query: 'test',
    domain: provider === 'github' ? 'code' : 'paper',
    providers: [provider],
    limit,
  })
}

const work = { title: 'Test', id: 'https://openalex.org/W123' }

test('OpenAlex accepts a DOI alone, deduplicates authors and handles sparse positions', async () => {
  const result = await search('openalex', {
    results: [{
      display_name: '<b>Optics</b>',
      doi: 'HTTPS://DOI.ORG/10.123/AbC',
      publication_year: '2024',
      authorships: [{ author: { display_name: ' Ada ' } }, { author: { display_name: 'Ada' } }],
      abstract_inverted_index: { end: [1_000_000_000], first: [0], next: [0] },
    }],
    meta: { count: '1' },
  })
  assert.equal(result.items[0]?.title, 'Optics')
  assert.equal(result.items[0]?.url, 'https://doi.org/10.123/AbC')
  assert.deepEqual(result.items[0]?.identifiers, [{ scheme: 'doi', value: '10.123/AbC' }])
  assert.deepEqual(result.items[0]?.authors, ['Ada'])
  assert.equal(result.items[0]?.year, 2024)
  assert.equal(result.items[0]?.snippet, 'first next end')
  assert.equal(result.counts[0]?.matched, null)
})

test('OpenAlex rejects an invalid work even alongside a valid one', async () => {
  for (const fields of [
    { id: 'https://reader@openalex.org/W1' },
    { id: 'http://openalex.org/W1' },
    { id: 'https://openalex.org/A1' },
    { doi: '10.1234/contains whitespace' },
    { title: '😀'.repeat(2049) },
    { authorships: [{ author: {} }] },
    { cited_by_count: -1 },
    { publication_year: 10_000 },
    { type: 'x'.repeat(65) },
    { abstract_inverted_index: { word: 42 } },
    { abstract_inverted_index: { ['x'.repeat(20_000)]: [0, 1, 2] } },
  ]) {
    await assertRejectsCode(search('openalex', { results: [work, { ...work, ...fields }] }), 'invalid_upstream_response')
  }
})

test('OpenAlex counts its parsed page before merging and bounds oversized responses', async () => {
  const page = { results: Array(200).fill(work), meta: { count: 200 } }
  const result = await search('openalex', page, 1)
  assert.equal(result.counts[0]?.returned, 200)
  assert.equal(result.items.length, 1)
  await assertRejectsCode(search('openalex', { results: Array(201).fill(work) }), 'invalid_upstream_response')
  await assertRejectsCode(search('openalex', { results: [work], meta: { count: 0 } }), 'invalid_upstream_response')
})

const draft = { name: 'draft-test', type: '/api/v1/name/doctypename/draft/', title: 'Test' }

test('P10 IETF accepts only matching document kinds and constrained revision strings', async () => {
  for (const rev of [undefined, null, 7, '7', '0000', '01/../x', '02\n']) {
    const result = await search('ietf', { objects: [{ ...draft, rev }] })
    assert.equal(result.items[0]?.url, 'https://datatracker.ietf.org/doc/draft-test/')
  }
  for (const objects of [
    [{ ...draft, name: 'rfc8200' }],
    [{ ...draft, name: 'draft-test/x' }],
    [{ ...draft, title: '  ' }],
    [draft, draft, draft],
  ]) {
    await assertRejectsCode(search('ietf', { objects }), 'invalid_upstream_response')
  }
  await assertRejectsCode(search('ietf', { objects: [draft], meta: { total_count: 0 } }), 'invalid_upstream_response')
})

test('P10 IETF truncates by code point and ignores upstream external links', async () => {
  const result = await search('ietf', {
    objects: [{
      ...draft,
      title: '😀'.repeat(2100),
      abstract: '<script>hidden</script>' + '😀'.repeat(2100),
      rev: '103',
      external_url: 'https://example.org/wrong',
    }],
  })
  const item = result.items[0]!
  assert.equal(Array.from(item.title).length, 2048)
  assert.ok(item.title.endsWith('😀'))
  assert.equal(item.snippet, '😀'.repeat(2000))
  assert.equal(item.url, 'https://www.ietf.org/archive/id/draft-test-103.txt')
})

const repo = { full_name: 'example/repo', html_url: 'https://github.com/example/repo' }

test('P11 GitHub filters invalid rows before applying limit and truncates descriptions', async () => {
  const result = await search('github', {
    items: [
      null,
      { ...repo, html_url: 'https://reader@github.com/example/repo' },
      { ...repo, html_url: 'javascript:void(0)' },
      { ...repo, full_name: 'a'.repeat(2049) },
      { ...repo, description: '<i>😀</i>'.repeat(501) },
      { ...repo, full_name: 'second/repo' },
    ],
    incomplete_results: false,
    total_count: 1,
  }, 1)
  assert.equal(result.counts[0]?.returned, 1)
  assert.equal(result.items[0]?.title, repo.full_name)
  assert.equal(result.items[0]?.snippet, '😀'.repeat(500))
  await assertRejectsCode(search('github', {
    items: [repo], incomplete_results: false, total_count: 0,
  }), 'invalid_upstream_response')
})

test('P11 GitHub expands at most once and only for an empty raw page', async () => {
  for (const [query, items, expected] of [
    ['rust tutorial', [], ['rust tutorial', 'rust tutorial in:name,description,readme']],
    ['rust tutorial', [null], ['rust tutorial']],
    ['rust language:rust', [], ['rust language:rust']],
    ['中文', [], ['中文']],
    ['中文 检索', [], ['中文 检索 in:name,description,readme']],
  ] as const) {
    const queries: (string | null)[] = []
    const client = new SouWen({ apiTransport: async (request) => {
      queries.push(new URL(request.url).searchParams.get('q'))
      return jsonReply({ items })
    } })
    await client.search({ domain: 'code', query })
    assert.deepEqual(queries, expected)
  }
})

test('GitHub distinguishes permission failure from exhausted quota and honors the later reset', async (t) => {
  t.mock.method(Date, 'now', () => 1_000_000)
  const input = { domain: 'code', query: 'repo' } as const
  const denied = new SouWen({ apiTransport: async () => jsonReply({}, 403, { 'X-RateLimit-Remaining': '1' }) })
  await assertRejectsCode(denied.search(input), 'provider_unavailable')
  for (const status of [403, 429]) {
    let calls = 0
    const client = new SouWen({ apiTransport: async () => {
      calls++
      return jsonReply({}, status, {
        'X-RateLimit-Remaining': '0', 'X-RateLimit-Reset': '1015', 'Retry-After': '5',
      })
    } })
    const error = await assertRejectsCode(client.search(input), 'rate_limited')
    assert.equal(error.retryAfterSeconds, 15)
    await assertRejectsCode(client.search(input), 'rate_limited')
    assert.equal(calls, 1)
  }
})
