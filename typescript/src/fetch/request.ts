import { request as httpRequest, type IncomingMessage } from 'node:http'
import { request as httpsRequest } from 'node:https'
import { connect, isIP } from 'node:net'
import { connect as connectTLS, checkServerIdentity } from 'node:tls'
import { Transform, Writable } from 'node:stream'
import { pipeline } from 'node:stream/promises'
import { MIMEType, TextDecoder } from 'node:util'
import { createBrotliDecompress, createGunzip, createInflate } from 'node:zlib'
import { SouWenError } from '../errors.js'
import { parseRetryAfter } from '../transport/headers.js'
import { publicUrl, resolveTarget } from './target.js'

const MAX_BYTES = 4 * 1024 * 1024
const UTF8_BOM = Buffer.from('\ufeff')
const REDIRECTS = new Set([301, 302, 303, 307, 308])

function invalid(): never {
  throw new SouWenError('invalid_upstream_response', 'This site did not return a complete static page.')
}

function unsupported(): never {
  throw new SouWenError('unsupported_media_type', 'Choose a plain text or HTML page.')
}

type ReadMode = 'page' | 'fixed' | 'json' | 'jina'

/** 不指定 agent；Node 的 agent:false 会创建新 Agent，绕开这里的 createConnection。 */
async function open(
  url: URL, signal: AbortSignal, checkTime: () => void, onDispatch: () => void, dnsServers: readonly string[] | undefined, mode: ReadMode,
): Promise<IncomingMessage> {
  const secure = url.protocol === 'https:'
  const request = secure ? httpsRequest : httpRequest
  if (typeof request !== 'function' || typeof (secure ? connectTLS : connect) !== 'function'
    || (secure && typeof checkServerIdentity !== 'function')) {
    throw new SouWenError('unsupported_capability', 'Direct socket connections are unavailable.')
  }
  const { host, address } = await resolveTarget(url, signal, dnsServers)
  // 取消等待系统 DNS 后，迟到的解析结果不能启动连接。
  checkTime()
  const port = secure ? 443 : 80
  return new Promise((resolve, reject) => {
    const req = request({
      hostname: address,
      port,
      path: url.pathname + url.search,
      signal,
      headers: {
        Host: url.host,
        Connection: 'close',
        Accept: mode === 'json' || mode === 'jina' ? 'application/json' : 'text/html, text/plain',
        ...(mode === 'jina' ? { 'X-Return-Format': 'markdown' } : {}),
        'Accept-Encoding': 'gzip, deflate, br',
        'User-Agent': 'SouWen/1.0',
      },
      createConnection() {
        const options = { host: address, port, signal }
        if (!secure) return connect(options)
        return connectTLS({
          ...options,
          servername: isIP(host) ? undefined : host,
          rejectUnauthorized: true,
          checkServerIdentity: (_name, cert) => checkServerIdentity(host, cert),
        })
      },
    }, resolve)
    req.once('error', reject)
    req.once('upgrade', (_response, socket) => {
      socket.destroy()
      reject(new SouWenError('unsupported_media_type', 'Protocol upgrades are not supported.'))
    })
    req.end()
    // 首次 DNS 等待期间还没有发出请求。重定向后继续沿用首次请求的来源。
    onDispatch()
  })
}

function header(response: IncomingMessage, key: string): string {
  const values = response.headersDistinct[key] ?? []
  if (values.length > 1) invalid()
  return values[0]?.trim() ?? ''
}

function decoder(encoding: string) {
  switch (encoding.toLowerCase()) {
    case '':
    case 'identity': return null
    case 'gzip': return createGunzip()
    case 'deflate': return createInflate()
    case 'br': return createBrotliDecompress()
    default: return unsupported()
  }
}

async function readBody(response: IncomingMessage, signal: AbortSignal): Promise<Buffer> {
  const decompress = decoder(header(response, 'content-encoding'))
  const chunks: Buffer[] = []
  let received = 0
  let decoded = 0
  const tooLarge = () => new SouWenError('payload_too_large', 'Choose a document no larger than 4 MiB.')
  const wire = new Transform({
    transform(chunk: Buffer, _encoding, next) {
      received += chunk.length
      if (received > MAX_BYTES) next(tooLarge())
      else next(null, chunk)
    },
  })
  const sink = new Writable({
    write(chunk: Buffer, _encoding, next) {
      decoded += chunk.length
      if (decoded > MAX_BYTES) return next(tooLarge())
      chunks.push(chunk)
      next()
    },
  })
  try {
    if (decompress) await pipeline(response, wire, decompress, sink, { signal })
    else await pipeline(response, wire, sink, { signal })
  } catch (error) {
    if (error instanceof SouWenError) throw error
    invalid()
  }
  if (!response.complete || (decompress && decompress.bytesWritten !== received)) invalid()
  return Buffer.concat(chunks, decoded)
}

export async function download(
  initial: URL, signal: AbortSignal, checkTime: () => void, onDispatch: () => void,
  dnsServers?: readonly string[], detailed = false, mode: ReadMode = 'page',
) {
  let url = initial
  for (let hops = 0; ; hops++) {
    checkTime()
    const response = await open(url, signal, checkTime, onDispatch, dnsServers, mode)
    try {
      checkTime()
      const status = response.statusCode ?? 0
      if (REDIRECTS.has(status)) {
        const location = header(response, 'location')
        if (mode !== 'page' || hops >= 3 || !location) invalid()
        url = publicUrl(location, url)
        continue
      }
      if (status === 429) {
        const values = response.headersDistinct['retry-after']
        throw new SouWenError('rate_limited', 'Please try this site again later.', {
          retryAfterSeconds: values?.length === 1 ? parseRetryAfter(values[0], Date.now()) : undefined,
        })
      }
      if (status === 401 || status === 403) {
        throw new SouWenError('policy_blocked', 'Choose a page that does not require authentication.')
      }
      if (status >= 500 && status < 600) {
        throw new SouWenError('provider_unavailable', 'This site is temporarily unavailable.')
      }
      if (status !== 200 || response.headersDistinct['content-range'] !== undefined) invalid()
      const contentType = header(response, 'content-type')
      const media = contentType.split(';')[0]!.trim().toLowerCase()
      const allowed = mode === 'json' ? ['application/json'] : mode === 'jina'
        ? ['application/json', 'text/plain', 'text/markdown'] : ['text/plain', 'text/html']
      if (!allowed.includes(media)) unsupported()
      // MIMEType 识别引号内的分号和转义引号。先兼容已有的参数等号两侧空白。
      const declared = detailed && contentType.includes('"')
        ? new MIMEType(contentType.replace(/;\s*([^;="\s]+)\s*=\s*/g, ';$1=')).params.get('charset')
        : /;\s*charset\s*=\s*["']?([^;"'\s]+)/i.exec(contentType)?.[1]
      const charset = declared?.toLowerCase() || null
      let textDecoder: TextDecoder
      try {
        textDecoder = new TextDecoder(charset ?? 'utf-8', { fatal: true })
      } catch {
        unsupported()
      }
      const bytes = await readBody(response, signal)
      checkTime()
      const detailedText = detailed && media === 'text/plain'
      const bigEndianMark = bytes[0] === 0xfe && bytes[1] === 0xff
      let text: string
      try {
        // TextDecoder 默认把 UTF-16 当作小端。未指定字节序时，让大端标记决定解码方式。
        if (detailedText && charset === 'utf-16' && bigEndianMark) {
          textDecoder = new TextDecoder('utf-16be', { fatal: true })
        }
        text = textDecoder.decode(bytes)
      } catch {
        invalid()
      }
      if (/[\x00-\x08\x0b\x0e-\x1f]/.test(text) || text.startsWith('%PDF-')) unsupported()
      // 通用 UTF-16 用 BOM 标识字节序。UTF-8 和明确指定字节序的 UTF-16 按 Python 把它计入正文。
      if (detailedText && (
        (textDecoder.encoding === 'utf-8' && bytes.subarray(0, UTF8_BOM.length).equals(UTF8_BOM))
        || (charset === 'utf-16be' && bigEndianMark)
        || (charset === 'utf-16le' && bytes[0] === 0xff && bytes[1] === 0xfe)
      )) text = '\ufeff' + text
      return { url, text, html: media === 'text/html', media, charset }
    } finally {
      response.destroy()
    }
  }
}
