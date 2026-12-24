import { SouWenError } from '../errors.js'
import type { FetchInput, FetchPage, HtmlExtractor } from '../types.js'
import { extract } from './extract.js'
import { download } from './request.js'
import { publicUrl } from './target.js'

function invalid(): never {
  throw new SouWenError('invalid_request', 'Check the URL, start, maxChars and cancellation signal.')
}

/** 按 Unicode 码点计数，只保留本页的 UTF-16 起止位置。 */
function paginate(content: string, offset: number, limit: number) {
  let totalChars = 0
  let begin = 0
  let end = 0
  for (const point of content) {
    if (totalChars < offset) begin += point.length
    if (totalChars < offset + limit) end += point.length
    totalChars++
  }
  return {
    content: content.slice(begin, end),
    totalChars,
    start: Math.min(offset, totalChars),
    nextStart: offset + limit < totalChars ? offset + limit : null,
    truncated: false,
  }
}

export async function fetchPublicPage(
  input: FetchInput,
  timeoutMs: number,
  htmlExtractor?: HtmlExtractor,
  dnsServers?: readonly string[],
): Promise<FetchPage> {
  if (!input || typeof input !== 'object' || Array.isArray(input)) invalid()
  const { url, start = 0, maxChars = 20_000, signal: caller } = input
  if (typeof url !== 'string' || !url.trim() || !Number.isSafeInteger(start) || start < 0
    || !Number.isSafeInteger(maxChars) || maxChars < 1
    || (caller !== undefined && !(caller instanceof AbortSignal))) invalid()

  const deadline = performance.now() + timeoutMs
  const controller = new AbortController()
  const signal = caller ? AbortSignal.any([controller.signal, caller]) : controller.signal
  function checkTime(): void {
    if (caller?.aborted) throw new SouWenError('cancelled', 'Page reading was cancelled.')
    if (signal.aborted || performance.now() >= deadline) {
      controller.abort()
      throw new SouWenError('deadline_exceeded', 'Page reading exceeded the time limit.')
    }
  }
  checkTime()
  const initial = publicUrl(url)
  // 重定向和 DNS 共用同一时限。系统 lookup 无法硬中断，取消后停止等待且禁止迟到连接。
  let timer: ReturnType<typeof setTimeout>
  function schedule(): void {
    const delay = Math.ceil(deadline - performance.now())
    timer = delay > 2_147_483_647
      ? setTimeout(schedule, 2_147_483_647)
      : setTimeout(() => controller.abort(), delay)
  }
  let onAbort!: () => void
  const aborted = new Promise<never>((_resolve, reject) => {
    onAbort = () => reject(new Error('aborted'))
    signal.addEventListener('abort', onAbort, { once: true })
  })
  schedule()
  try {
    const response = await Promise.race([download(initial, signal, checkTime, dnsServers), aborted])
    checkTime()
    const { title, content } = await Promise.race([
      extract(response, signal, checkTime, htmlExtractor),
      aborted,
    ])
    checkTime()
    const page = paginate(content, start, maxChars)
    checkTime()
    return { ...page, title, url: response.url.href, egress: 'direct', sources: ['builtin-fetch'] }
  } catch (error) {
    checkTime()
    if (error instanceof SouWenError) throw error
    throw new SouWenError('provider_unavailable', 'Unable to read this site. Try again later.')
  } finally {
    clearTimeout(timer!)
    signal.removeEventListener('abort', onAbort)
  }
}
