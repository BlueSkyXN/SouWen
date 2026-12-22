// 在空白消费目录运行。原生库必须从该应用的 node_modules 加载，禁止首次启动下载。
import assert from 'node:assert/strict'
import { createServer } from 'node:http'
import { once } from 'node:events'
import { test } from 'node:test'
import { SouWen, SouWenError } from 'souwen'
import { createHtmlExtractor, createImpersTransport, createImpitTransport, createProxyTransport } from 'souwen/optional'

const text = '多源检索的结果需要按标识符归并。This example checks extracted content and preserves Unicode. 😀 '
const html = '<html><head><title>Reader</title></head><body><article><h1>Reader</h1><script>discardThis()</script>' +
  '<p>' + text.repeat(12) + '</p></article></body></html>'

for (const name of ['defuddle', 'readability', 'trafilatura']) {
  test(name + ' extracts local HTML with its real peer', async t => {
    const fetch = t.mock.method(globalThis, 'fetch', () => { throw Error('unexpected fetch') })
    const extract = await createHtmlExtractor(name)
    const result = await extract({ html, url: 'https://article.example/', signal: new AbortController().signal })
    assert.match(result.content, /多源检索/)
    assert.match(result.content, /😀/)
    assert.doesNotMatch(result.content, /discardThis|<article>/)
    assert.equal(fetch.mock.callCount(), 0)
  })
}

test('HTTP proxy receives CONNECT for the fixed API and fails closed on refusal', async t => {
  const proxy = createServer()
  const targets = []
  proxy.on('connect', (req, socket) => {
    targets.push(req.url)
    socket.end('HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\nConnection: close\r\n\r\n')
  })
  proxy.listen(0, '127.0.0.1')
  await once(proxy, 'listening')
  t.after(() => proxy.close())
  const { apiTransport, close } = await createProxyTransport('http://127.0.0.1:' + proxy.address().port)
  t.after(close)
  const sdk = new SouWen({ apiTransport, timeoutMs: 3000 })
  await assert.rejects(sdk.search({ domain: 'paper', providers: ['crossref'], query: 'fixture' }),
    error => error instanceof SouWenError && error.code === 'provider_unavailable')
  assert.deepEqual(targets, ['api.crossref.org:443'])
})

for (const [name, factory] of [['impit', createImpitTransport], ['impers', createImpersTransport]]) {
  test(name + ' loads native libraries and honors pre-aborted calls', async () => {
    assert.equal(process.env.IMPER_DOWNLOAD_LIBCURL, '0')
    const transport = await factory()
    await assert.rejects(transport({
      method: 'GET', provider: 'crossref', url: 'https://api.crossref.org/works?query=test',
      headers: {}, signal: AbortSignal.abort(), maxBytes: 1024,
    }), error => error instanceof SouWenError && error.code === 'cancelled')
  })
}
