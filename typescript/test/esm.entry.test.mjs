// 真正的 .mjs 静态导入消费者：ESM 入口执行 P01，并验证两入口共享同一实现。
import assert from 'node:assert/strict'
import { test } from 'node:test'
import helpers from '../build/helpers.js'
import { SouWen, SouWenError } from '../dist/esm.mjs'
import cjs from '../dist/index.js'

test('both module entries expose the same constructors', () => {
  assert.equal(cjs.SouWen, SouWen)
  assert.equal(cjs.SouWenError, SouWenError)
})

test('an ESM instance passes the CJS instanceof checks and vice versa', () => {
  const esmClient = new SouWen()
  assert.ok(esmClient instanceof cjs.SouWen)
  const cjsClient = new cjs.SouWen()
  assert.ok(cjsClient instanceof SouWen)
})

test('P01 runs through the ESM entry', async () => {
  await helpers.assertSearchCase(SouWen, SouWenError, helpers.loadParityCase())
})

test('an error thrown by one entry passes the other entry instanceof', async () => {
  const client = new SouWen({
    apiTransport: async () => ({
      status: 500,
      headers: { 'content-type': 'application/json' },
      body: new Uint8Array(0),
    }),
  })
  let thrown
  try {
    await client.search({ domain: 'paper', query: 'ok', providers: ['crossref'] })
  } catch (error) {
    thrown = error
  }
  assert.ok(thrown instanceof SouWenError, 'instanceof against the ESM class')
  assert.ok(thrown instanceof cjs.SouWenError, 'instanceof against the CJS class')
  assert.equal(thrown.code, 'provider_unavailable')
  assert.equal(thrown.name, 'SouWenError')
})

test('ESM exposes the public actions and installed capabilities', () => {
  const client = new SouWen({ timeoutMs: 8000 })
  assert.equal(typeof client.search, 'function')
  assert.equal(typeof client.fetch, 'function')
  assert.equal(client.capabilities.search.length, 32)
  assert.ok(client.capabilities.search.includes('arxiv'))
})
