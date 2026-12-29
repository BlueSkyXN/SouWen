import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import { test } from 'node:test'
import { SouWen, type SearchInput } from 'souwen'
import { assertRejectsCode, fixtureTransport, jsonReply, loadSearchCases } from './helpers.js'

const queryCases = JSON.parse(readFileSync(join(__dirname, '../../tests/fixtures/parity/search/query.json'), 'utf8'))

test('planning checks source capabilities locally, exact lookup verifies the returned identifier', async () => {
  const { doi, rfc } = queryCases
  const calls: URL[] = []
  const client = new SouWen({ apiTransport: async ({ provider, url }) => {
    calls.push(new URL(url))
    return jsonReply(provider === 'ietf' ? rfc.response : doi[provider])
  } })
  assert.deepEqual(client.capabilities.searchMatches.ietf, ['rfc'])
  assert.deepEqual(client.explain({ query: rfc.query, match: 'rfc' }).eligible, ['ietf'])
  assert.deepEqual(client.explain({ query: doi.query, match: 'doi' }).eligible, ['crossref', 'openalex'])
  assert.throws(() => client.explain({ query: 'q', match: 'doi' }))
  assert.throws(() => client.explain({ query: doi.query, match: 'doi', openAccess: true }))
  assert.throws(() => client.explain({ query: rfc.query, match: 'rfc', providers: ['crossref'] }))
  assert.equal(calls.length, 0)
  const result = await client.search({ query: doi.query, match: 'doi', detailed: true })
  assert.equal(result.items[0]?.id, doi.id)
  assert.deepEqual(result.items[0]?.sources, ['crossref', 'openalex'])
  assert.equal(result.items[0]?.fieldSources.year, 'openalex')
  assert.equal(result.stats.duplicates, 1)
  assert.deepEqual(calls.map(u => u.pathname).sort(), ['/works/10.1234/Optics', '/works/https://doi.org/10.1234/Optics'])
  const doc = await client.search({ query: rfc.query, match: 'rfc' })
  assert.equal(doc.items[0]?.id, rfc.id)
  assert.equal(calls.at(-1)?.searchParams.get('name'), 'rfc8200')
  await assertRejectsCode(client.search({ query: 'RFC 123', match: 'rfc' }), 'invalid_upstream_response')
  await assertRejectsCode(client.search({ query: '10.1234/wrong', match: 'doi', providers: ['crossref'] }), 'invalid_upstream_response')
})

test('only DOI resolver paths are decoded and link metadata stays out of requests', async () => {
  for (const [query, doi] of queryCases.doiInputs) {
    const requests: URL[] = []
    const client = new SouWen({ apiTransport: async ({ provider, url }) => {
      requests.push(new URL(url))
      return jsonReply(provider === 'crossref'
        ? { message: { DOI: doi, title: ['Lens'] } }
        : { id: 'https://openalex.org/W1', doi, display_name: 'Lens' })
    } })
    const result = await client.search({ query, match: 'doi', detailed: true })
    assert.equal(result.items[0]?.id, 'doi:' + doi.toLowerCase())
    assert.equal(result.items[0]?.sources.length, 2)
    assert.equal(requests.length, 2)
    for (const url of requests) {
      const prefix = url.hostname === 'api.openalex.org' ? '/works/https://doi.org/' : '/works/'
      assert.equal(decodeURIComponent(url.pathname), prefix + doi)
      assert.equal(url.search + url.hash, '')
    }
  }
  let calls = 0
  const client = new SouWen({ apiTransport: async () => { calls++; return jsonReply({}) } })
  for (const query of queryCases.invalidDoiLinks) {
    await assertRejectsCode(client.search({ query, match: 'doi' }), 'invalid_request')
  }
  assert.equal(calls, 0)
})

test('generated DOI links round trip without changing the identifier or request', async () => {
  for (const provider of ['crossref', 'openalex'] as const) {
    for (const [query, doi, link] of queryCases.doiRoundTrips) {
      const calls: string[] = []
      const client = new SouWen({ apiTransport: async ({ url }) => {
        calls.push(url)
        return jsonReply(provider === 'crossref'
          ? { message: { DOI: doi, title: ['Lens'] } }
          : { id: 'https://openalex.org/W1', doi, display_name: 'Lens' })
      } })
      const input = { providers: [provider], match: 'doi' } as const
      const first = (await client.search({ ...input, query })).items[0]!
      const again = (await client.search({ ...input, query: first.url!, detailed: true })).items[0]!
      assert.equal(first.url, link)
      assert.equal(again.url, link)
      assert.equal(again.id, first.id)
      assert.ok(again.identifiers.some(key => key.scheme === 'doi' && key.value === doi))
      assert.equal(calls.length, 2)
      assert.equal(calls[0], calls[1])
    }
  }
})

test('OpenAlex resolver metadata is decoded once before generating the public link', async () => {
  const link = 'https://doi.org/10.4321/id%3Fx%23y'
  const client = new SouWen({ apiTransport: async () => jsonReply({
    id: 'https://openalex.org/W1', doi: link + '?ref=index#part', display_name: 'Lens',
  }) })
  const result = await client.search({ providers: ['openalex'], query: '10.4321/id?x#y', match: 'doi' })
  assert.equal(result.items[0]?.url, link)
})

test('extra OpenAlex rows count before limiting and can satisfy a filter', async () => {
  const client = new SouWen({ apiTransport: async () => jsonReply(queryCases.openalexExtra) })
  const input = { query: 'light', providers: ['openalex'], detailed: true, limit: 1 } as const
  const result = await client.search(input)
  assert.deepEqual(result.items.map(x => x.title), ['First'])
  assert.equal(result.stats.received, 2)
  assert.equal(result.stats.omitted, 1)
  assert.deepEqual(result.messages.map(m => m.code), ['result_limit'])
  assert.deepEqual((await client.search({ ...input, yearFrom: 2020 })).items.map(x => x.title), ['Second'])
})

test('automatic filters verify missing and conflicting fields before merging', async () => {
  const { filtered } = queryCases
  const calls: string[] = []
  const client = new SouWen({ apiTransport: async ({ provider }) => {
    calls.push(provider)
    return jsonReply(filtered.response)
  } })
  const input = { query: filtered.query, domain: 'paper', language: 'EN', openAccess: false, yearFrom: 2020, detailed: true } as const
  const plan = client.explain(input)
  assert.equal(plan.excluded.crossref, 'unsupported_filter')
  assert.deepEqual(plan.eligible, ['openalex'])
  assert.deepEqual(plan.filters, { language: 'en', openAccess: false, yearFrom: 2020 })
  assert.equal(calls.length, 0)
  const result = await client.search(input)
  assert.deepEqual(calls, plan.eligible)
  assert.deepEqual(result.items.map(x => x.title), filtered.titles)
  assert.equal(result.stats.received, 1)
  assert.equal(result.counts[0]?.matched, 5)
  assert.deepEqual(Object.fromEntries(result.messages.map(m => [m.code, m.count])), filtered.counts)
})

test('precise lookup distinguishes a valid miss from a partial failure', async () => {
  const client = new SouWen({ apiTransport: async ({provider, url}) => {
    if (url.endsWith('unseen')) return jsonReply({}, 404)
    if (provider === 'openalex') return jsonReply({}, 429, { 'retry-after': '20' })
    return jsonReply(queryCases.doi.crossref)
  } })
  const result = await client.search({ query: 'doi:10.1234/OPTICS', match: 'doi', detailed: true })
  assert.equal(result.meta.partial, true)
  assert.equal(result.meta.failed[0]?.code, 'rate_limited')
  assert.equal(result.items[0]?.id, queryCases.doi.id)
  const empty = await client.search({ query: '10.1234/unseen', match: 'doi', providers: ['crossref'], detailed: true })
  assert.deepEqual(empty.items, [])
  assert.deepEqual(empty.messages.map(m => m.code), ['no_results'])
  for (const invalid of ['10.1234/', '10.1234/../x', '10.1234/extra words']) {
    assert.throws(() => client.explain({ query: invalid, match: 'doi' }))
  }
})

test('compact search ignores host context without dropping filters or spelling errors', async () => {
  const urls: URL[] = []
  const client = new SouWen({ apiTransport: async ({ url }) => {
    urls.push(new URL(url))
    return jsonReply({ results: [] })
  } })
  const input = { domain: 'paper', providers: ['openalex'], query: 'optics', openAccess: false } as const
  for (const bad of [
    { detailed: 'false' }, { detaled: true }, { open_access: false }, { year_from: 2020 },
    { resource_type: 'article' }, { filters: { yearFrom: 2020 } }, { cursor: 'more' }, { provider: 'crossref' },
    { yearForm: 2020 }, { yearFrom: '2020' }, { openAccess: 'false' }, { limit: '2' },
  ]) {
    const invalid = { ...input, requestId: 'ctx', ...bad }
    await assertRejectsCode(client.search(invalid as SearchInput), 'invalid_request')
  }
  assert.equal(urls.length, 0)
  for (const extra of [
    { requestId: 'ctx' }, { traceId: 'ctx' }, { metadata: { yearFrom: 1999, tag: 'ctx' } },
    { requestId: 'ctx', traceId: 'ctx' }, { detailed: false, traceId: 'ctx' }, { clientTag: 'ctx' },
  ]) {
    const options = { ...input, yearFrom: 2020, ...extra }
    const before: number = urls.length
    await assertRejectsCode(client.search({ ...options, detailed: true }), 'invalid_request')
    assert.equal(urls.length, before)
    const result = await client.search(options)
    assert.equal(urls.length, before + 1)
    assert.equal(urls[before]!.searchParams.get('filter'), 'from_publication_date:2020-01-01,is_oa:false')
    assert.doesNotMatch(urls[before]!.href + JSON.stringify(result), /ctx/)
  }
})

test('search errors keep the search provider in both modes', async () => {
  for (const detailed of [false, true]) {
    const client = new SouWen({ apiTransport: async () => jsonReply({}, 429, { 'retry-after': '7' }) })
    const error = await assertRejectsCode(client.search({
      domain: 'paper', providers: ['crossref'], query: 'optics', detailed,
    }), 'rate_limited')
    assert.equal(error.provider, 'crossref')
    assert.equal(error.fetchProvider, undefined)
    assert.equal(error.retryAfterSeconds, 7)
  }
})

test('filters are validated before dispatch and map to the selected source', async () => {
  const urls: URL[] = []
  const client = new SouWen({ apiTransport: async ({ url }) => {
    urls.push(new URL(url))
    return jsonReply({ results: [], meta: { count: 0 } })
  } })
  const input = { domain: 'paper', providers: ['openalex'], query: ' optics ', detailed: true } as const
  assert.ok(client.capabilities.searchFilters.openalex?.includes('language'))
  for (const bad of [
    { yearFrom: 2025, yearTo: 2020 }, { language: 'English' }, { openAccess: 1 },
    { providers: ['openalex', 'crossref'], language: 'en' }, { language: 'en', providers: undefined, domain: 'code' },
    { yearFrom: 0 }, { resourceType: 'article,is_oa:true' }, { detailed: 'true' },
    { limit: 51 }, { cursor: 'unimplemented' },
  ]) await assertRejectsCode(client.search({ ...input, ...bad } as SearchInput), 'invalid_request')
  assert.equal(urls.length, 0)
  const result = await client.search({
    ...input, language: 'EN', yearFrom: 2020, yearTo: 2025, openAccess: false, resourceType: 'article',
  })
  assert.equal(urls.length, 1)
  assert.equal(urls[0]!.searchParams.get('filter'),
    'from_publication_date:2020-01-01,to_publication_date:2025-12-31,language:en,is_oa:false,type:article')
  assert.equal(result.counts[0]?.matched, 0)
  assert.equal(result.stats.returned, 0)
  assert.deepEqual(result.messages.map(m => m.code), ['no_results'])
})

test('per-source cooldown keeps failure data without another network attempt', async () => {
  const client = new SouWen({
    apiTransport: async ({ provider }) => provider === 'openalex'
      ? jsonReply({ results: [{ id: 'https://openalex.org/W1', title: 'Example' }] })
      : jsonReply({}, 429, { 'retry-after': '60' }),
  })
  const input = { query: 'test', providers: ['crossref', 'openalex'], detailed: true } as const
  const first = await client.search(input)
  assert.deepEqual(first.meta.attempted, input.providers)
  assert.deepEqual(first.meta.failed, [{ provider: 'crossref', code: 'rate_limited', retryAfterSeconds: 60 }])
  const second = await client.search(input)
  assert.deepEqual(second.meta.attempted, ['openalex'])
  assert.ok(second.meta.failed[0]!.retryAfterSeconds! > 0)
  assert.deepEqual(second.messages.map(m => m.code), ['partial_results'])
  assert.deepEqual(second.meta.skipped, [])
})

test('mixed failures preserve the rate-limited source delay in detailed mode only', async () => {
  const fixture = loadSearchCases().find(c => c.case === 'P07-mixed-failures-normalize-invalid-response')!
  const { transport } = fixtureTransport(fixture)
  const client = new SouWen({ apiTransport: transport })
  const error = await assertRejectsCode(client.search({ ...fixture.input, detailed: true }), 'provider_unavailable')
  assert.equal(error.retryAfterSeconds, undefined)
  assert.deepEqual(error.failures, [
    { provider: 'crossref', code: 'provider_unavailable' },
    { provider: 'openalex', code: 'rate_limited', retryAfterSeconds: 25 },
  ])
})

test('HTTP 200 error objects cannot produce an empty successful search', async () => {
  const fixture = loadSearchCases().find(c => c.case === 'P07-error-objects-with-http-200')!
  const { transport } = fixtureTransport(fixture)
  const client = new SouWen({ apiTransport: transport })
  const error = await assertRejectsCode(client.search({ ...fixture.input, detailed: true }), 'provider_unavailable')
  assert.deepEqual(error.failures, fixture.expectedFailures)
})

test('only valid source collections contribute results and counts', async () => {
  const providers = ['crossref', 'openalex'] as const
  for (const malformed of [null, ...providers]) {
    const client = new SouWen({ apiTransport: async ({ provider }) => {
      if (provider === malformed) return jsonReply(provider === 'crossref' ? { error: 'not available' } : { results: {} })
      if (provider === 'crossref') {
        const message = malformed
          ? { items: [{ DOI: '10.1234/kept', title: ['Kept'] }] }
          : { items: [], 'total-results': 0 }
        return jsonReply({ message })
      }
      return jsonReply({ results: malformed ? [{ id: 'https://openalex.org/W1', title: 'Kept' }] : [] })
    } })
    const result = await client.search({ query: 'mixed', providers, detailed: true })
    assert.deepEqual(result.meta.succeeded, providers.filter(p => p !== malformed))
    assert.deepEqual(result.counts.map(row => row.provider), result.meta.succeeded)
    assert.equal(result.meta.partial, malformed !== null)
    assert.deepEqual(result.meta.failed.map(row => row.provider), malformed ? [malformed] : [])
    assert.deepEqual(result.items.map(hit => hit.title), malformed ? ['Kept'] : [])
    if (malformed) assert.deepEqual(result.items[0]!.sources, result.meta.succeeded)
    assert.deepEqual(result.messages.map(m => m.code), [malformed ? 'partial_results' : 'no_results'])
    if (!malformed) assert.deepEqual(result.counts.map(row => row.matched), [0, null])
  }
})

test('IETF RFCs and Internet-Drafts expose the same open access metadata as Python', async () => {
  const cases = loadSearchCases()
  for (const [name, type] of [
    ['P10-rfc-number-normalization', 'rfc'],
    ['P10-draft-name-and-revision', 'internet-draft'],
    ['P10-title-query-invalid-revision-falls-back-to-document', 'internet-draft'],
  ] as const) {
    const fixture = cases.find(c => c.case === name)!
    const { transport } = fixtureTransport(fixture)
    const result = await new SouWen({ apiTransport: transport }).search({ ...fixture.input, detailed: true })
    const hit = result.items[0]!
    assert.equal(hit.metadata.resourceType, type, fixture.case)
    assert.equal(hit.metadata.openAccess, true, fixture.case)
  }
})

test('incomplete upstream data and dropped rows are not confirmed empty pages', async () => {
  for (const [provider, body, code] of [
    ['github', { items: [], total_count: 12, incomplete_results: true }, 'incomplete_results'],
    ['github', { items: [{ full_name: 'invalid', html_url: 'relative' }], total_count: 1, incomplete_results: false }, 'records_dropped'],
    ['crossref', { message: { 'total-results': 1, items: [{ title: ['Bad'], DOI: '10.1234/b', author: null }] } }, 'records_dropped'],
  ] as const) {
    const client = new SouWen({ apiTransport: async () => jsonReply(body) })
    const data = await client.search({ query: 'study', providers: [provider], detailed: true })
    assert.equal(data.meta.partial, false)
    assert.deepEqual(data.meta.failed, [])
    assert.equal(data.stats.returned, 0)
    assert.deepEqual(data.messages.map(m => m.code), [code])
    assert.equal(data.messages[0]!.level, 'warning')
    assert.ok(data.messages[0]!.message.includes(provider))
  }
})

test('repository metadata only contains public allowlisted fields', async () => {
  const repo = {
    full_name: 'a/b', html_url: 'https://example.org/a/b', description: 'Example',
    stargazers_count: 0, language: 'Python', archived: false, forks_count: 7,
    topics: ['sample'], license: { spdx_id: 'MIT', note: 'private-field' }, extra: 'private-field',
  }
  const client = new SouWen({ apiTransport: async () => jsonReply({ items: [{}, repo, repo], incomplete_results: true }) })
  const data = await client.search({ query: 'test', providers: ['github'], limit: 1, detailed: true })
  assert.equal(data.meta.domain, 'code')
  assert.equal(data.counts[0]?.matched, null)
  assert.deepEqual(data.messages.map(message => message.code), ['incomplete_results', 'records_dropped'])
  assert.match(data.messages[1]!.message, /1 条/)
  const info = data.items[0]!.metadata
  assert.equal(info.language, null)
  assert.deepEqual(info.repository, {
    programmingLanguage: 'Python', stars: 0, forks: 7, topics: ['sample'], license: 'MIT', updatedAt: null, archived: false,
  })
  assert.ok(!JSON.stringify(data).includes('private-field'))
})

test('creation year never overrides an explicit publication date in either provider order', async () => {
  for (const withYear of [false, true]) {
    for (const providers of [['crossref', 'openalex'], ['openalex', 'crossref']] as const) {
      const client = new SouWen({
        apiTransport: async ({ provider }) => provider === 'crossref'
          ? jsonReply({ message: { items: [{ DOI: '10.1234/test', title: ['Study'], created: { 'date-parts': [[2026]] } }] } })
          : jsonReply({ results: [{ id: 'https://openalex.org/W1', doi: '10.1234/test', title: 'Same record',
            publication_date: '2019-10', ...(withYear ? { publication_year: 2019 } : {}) }] }),
      })
      const result = await client.search({ query: 'study', providers, detailed: true })
      assert.equal(result.stats.duplicates, 1)
      const hit = result.items[0]!
      assert.equal(hit.year, 2019)
      assert.equal(hit.metadata.publishedDate, '2019-10')
      assert.deepEqual(hit.fieldSources, providers[0] === 'openalex' ? {} : { year: 'openalex', publishedDate: 'openalex' })
    }
  }
})

test('conflicting dates do not override the primary publication year', async () => {
  for (const date of [null, '2019-10']) {
    const first = { doi: '10.1234/abc', id: 'https://openalex.org/W1', title: 'First', publication_year: 2018, publication_date: date }
    const second = { DOI: '10.1234/abc', title: ['Second'], published: { 'date-parts': [[2019, 10]] } }
    const client = new SouWen({
      apiTransport: async ({ provider }) => provider === 'openalex'
        ? jsonReply({ results: [first] }) : jsonReply({ message: { items: [second] } }),
    })
    const hit = (await client.search({ query: 'study', providers: ['openalex', 'crossref'], detailed: true })).items[0]!
    assert.equal(hit.year, 2018)
    assert.equal(hit.metadata.publishedDate, null)
    assert.ok(!('publishedDate' in hit.fieldSources))
  }
})

test('publication dates preserve precision and exclude invalid and record creation dates', async () => {
  const client = new SouWen({
    apiTransport: async ({ provider }) => provider === 'crossref'
      ? jsonReply({ message: { items: [
        { DOI: '10.1234/a', title: ['Created'], issued: null, created: { 'date-parts': [[2000, 5]] } },
        { DOI: '10.1234/b', title: ['Invalid'], 'published-print': { 'date-parts': [[2025, 2, 29]] } },
        { DOI: '10.1234/c', title: ['Year'], 'published-online': { 'date-parts': [[2023]] } },
        { DOI: '10.1234/d', title: ['Published'], published: { 'date-parts': [[2019, 10]] },
          issued: { 'date-parts': [[2020]] }, created: { 'date-parts': [[2026]] } },
        { DOI: '10.1234/e', title: ['Issued'], published: null, issued: { 'date-parts': [[2018, 3, 7]] } },
        { DOI: '10.1234/f', title: ['Recovered'], 'published-print': { 'date-parts': [[2025, 2, 29]] },
          'published-online': { 'date-parts': [[2025, 2, 28]] } },
        { DOI: '10.1234/g', title: ['Undated'], issued: null },
      ] } })
      : jsonReply({ results: [{ id: 'https://openalex.org/W99', title: 'Month', publication_date: '2025-07' }] }),
  })
  const data = await client.search({ query: 'test', providers: ['crossref', 'openalex'], detailed: true })
  assert.deepEqual(Object.fromEntries(data.items.map(hit => [hit.title, hit.metadata.publishedDate])), {
    Created: null, Invalid: null, Year: '2023', Month: '2025-07', Published: '2019-10', Issued: '2018-03-07',
    Recovered: '2025-02-28', Undated: null,
  })
  assert.equal(data.items.find(item => item.title === 'Created')?.year, null)
  assert.equal(data.items.find(item => item.title === 'Undated')?.year, null)
  const compact = await client.search({ query: 'test', domain: 'paper', providers: ['crossref'] })
  assert.equal(compact.items.find(item => item.title === 'Created')?.year, 2000)
  assert.ok(data.counts.every(row => row.matched === null && row.status === 'unknown'))
  assert.deepEqual(data.messages, [])
})
