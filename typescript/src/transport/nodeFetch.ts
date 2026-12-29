import { SouWenError } from '../errors.js'
import { getSearchProvider } from '../providers/index.js'
import type { SearchProviderDeclaration } from '../providers/provider.js'
import { validDoiQuery } from '../providers/text.js'
import type { ApiReply, ApiRequest, ApiTransport } from '../types.js'
import { replyHeaders } from './headers.js'

/** 只依赖 Fetch 的流式读取能力，允许宿主使用不同版本的 Node 或 Undici 类型。 */
interface FetchResponse {
  readonly status: number
  readonly headers: Iterable<[string, string]>
  readonly redirected?: boolean
  readonly url?: string
  readonly body: {
    cancel(): Promise<void>
    getReader(): {
      read(): Promise<{ done: boolean, value?: Uint8Array }>
      cancel(): Promise<void>
      releaseLock(): void
    }
  } | null
}

export type ApiFetch = (url: string, init: {
  method: 'GET'
  headers: Record<string, string>
  signal: AbortSignal
  redirect: 'manual'
}) => Promise<FetchResponse>

export class TransportLimitError extends SouWenError {
  constructor() {
    super('payload_too_large', 'response exceeded the allowed size')
    this.name = 'TransportLimitError'
  }
}

export function createNodeApiTransport(): ApiTransport {
  return createFetchTransport((url, init) => globalThis.fetch(url, init))
}

// 释放异常流时不等待底层清理，也不让宿主的清理异常覆盖原来的错误。
async function cancelBody(stream: { cancel(): Promise<void> } | null | undefined): Promise<void> {
  try { await stream?.cancel() } catch { /* 流可能已关闭或锁定 */ }
}

// 详情接口把编号放在路径里。用同一来源声明重建请求，完整 URL 必须一致。
function matchesDoiRequest(source: SearchProviderDeclaration, url: string): boolean {
  if (!source.searchMatches?.includes('doi')) return false
  const encoded = /\/(10\.[^?#]+)/.exec(url)?.[1]
  if (!encoded) return false
  try {
    const query = decodeURIComponent(encoded)
    return validDoiQuery(query) && source.buildRequest({ query, match: 'doi', limit: 1 }).url === url
  } catch {
    return false
  }
}

/** 只用于固定来源的搜索请求，宿主须遵守 signal、手动跳转和流式读取约定。 */
export function createFetchTransport(fetcher: ApiFetch): ApiTransport {
  if (typeof fetcher !== 'function') throw new TypeError('fetcher must be a function')
  return async ({ provider, url, method, headers, signal, maxBytes }: ApiRequest): Promise<ApiReply> => {
    // 固定路径和请求头由同一份来源声明派生，查询参数由搜索适配器编码。
    const source = getSearchProvider(provider)
    const spec = source?.buildRequest({ query: 'x', limit: 1 })
    const outgoing = { ...headers }
    if (!source || !spec || method !== 'GET' || typeof url !== 'string' || !url.startsWith('https://') ||
      (url.split('?', 1)[0] !== spec.url.split('?', 1)[0] && !matchesDoiRequest(source, url)) || url.includes('#') ||
      Object.entries(outgoing).some(([name, value]) => typeof value !== 'string' || spec.headers[name] !== value)) {
      throw new SouWenError('policy_blocked', 'Use the fixed search endpoint and its declared headers.')
    }
    if (!(signal instanceof AbortSignal) || !Number.isSafeInteger(maxBytes) || maxBytes < 1) {
      throw new SouWenError('invalid_request', 'Provide a cancellation signal and a positive byte limit.')
    }
    let response: FetchResponse | undefined
    try {
      signal.throwIfAborted()
      response = await fetcher(url, { method, headers: outgoing, signal, redirect: 'manual' })
      signal.throwIfAborted()
      const { status } = response
      // 仅接受原请求的响应。已跟随跳转的宿主不能靠最终的 200 状态绕过检查。
      if (
        response.redirected || (response.url && response.url !== url) ||
        !Number.isInteger(status) || status < 200 || status > 599 ||
        typeof response.headers?.[Symbol.iterator] !== 'function' ||
        (response.body !== null && typeof response.body?.getReader !== 'function')
      ) {
        throw new SouWenError('invalid_upstream_response', 'Expected a direct response from the search endpoint.')
      }
      const filtered = replyHeaders(response.headers)
      if (status >= 300 && status < 400) {
        void cancelBody(response.body)
        return { status, headers: filtered, body: new Uint8Array() }
      }
      const body = await readBody(response.body, maxBytes, signal)
      return { status, headers: filtered, body }
    } catch (error) {
      void cancelBody(response?.body)
      if (signal.aborted) throw new SouWenError('cancelled', 'The request was cancelled.')
      if (error instanceof TransportLimitError) throw error
      if (error instanceof SouWenError) {
        throw new SouWenError(error.code, 'The search transport rejected the request.', {
          retryAfterSeconds: error.code === 'rate_limited' ? error.retryAfterSeconds : undefined,
        })
      }
      throw new SouWenError('provider_unavailable', 'Unable to read the search response.')
    }
  }
}

async function readBody(stream: FetchResponse['body'], maxBytes: number, signal: AbortSignal): Promise<Uint8Array> {
  if (stream === null) return new Uint8Array()
  const reader = stream.getReader()
  const cancel = () => { void cancelBody(reader) }
  signal.addEventListener('abort', cancel, { once: true })
  const chunks: Uint8Array[] = []
  let received = 0
  try {
    if (signal.aborted) cancel()
    for (;;) {
      const { done, value } = await reader.read()
      signal.throwIfAborted()
      if (done) break
      if (!(value instanceof Uint8Array)) {
        throw new SouWenError('invalid_upstream_response', 'Expected a byte stream.')
      }
      received += value.byteLength
      if (received > maxBytes) throw new TransportLimitError()
      if (value.byteLength) chunks.push(value)
    }
  } finally {
    signal.removeEventListener('abort', cancel)
    reader.releaseLock()
  }
  const body = new Uint8Array(received)
  let offset = 0
  for (const chunk of chunks) {
    body.set(chunk, offset)
    offset += chunk.byteLength
  }
  return body
}
