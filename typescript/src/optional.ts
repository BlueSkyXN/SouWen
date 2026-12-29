// 单独的包入口。只在应用选择适配器时加载相应的可选 peer。
import { ReadableStream } from 'node:stream/web'
import { SouWenError } from './errors.js'
import { createFetchTransport } from './transport/nodeFetch.js'
import type { ApiTransport, HtmlExtractor } from './types.js'

async function peer<T>(name: string, load: () => Promise<T>): Promise<T> {
  try {
    return await load()
  } catch {
    throw new SouWenError('unsupported_capability', `Install a compatible ${name} in the server application.`)
  }
}

export async function createProxyTransport(proxyUrl: string): Promise<{
  apiTransport: ApiTransport
  close: () => Promise<void>
}> {
  const { fetch, ProxyAgent } = await peer('undici', () => import('undici'))
  // 配置由服务端提供。不要把含凭据的 URL 放进错误消息或交给前端。
  let dispatcher: InstanceType<typeof ProxyAgent>
  try {
    const url = new URL(proxyUrl)
    if (!url.hostname || !['http:', 'https:', 'socks5:'].includes(url.protocol)) throw new TypeError()
    dispatcher = new ProxyAgent(url.href)
  } catch {
    throw new SouWenError('invalid_request', 'Check the server proxy configuration.')
  }
  return {
    apiTransport: createFetchTransport((url, init) => fetch(url, { ...init, dispatcher })),
    close: () => dispatcher.close(),
  }
}

type BrowserProfile = 'chrome' | 'firefox'

function checkProfile(profile?: BrowserProfile) {
  if (profile !== undefined && profile !== 'chrome' && profile !== 'firefox') {
    throw new SouWenError('invalid_request', 'Choose chrome or firefox, or omit the browser profile.')
  }
}

export async function createImpitTransport(profile?: BrowserProfile): Promise<ApiTransport> {
  checkProfile(profile)
  const { Impit } = await peer('impit', () => import('impit'))
  const client = new Impit({ browser: profile, followRedirects: false, timeout: 10_000 })
  return createFetchTransport((url, init) => client.fetch(url, init))
}

// impers 的 fetch 先缓冲完整响应。改用 Session 回调，在接收解压后的块时执行上限。
export async function createImpersTransport(profile?: BrowserProfile): Promise<ApiTransport> {
  checkProfile(profile)
  if (process.env.IMPER_DOWNLOAD_LIBCURL !== '0') {
    throw new SouWenError('invalid_request', 'Set IMPER_DOWNLOAD_LIBCURL=0 before loading impers.')
  }
  const { Session, isUsingImpersonate } = await peer('impers', () => import('impers'))
  if (profile && !await isUsingImpersonate()) {
    throw new SouWenError('unsupported_capability', 'The selected profile requires a local curl-impersonate library.')
  }
  return (request) => createFetchTransport(async (url, init) => {
    if (init.method !== 'GET') throw new SouWenError('unsupported_capability', 'This adapter only supports GET.')
    const session = new Session()
    const limit = new AbortController()
    const chunks: Buffer[] = []
    let size = 0
    let headerSize = 0
    try {
      const response = await session.get(url, {
        headers: init.headers,
        impersonate: profile,
        signal: AbortSignal.any([init.signal, limit.signal]),
        allowRedirects: false,
        timeout: 10,
        decodeContent: true,
        stream: true,
        headerCallback(chunk: Buffer) {
          headerSize += chunk.byteLength
          if (headerSize > 64 * 1024) limit.abort()
        },
        contentCallback(chunk: Buffer) {
          size += chunk.byteLength
          if (size > request.maxBytes) limit.abort()
          else chunks.push(Buffer.from(chunk))
        },
      })
      limit.signal.throwIfAborted()
      return {
        status: response.status,
        url: response.url,
        redirected: response.redirectCount > 0,
        headers: response.headers,
        body: ReadableStream.from(chunks),
      }
    } catch (error) {
      if (limit.signal.aborted) {
        throw new SouWenError('payload_too_large', 'Search response exceeded the allowed size.')
      }
      throw error
    } finally {
      await session.close()
    }
  })(request)
}

type ExtractorName = 'defuddle' | 'readability' | 'trafilatura'

function article(title: string | null | undefined, text: string | null | undefined) {
  const content = text?.trim()
  return content ? { title: title?.trim() || undefined, content } : null
}

/** 只处理已下载的页面。脚本不执行，入口不加载浏览器或向外请求。 */
export async function createHtmlExtractor(name: ExtractorName): Promise<HtmlExtractor> {
  if (name !== 'defuddle' && name !== 'readability' && name !== 'trafilatura') {
    throw new SouWenError('invalid_request', 'Choose defuddle, readability or trafilatura.')
  }
  const { parseHTML } = await peer('linkedom', () => import('linkedom'))
  function documentFrom(html: string) {
    const source = /<html[\s>]/i.test(html) ? html : `<html><body>${html}</body></html>`
    const { document } = parseHTML(source)
    for (const node of document.querySelectorAll('script,style,noscript,template,iframe,object,embed')) node.remove()
    return document
  }

  if (name === 'readability') {
    const { Readability } = await peer('@mozilla/readability', () => import('@mozilla/readability'))
    return ({ html, signal }) => {
      signal.throwIfAborted()
      const result = new Readability(documentFrom(html), {
        serializer: (node: { innerText?: string, textContent: string | null }) => node.innerText ?? node.textContent ?? '',
      }).parse()
      return article(result?.title, result?.content)
    }
  }
  if (name === 'defuddle') {
    const { default: exported } = await peer('defuddle', () => import('defuddle'))
    // Node 加载 CommonJS 时直接返回构造函数，部分打包器保留 default 包装。
    const Defuddle = typeof exported === 'function' ? exported : exported.default
    return ({ html, url, signal }) => {
      signal.throwIfAborted()
      const result = new Defuddle(documentFrom(html), {
        url,
        useAsync: false,
        fetch: async () => { throw new Error('Network access is disabled during extraction.') },
      }).parse()
      return result?.content ? article(result.title, documentFrom(result.content).body.innerText) : null
    }
  }
  const { prepare } = await peer('@markdownee/trafilaturacore', () => import('@markdownee/trafilaturacore'))
  return async ({ html, url, signal }) => {
    signal.throwIfAborted()
    const result = await prepare(html, { url })
    signal.throwIfAborted()
    return result.html ? article(result.metadata?.title, documentFrom(result.html).body.innerText) : null
  }
}
