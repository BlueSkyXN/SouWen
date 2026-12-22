import assert from 'node:assert/strict'
import { test } from 'node:test'
import { SouWen } from 'souwen'
import { assertRejectsCode, jsonReply } from './helpers.js'

function search(...works: Record<string, unknown>[]) {
  const items = works.map((work, index) => ({ DOI: '10.1234/' + index, title: ['Study'], ...work }))
  const apiTransport = async () => jsonReply({ message: { items } })
  return new SouWen({ apiTransport }).search({ domain: 'paper', providers: ['crossref'], query: 'test' })
}

test('Crossref projects display fields as text, removing markup and active content', async () => {
  const { items } = await search({
    title: ['<b title="a > b">A &amp; B</b> <img src=x onerror="bad()">study<!-- hidden -->'],
    abstract: '<jats:p>H<jats:sub>2</jats:sub>O<BR/>p&lt;0.05</jats:p>' +
      '<ScRiPt>if (x < 2) bad()</sCrIpT ><style>.hidden {}</style>',
    author: [
      { given: '<i>Ada</i>', family: '<a href="https://example.org">Lee</a>' },
      { given: '<script>bad()</script>' },
    ],
  })
  assert.equal(items[0]?.title, 'A & B study')
  assert.equal(items[0]?.snippet, 'H2O p<0.05')
  assert.deepEqual(items[0]?.authors, ['Ada Lee'])
})

test('Crossref keeps scientific comparisons and angle brackets in legacy DOI suffixes', async () => {
  const DOI = '10.1234/abc<12::AID-TEST>3.0.CO;2-P'
  const title = '0 < x < 1, p<0.05, t>5, x<y and y<z'
  const { items } = await search({ DOI, title: [title], abstract: '<em>a<b and c>d</em>, x < y > z' })
  assert.equal(items[0]?.title, title)
  assert.equal(items[0]?.snippet, 'a<b and c>d, x < y > z')
  assert.equal(items[0]?.identifiers[0]?.value, DOI)
  assert.equal(items[0]?.url, 'https://doi.org/10.1234/abc%3C12::AID-TEST%3E3.0.CO;2-P')
})

test('Crossref rejects markup in identifiers and handles text that becomes empty', async () => {
  await assertRejectsCode(search({ DOI: '10.1234/<script>bad()</script>' }), 'invalid_upstream_response')
  await assertRejectsCode(search({ title: ['<script>bad()</script>'] }), 'invalid_upstream_response')
  const { items } = await search({ abstract: '<img src=x><script>unfinished' })
  assert.equal(items[0]?.snippet, null)
})

test('Crossref uses code point limits after stripping outer whitespace and Python JATS tags', async () => {
  const title = '😀'.repeat(2048)
  const abstract = '😀'.repeat(20_000)
  const DOI = '10.1234/' + 'a'.repeat(500)
  const { items } = await search({
    DOI,
    title: [' ' + title + ' '],
    abstract: '<jats:p>' + abstract + '</jats:p>',
    type: '😀'.repeat(64),
  })
  assert.equal(items[0]?.title, title)
  assert.equal(items[0]?.snippet, abstract)
  assert.equal(items[0]?.id.length, 512)
  for (const work of [
    { DOI: DOI + 'a' },
    { abstract: abstract + 'a' },
    { type: '😀'.repeat(65) },
    { type: '' },
    { 'published-print': { 'date-parts': [[-1]] } },
    { 'is-referenced-by-count': '-1.0' },
    { title: 42 },
  ]) {
    await assertRejectsCode(search({}, work), 'invalid_upstream_response')
  }
})

test('Crossref drops malformed optional fields before computing page size and rank', async () => {
  const { items, counts } = await search(
    { DOI: null, link: null },
    { author: [{ given: 'Ada', affiliation: null }] },
    { DOI: 1 },
    { title: [null] },
    { 'is-referenced-by-count': 2.5 },
    {
      title: '😀String',
      link: [{ 'content-type': 'application/pdf', URL: 'https://example.org' }, null],
      'is-referenced-by-count': '1.0',
      created: { 'date-parts': [[' 2026 ', 1]] },
    },
  )
  assert.equal(counts[0]?.returned, 1)
  assert.equal(items[0]?.rank, 1)
  assert.equal(items[0]?.title, '😀')
  assert.equal(items[0]?.year, 2026)
})
