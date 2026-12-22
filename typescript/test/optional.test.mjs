import assert from 'node:assert/strict'
import { cpSync, mkdirSync, mkdtempSync, rmSync, writeFileSync } from 'node:fs'
import { createRequire } from 'node:module'
import { tmpdir } from 'node:os'
import { dirname, join } from 'node:path'
import { test } from 'node:test'
import { pathToFileURL } from 'node:url'

const require = createRequire(import.meta.url)
const input = {
  provider: 'crossref', method: 'GET', url: 'https://api.crossref.org/works?query=demo',
  headers: {}, signal: new AbortController().signal, maxBytes: 4,
}

// 测试专用消费目录只提供本例选择的 peer，绝不加载开发机安装的原生库。
function isolated(t, name, source) {
  const dir = mkdtempSync(join(tmpdir(), 'souwen-adapter-'))
  t.after(() => rmSync(dir, { recursive: true, force: true }))
  cpSync(dirname(require.resolve('souwen')), join(dir, 'dist'), { recursive: true })
  const peer = join(dir, 'node_modules', name)
  mkdirSync(peer, { recursive: true })
  writeFileSync(join(peer, 'package.json'), JSON.stringify({ type: 'module', exports: './index.js' }))
  writeFileSync(join(peer, 'index.js'), source)
  return {
    api: require(join(dir, 'dist', 'optional.js')),
    peer: () => import(pathToFileURL(join(peer, 'index.js')).href),
  }
}

test('proxy is scoped to one client, never falls back to direct and closes explicitly', async t => {
  const { api, peer } = isolated(t, 'undici', `
    export let closed = false
    export class ProxyAgent {
      constructor(url) { this.url = url }
      async close() { closed = true }
    }
    export async function fetch(url, { dispatcher, redirect }) {
      if (dispatcher.url !== 'http://proxy.test:4321/' || redirect !== 'manual') throw Error()
      return new Response('ok')
    }
  `)
  await assert.rejects(api.createProxyTransport('file:///private'), { code: 'invalid_request' })
  const proxy = await api.createProxyTransport('http://proxy.test:4321')
  try {
    assert.equal(new TextDecoder().decode((await proxy.apiTransport(input)).body), 'ok')
  } finally {
    await proxy.close()
  }
  assert.equal((await peer()).closed, true)
})

test('impit keeps the native client bound to its fetch method and refuses redirects', async t => {
  const { api } = isolated(t, 'impit', `
    export class Impit {
      constructor(options) { this.options = options }
      async fetch(url, init) {
        if (this.options.followRedirects || init.redirect !== 'manual' || this.options.browser !== 'firefox') throw Error()
        return new Response(null, { status: 302, headers: { location: '/next' } })
      }
    }
  `)
  await assert.rejects(api.createImpitTransport('unknown'), { code: 'invalid_request' })
  const transport = await api.createImpitTransport('firefox')
  const result = await transport(input)
  assert.equal(result.status, 302)
  assert.deepEqual(result.headers, {})
})

test('impers is opt-in before import, limits callback bytes and isolates each session', async t => {
  const { api, peer } = isolated(t, 'impers', `
    export const autoDownloadAtImport = process.env.IMPER_DOWNLOAD_LIBCURL
    export const isUsingImpersonate = async () => false
    export let closed = 0
    export class Session {
      async get(url, opts) {
        if (!opts.stream || !opts.decodeContent || opts.allowRedirects || this.used) throw Error()
        this.used = true
        opts.headerCallback(Buffer.alloc(url.endsWith('big') ? 65537 : 1))
        opts.contentCallback(Buffer.from('test'))
        opts.signal.throwIfAborted()
        return { url, status: 200, headers: new Headers(), redirectCount: 0 }
      }
      async close() { closed++ }
    }
  `)
  const original = process.env.IMPER_DOWNLOAD_LIBCURL
  t.after(() => {
    if (original === undefined) delete process.env.IMPER_DOWNLOAD_LIBCURL
    else process.env.IMPER_DOWNLOAD_LIBCURL = original
  })
  delete process.env.IMPER_DOWNLOAD_LIBCURL
  await assert.rejects(api.createImpersTransport(), { code: 'invalid_request' })
  process.env.IMPER_DOWNLOAD_LIBCURL = '0'
  await assert.rejects(api.createImpersTransport('chrome'), { code: 'unsupported_capability' })
  const transport = await api.createImpersTransport()
  assert.equal((await peer()).autoDownloadAtImport, '0')
  assert.equal(new TextDecoder().decode((await transport(input)).body), 'test')
  await assert.rejects(transport({ ...input, maxBytes: 3 }), { code: 'payload_too_large' })
  await assert.rejects(transport({ ...input, url: input.url + 'big' }), { code: 'payload_too_large' })
  assert.equal((await peer()).closed, 3)
})
