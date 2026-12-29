import { SouWenError } from '../errors.js'
import { hasInvalidOption } from '../options.js'
import type { DetailedFetchResult, FetchInput, FetchPage, FetchProvider, HtmlExtractor, Message } from '../types.js'
import { extract } from './extract.js'
import { readers, readerTarget, readPage } from './readers.js'

function invalid(): never {
  throw new SouWenError('invalid_request', 'Check the URL, start, maxChars and cancellation signal.')
}

// 对已通过控制字符检查的纯文本，按 Python 的空白规则去掉两端的 U+0085 等字符，保留 U+FEFF。
function trimPlainText(text: string): string {
  const space = /\p{White_Space}/u
  let start = 0
  let end = text.length
  while (start < end && space.test(text[start]!)) start++
  while (end > start && space.test(text[end - 1]!)) end--
  return text.slice(start, end)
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
  enabled: readonly FetchProvider[] = ['builtin-fetch'],
): Promise<FetchPage> {
  if (!input || typeof input !== 'object' || Array.isArray(input)) invalid()
  const { url, start = 0, maxChars = 20_000, signal: caller, detailed = false } = input
  const source = input.provider === undefined ? 'builtin-fetch' : input.provider
  if (typeof detailed !== 'boolean' || (source !== 'builtin-fetch' && !readers.includes(source))) invalid()
  if (!enabled.includes(source)) throw new SouWenError('unsupported_capability', 'Enable this reader on the client first.')
  if (hasInvalidOption('fetch', input, detailed)) invalid()
  if (typeof url !== 'string' || !url.trim() || !Number.isSafeInteger(start) || start < 0
    || !Number.isSafeInteger(maxChars) || maxChars < 1
    || (caller !== undefined && !(caller instanceof AbortSignal))) invalid()
  if (detailed) {
    if (maxChars > 200_000 || url.length > 4096) invalid()
    const length = Array.from(url).length
    if (length < 11 || length > 2048) invalid()
  }

  const started = performance.now()
  const deadline = started + timeoutMs
  const controller = new AbortController()
  const signal = caller ? AbortSignal.any([controller.signal, caller]) : controller.signal
  let fetchProvider: FetchInput['provider']
  const onDispatch = () => { fetchProvider = source }
  function checkTime(): void {
    if (caller?.aborted) throw new SouWenError('cancelled', 'Page reading was cancelled.', { fetchProvider })
    if (signal.aborted || performance.now() >= deadline) {
      controller.abort()
      throw new SouWenError('deadline_exceeded', 'Page reading exceeded the time limit.', { fetchProvider })
    }
  }
  checkTime()
  const initial = readerTarget(source, url)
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
    const response = await Promise.race([readPage(source, initial, signal, checkTime, onDispatch, dnsServers, detailed), aborted])
    checkTime()
    const retrievedAt = new Date().toISOString()
    const normalizedPlainText = detailed && !response.html
    if (normalizedPlainText) response.text = trimPlainText(response.text)
    const article = await Promise.race([
      extract(response, signal, checkTime, htmlExtractor, normalizedPlainText),
      aborted,
    ])
    checkTime()
    const { content, title } = article
    const page: FetchPage = {
      ...paginate(content, start, maxChars), title, url: response.url.href, egress: 'direct', sources: [source],
    }
    checkTime()
    if (!detailed) return page
    const messages: Message[] = []
    if (response.archiveUrl) messages.push({ code: 'archive_snapshot', level: 'info', message: '正文来自历史快照。' })
    const low = response.html ? Array.from(content.trim().slice(0, 400)).length < 200 : page.totalChars < 200
    if (low) messages.push({ code: 'low_quality', level: 'warning', message: '提取的正文较短，请核对原网页。' })
    if (page.nextStart !== null) {
      messages.push({ code: 'more_content', level: 'info', message: '正文还有下一页，请将续读位置作为下一次的 start。' })
    }
    const result: DetailedFetchResult = {
      ...page,
      meta: {
        requestedUrl: url, attempted: [source], cached: false, partial: low, quality: low ? 'low' : 'high',
        format: source === 'jina_reader' ? 'markdown' : article.format, mediaType: response.media, charset: response.charset, retrievedAt,
        author: article.author ?? null, language: article.language ?? null,
        publishedDate: article.publishedDate ?? null, siteName: article.siteName ?? null,
        archived: Boolean(response.archiveUrl), archiveUrl: response.archiveUrl ?? null, archivedAt: response.archivedAt ?? null,
      },
      stats: {
        returnedChars: (page.nextStart ?? page.totalChars) - page.start,
        durationMs: Math.max(0, Math.trunc(performance.now() - started)),
      },
      messages,
    }
    checkTime()
    return result
  } catch (error) {
    checkTime()
    if (error instanceof SouWenError) {
      throw new SouWenError(error.code, error.message, {
        fetchProvider: source, retryAfterSeconds: error.retryAfterSeconds,
      })
    }
    throw new SouWenError('provider_unavailable', 'Unable to read this site. Try again later.', { fetchProvider: source })
  } finally {
    clearTimeout(timer!)
    signal.removeEventListener('abort', onAbort)
  }
}
