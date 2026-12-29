import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { join } from 'node:path'
import type { ApiReply, ApiRequest, ApiTransport, SearchResult, SourceId, SouWen, SouWenError } from 'souwen'

/** 离线测试公共工具：共享样本加载与传输边界注入。 */

// 测试源码位于 typescript/test/、编译产物位于 typescript/build/，两者相对
// 仓库共享样本 tests/fixtures/parity/search/ 与包入口 dist/ 的深度一致。
const PARITY_DIR = join(__dirname, '..', '..', 'tests', 'fixtures', 'parity', 'search')

export interface ParityCase {
  case: string
  synthetic: boolean
  input: { domain: 'paper' | 'code', query: string, providers: SourceId[], limit: number }
  exchanges: {
    provider: string
    request: {
      method: string, origin: string, path: string, query: Record<string, string>
      headers?: Record<string, string>
    }
    response: { status: number, headers: Record<string, string>, body: unknown }
  }[]
  expected?: SearchResult
  expectedError?: string
  expectedFailures?: SearchResult['meta']['failed']
  expectedRetryAfterSeconds?: number
}

export function loadParityCase(name = 'crossref-paper.json'): ParityCase {
  return JSON.parse(readFileSync(join(PARITY_DIR, name), 'utf8')) as ParityCase
}

/** 只将 TS 字段改成共享样本使用的下划线写法，值和数组顺序原样核对。 */
export function wireKeys(value: unknown): unknown {
  if (Array.isArray(value)) return value.map(wireKeys)
  if (value === null || typeof value !== 'object') return value
  return Object.fromEntries(Object.entries(value).map(([key, item]) => [
    key.replace(/[A-Z]/g, c => '_' + c.toLowerCase()), wireKeys(item),
  ]))
}

export async function assertDetailedCase(Client: typeof SouWen): Promise<void> {
  const fixture = loadParityCase('detailed.json')
  const { transport, requests } = fixtureTransport(fixture)
  const result = await new Client({ apiTransport: transport }).search({ ...fixture.input, detailed: true })
  const { durationMs, ...stats } = result.stats
  assert.ok(Number.isInteger(durationMs) && durationMs >= 0)
  assert.deepStrictEqual(wireKeys({ ...result, stats }), fixture.expected)
  assert.equal(requests.length, fixture.exchanges.length)
  for (const x of fixture.exchanges) {
    assertRequestMatches(requests.find(r => r.provider === x.provider)!, x.request)
  }
}

/** 变体只复用 P01 请求和 HTTP 外层，每份 message 与预期均独立给出。 */
export function loadCrossrefCases(): ParityCase[] {
  const base = loadParityCase()
  const variants: (Pick<ParityCase, 'case' | 'expected' | 'expectedError'> & { message: unknown })[] =
    JSON.parse(readFileSync(join(PARITY_DIR, 'crossref-cases.json'), 'utf8'))
  return [base, ...variants.map(({ message, ...variant }) => {
    const fixture = structuredClone(base)
    delete fixture.expected
    const body = fixture.exchanges[0]!.response.body as { message: unknown }
    body.message = message
    return { ...fixture, ...variant }
  })]
}

export function loadSearchCases(): ParityCase[] {
  const cases = loadCrossrefCases()
  for (const group of ['openalex', 'ietf', 'github', 'multi']) {
    const data = readFileSync(join(PARITY_DIR, `${group}-cases.json`), 'utf8')
    cases.push(...JSON.parse(data) as ParityCase[])
  }
  return cases
}

/** 编译目录和独立归档消费者共用。构造函数来自调用方实际加载的包入口。 */
export async function assertSearchCase(
  Client: typeof SouWen,
  ErrorClass: typeof SouWenError,
  fixture: ParityCase,
): Promise<void> {
  assert.notEqual('expected' in fixture, 'expectedError' in fixture, 'specify exactly one outcome')
  const providers = fixture.input.providers
  if (fixture.exchanges.length) {
    assert.deepEqual([...new Set(fixture.exchanges.map(e => e.provider))], providers)
  }
  const { transport, requests } = fixtureTransport(fixture)
  const search = new Client({ apiTransport: transport }).search(fixture.input)
  if (fixture.expectedError !== undefined) {
    const error = await assertRejectsCode(search, fixture.expectedError, fixture.case)
    assert.ok(error instanceof ErrorClass)
    assert.equal(error.provider, providers.length === 1 ? providers[0] : undefined)
    assert.equal(error.retryAfterSeconds, fixture.expectedRetryAfterSeconds)
    assert.deepEqual(error.failures, fixture.expectedFailures ?? [])
  } else {
    assert.deepStrictEqual(await search, fixture.expected, fixture.case)
  }
  assert.equal(requests.length, fixture.exchanges.length, fixture.case)
  for (const provider of new Set(providers)) {
    const actual = requests.filter(request => request.provider === provider)
    const expected = fixture.exchanges.filter(exchange => exchange.provider === provider)
    assert.equal(actual.length, expected.length, `${fixture.case}: ${provider} request count`)
    expected.forEach((exchange, index) => assertRequestMatches(actual[index]!, exchange.request))
  }
}

/** 把样本响应体序列化为 UTF-8 字节，构造固定 ApiReply。 */
export function replyFromBody(
  response: ParityCase['exchanges'][number]['response'],
): ApiReply {
  const bytes = Buffer.from(JSON.stringify(response.body), 'utf8')
  return { status: response.status, headers: { ...response.headers }, body: new Uint8Array(bytes) }
}

export interface RecordedRequest {
  provider: string
  url: string
  method: string
  headers: Record<string, string>
  signal: AbortSignal
  maxBytes: number
}

/** 记录进入传输边界的请求，并按样本交换逐个返回响应。 */
export function fixtureTransport(
  fixtureCase: ParityCase,
  options: { onRequest?: (request: ApiRequest) => void } = {},
): { transport: ApiTransport, requests: RecordedRequest[] } {
  const requests: RecordedRequest[] = []
  const pending = [...fixtureCase.exchanges]
  const transport: ApiTransport = async (request) => {
    requests.push({
      provider: request.provider,
      url: request.url,
      method: request.method,
      headers: { ...request.headers },
      signal: request.signal,
      maxBytes: request.maxBytes,
    })
    options.onRequest?.(request)
    const index = pending.findIndex(exchange => exchange.provider === request.provider)
    if (index < 0) {
      throw new Error('no scripted exchange left')
    }
    return replyFromBody(pending.splice(index, 1)[0]!.response)
  }
  return { transport, requests }
}

export function jsonReply(
  body: unknown,
  status = 200,
  headers: Record<string, string> = {},
): ApiReply {
  const bytes = Buffer.from(JSON.stringify(body), 'utf8')
  return {
    status,
    headers: { 'content-type': 'application/json', ...headers },
    body: new Uint8Array(bytes),
  }
}

export function bodyReply(
  body: Uint8Array,
  status = 200,
  contentType = 'application/json',
): ApiReply {
  return { status, headers: { 'content-type': contentType }, body }
}

/** 逐项核对样本请求：方法、协议与主机、路径和全部查询参数（忽略参数顺序）。 */
export function assertRequestMatches(
  request: RecordedRequest,
  expected: ParityCase['exchanges'][number]['request'],
): void {
  assert.equal(request.method, expected.method, 'request method')
  const headers = new Headers(request.headers)
  assert.ok(!headers.has('authorization'))
  for (const [key, value] of Object.entries(expected.headers ?? {})) {
    assert.equal(headers.get(key), value, key)
  }
  const url = new URL(request.url)
  assert.equal(url.username + url.password + url.hash, '', 'unexpected user info or fragment')
  assert.equal(`${url.protocol}//${url.host}`, expected.origin, 'request origin')
  assert.equal(url.pathname, expected.path, 'request path')
  const actual: Record<string, string> = {}
  for (const [key, value] of url.searchParams.entries()) {
    if (key in actual) {
      throw new Error(`unexpected duplicate query parameter: ${key}`)
    }
    actual[key] = value
  }
  assert.deepStrictEqual(actual, expected.query, 'request query parameters')
}

export function assertDeepEqual(actual: unknown, expected: unknown, message: string): void {
  assert.deepStrictEqual(actual, expected, message)
}

/** 断言以指定 code 的 SouWenError 拒绝，并返回该错误供进一步断言。 */
export async function assertRejectsCode(
  promise: Promise<unknown>,
  code: string,
  message?: string,
): Promise<SouWenError> {
  try {
    await promise
  } catch (error) {
    assert.ok(
      error instanceof Error && error.name === 'SouWenError',
      `expected SouWenError, got ${String(error)}`,
    )
    assert.equal((error as { code?: string }).code, code, message)
    return error as SouWenError
  }
  throw new Error(`expected a rejection with code ${code}`)
}
