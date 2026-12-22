import assert from 'node:assert/strict'
import { getEventListeners } from 'node:events'
import { setImmediate } from 'node:timers/promises'
import { test } from 'node:test'
import { SouWen, SouWenError, type ApiReply } from 'souwen'
import { assertRejectsCode, jsonReply } from './helpers.js'

const input = { domain: 'paper', providers: ['crossref'], query: 'controlled' } as const
const page = jsonReply({ message: { items: [] } })

test('search clears every timer and abort listener on success, sync failure and cancellation', async (t) => {
  const scheduled = t.mock.method(globalThis, 'setTimeout')
  const cleared = t.mock.method(globalThis, 'clearTimeout')
  const signals: AbortSignal[] = []
  const caller = new AbortController()
  const client = new SouWen({
    apiTransport({ signal }) {
      signals.push(signal)
      if (signals.length === 1) return Promise.resolve(page)
      if (signals.length === 2) throw new SouWenError('policy_blocked', 'host detail')
      caller.abort()
      return new Promise(() => {})
    },
  })
  await client.search(input)
  await assertRejectsCode(client.search(input), 'policy_blocked')
  await assertRejectsCode(client.search({ ...input, signal: caller.signal }), 'cancelled')
  assert.equal(signals.length, 3)
  for (const signal of signals) assert.equal(getEventListeners(signal, 'abort').length, 0)
  const released = new Set(cleared.mock.calls.map((call) => call.arguments[0]))
  for (const call of scheduled.mock.calls) {
    assert.ok(released.has(call.result), `timer left behind: ${call.arguments[1]} ms`)
  }
})

for (const reason of ['provider timeout', 'total deadline', 'caller abort'] as const) {
  test(`search stops on ${reason} even when the transport ignores cancellation`, async (t) => {
    t.mock.timers.enable({ apis: ['setTimeout'] })
    t.mock.method(performance, 'now', () => 0)
    const caller = new AbortController()
    const signals: AbortSignal[] = []
    let resolveLate!: (reply: ApiReply) => void
    let rejectLate!: (error: Error) => void
    const client = new SouWen({
      providerTimeoutMs: reason === 'provider timeout' ? 40 : 5000,
      timeoutMs: reason === 'total deadline' ? 40 : 5000,
      apiTransport({ signal }) {
        signals.push(signal)
        if (signals.length > 1) return Promise.resolve(page)
        return new Promise((resolve, reject) => {
          resolveLate = resolve
          rejectLate = reject
        })
      },
    })
    const pending = client.search({ ...input, signal: caller.signal })
    if (reason === 'caller abort') caller.abort()
    else t.mock.timers.tick(40)
    assert.equal(signals[0]?.aborted, true)
    await assertRejectsCode(pending, reason === 'caller abort' ? 'cancelled' : 'deadline_exceeded')
    assert.equal(getEventListeners(signals[0]!, 'abort').length, 0)

    // 迟到的成功、限流和拒绝都不应改变已结束的查询或令下一次查询进入冷却。
    if (reason === 'provider timeout') resolveLate(page)
    else if (reason === 'total deadline') resolveLate(jsonReply({}, 429, { 'retry-after': '90' }))
    else rejectLate(new SouWenError('rate_limited', 'late', { retryAfterSeconds: 90 }))
    await setImmediate()
    assert.deepEqual((await client.search(input)).meta.succeeded, ['crossref'])
    assert.equal(signals.length, 2)
  })
}

test('a response past the deadline cannot win while the timer callback is queued', async (t) => {
  let now = 0
  t.mock.method(performance, 'now', () => now)
  const client = new SouWen({
    providerTimeoutMs: 40,
    apiTransport: async () => {
      now = 41
      return page
    },
  })
  await assertRejectsCode(client.search(input), 'deadline_exceeded')
})

test('long deadlines use bounded Node timers and honor the remaining milliseconds', async (t) => {
  const maxDelay = 2_147_483_647
  let now = 0
  t.mock.method(performance, 'now', () => now)
  t.mock.timers.enable({ apis: ['setTimeout'] })
  const scheduled = t.mock.method(globalThis, 'setTimeout')
  let signal!: AbortSignal
  const client = new SouWen({
    timeoutMs: maxDelay + 50,
    providerTimeoutMs: maxDelay + 10,
    apiTransport(request) {
      signal = request.signal
      return new Promise(() => {})
    },
  })
  const pending = client.search(input)
  assert.equal(scheduled.mock.calls[0]!.arguments[1], maxDelay)
  now += maxDelay
  t.mock.timers.tick(maxDelay)
  assert.equal(signal.aborted, false)
  assert.equal(scheduled.mock.calls[1]!.arguments[1], 10)
  now += 10
  t.mock.timers.tick(10)
  await assertRejectsCode(pending, 'deadline_exceeded')
  assert.equal(signal.aborted, true)
})
