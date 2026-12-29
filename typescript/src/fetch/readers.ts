import { SouWenError } from '../errors.js'
import { arxivId } from '../providers/arxiv/source.js'
import { isRecord } from '../providers/provider.js'
import type { FetchProvider } from '../types.js'
import { download } from './request.js'
import { publicUrl, resolveTarget } from './target.js'

export const readers = ['arxiv_fulltext', 'jina_reader', 'wayback'] as const

type ResponsePage = Awaited<ReturnType<typeof download>>
type ReadResult = ResponsePage & {
  readerTitle?: string
  archiveUrl?: string
  archivedAt?: string
}

function invalid(): never {
  throw new SouWenError('invalid_upstream_response', 'The reader did not return the requested document.')
}

function object(text: string) {
  let result: unknown
  try { result = JSON.parse(text) } catch { invalid() }
  return isRecord(result) ? result : invalid()
}

function snapshotTime(stamp: unknown): string {
  if (typeof stamp !== 'string' || !/^\d{14}$/.test(stamp)) invalid()
  const iso = stamp.replace(/^(\d{4})(..)(..)(..)(..)(..)$/, '$1-$2-$3T$4:$5:$6.000Z')
  if (!Number.isFinite(Date.parse(iso)) || new Date(iso).toISOString() !== iso) invalid()
  return iso
}

export function readerTarget(provider: FetchProvider, value: string): URL {
  if (provider !== 'arxiv_fulltext') return publicUrl(value)
  // 在 URL 规范化丢弃片段、默认端口和点路径之前检查原始论文地址。
  const key = /^https:\/\/arxiv\.org\/(?:abs|html)\/(.+)$/.exec(value)?.[1]
  if (!key || !arxivId.test(key)) {
    throw new SouWenError('policy_blocked', 'Use an HTTPS arXiv abstract or HTML article URL.')
  }
  return publicUrl('https://arxiv.org/html/' + key)
}

/** 只有显式指定服务才发送目标 URL。每次实际连接仍使用同一个逐跳解析和绑定逻辑。 */
export async function readPage(
  provider: FetchProvider, target: URL, signal: AbortSignal, checkTime: () => void,
  onDispatch: () => void, dns: readonly string[] | undefined, detailed: boolean,
): Promise<ReadResult> {
  const read = (url: URL, mode: 'page' | 'json' | 'jina' | 'fixed' = 'fixed') =>
    download(url, signal, checkTime, onDispatch, dns, detailed, mode)
  if (provider === 'builtin-fetch') return read(target, 'page')
  if (provider === 'arxiv_fulltext') {
    const page = await read(target)
    if (!page.html) invalid()
    return page
  }

  // 第三方会看到完整目标（含查询串），必须先检查目标自己的全部解析结果。
  await resolveTarget(target, signal, dns)
  checkTime()
  if (provider === 'jina_reader') {
    const response = await read(publicUrl('https://r.jina.ai/' + target.href), 'jina')
    if (response.media !== 'application/json') return { ...response, url: target }
    const root = object(response.text)
    const data = isRecord(root.data) ? root.data : root
    if ((root.code !== undefined && root.code !== 200) || typeof data.content !== 'string' ||
        /[\x00-\x08\x0b\x0e-\x1f]/.test(data.content) ||
        (typeof data.title === 'string' && /[\x00-\x1f]/.test(data.title))) invalid()
    const final = data.url === undefined ? target : typeof data.url === 'string' ? publicUrl(data.url) : invalid()
    if (final.hostname !== target.hostname) await resolveTarget(final, signal, dns)
    checkTime()
    return { ...response, url: final, text: data.content, media: 'text/markdown',
      readerTitle: typeof data.title === 'string' ? data.title.trim().slice(0, 2048) : undefined }
  }

  // 只查询已有快照。忽略上游提供的下载链接，由验证过的时间戳和原目标构造读取地址。
  const metadata = publicUrl('https://archive.org/wayback/available')
  metadata.searchParams.set('url', target.href)
  const available = await read(metadata, 'json')
  const snapshots = object(available.text).archived_snapshots
  if (!isRecord(snapshots)) invalid()
  const closest = snapshots.closest
  if (!isRecord(closest) || closest.available !== true || String(closest.status) !== '200') {
    throw new SouWenError('provider_unavailable', 'No readable archive snapshot was found.')
  }
  const stamp = closest.timestamp
  const archivedAt = snapshotTime(stamp)
  const prefix = 'https://web.archive.org/web/' + stamp
  const archiveUrl = prefix + '/' + target.href
  const snapshot = await read(publicUrl(prefix + 'id_/' + target.href))
  return { ...snapshot, url: target, archiveUrl, archivedAt }
}
