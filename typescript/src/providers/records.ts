import { createHash } from 'node:crypto'
import type { ApiReply, SourceId } from '../types.js'
import { InvalidUpstreamError, isRecord, reportedCount, requireRecord,
  type ApiRequestSpec, type ProviderItem, type ProviderPage } from './provider.js'
import { plainText, publicationDate, truncate } from './text.js'

export type Row = Record<string, unknown>

export function invalid(): never {
  throw new InvalidUpstreamError('Invalid search response')
}

export function get(url: string, params: Record<string, string | number>, mediaType: ApiRequestSpec['mediaType'] = 'json'): ApiRequestSpec {
  const target = new URL(url)
  for (const [name, value] of Object.entries(params)) target.searchParams.set(name, String(value))
  return { url: target.href, mediaType, headers: {} }
}

export function post(url: string, body: Row): ApiRequestSpec {
  return { url, method: 'POST', body: JSON.stringify(body), mediaType: 'json',
    headers: { 'content-type': 'application/json', accept: 'application/json' } }
}

export function decode(reply: ApiReply): string {
  try { return new TextDecoder('utf-8', { fatal: true }).decode(reply.body) }
  catch { return invalid() }
}

export function json(reply: ApiReply): unknown {
  try { return JSON.parse(decode(reply)) }
  catch { return invalid() }
}

export function obj(value: unknown): Row { return isRecord(value) ? value : {} }
export function list(value: unknown): unknown[] { return Array.isArray(value) ? value : value == null ? [] : [value] }
export function str(value: unknown): string { return typeof value === 'string' ? value.trim() : '' }
export function first(value: unknown): string { return str(list(value)[0]) }
export function strings(value: unknown): string[] { return list(value).map(str).filter(Boolean) }

export function names(value: unknown, field = 'name'): string[] {
  return list(value).map(item => str(obj(item)[field]) || str(item)).filter(Boolean)
}

export function id(value: unknown, pattern = /^[a-z0-9_.:-]+$/i): string {
  const key = typeof value === 'number' && Number.isSafeInteger(value) ? String(value) : str(value)
  if (!key || key.length > 500 || key === '.' || key === '..' || !pattern.test(key)) invalid()
  return key
}

export function doi(value: unknown): string {
  const key = str(value).replace(/^(?:doi:\s*|https?:\/\/(?:dx\.)?doi\.org\/)/i, '')
  return key.length <= 500 && /^10\.\d{4,9}\/[^\s\\<>\x00-\x1f\x7f]+$/u.test(key) ? key : ''
}

export function digits(value: unknown): number | null {
  const n = typeof value === 'string' && /^\d+$/.test(value) ? Number(value) : value
  return Number.isSafeInteger(n) ? reportedCount(n) : null
}

export function year(value: unknown): number | null {
  const n = digits(list(value)[0])
  return n && n <= 9999 ? n : null
}

export function date(value: unknown): string | null {
  return publicationDate(str(value).split('T')[0])
}

export function link(value: unknown, hosts?: readonly string[]): string {
  const raw = str(value)
  if (!raw || raw.length > 4096 || /[\x00-\x20\\]/u.test(raw)) invalid()
  let url: URL
  try { url = new URL(raw) } catch { return invalid() }
  if (!['https:', 'http:'].includes(url.protocol) || url.username || url.password ||
      (hosts && (url.protocol !== 'https:' || url.port || !hosts.includes(url.hostname)))) invalid()
  return raw
}

export function identifier(scheme: string, value: string) { return { scheme, value } }

interface Fields {
  title: unknown
  url: string
  snippet?: unknown
  authors?: string[]
  year?: unknown
  doi?: unknown
  scheme?: string
  identifiers?: ProviderItem['identifiers']
  metadata?: ProviderItem['metadata']
}

/** 统一清理公开字段。来源只传投影后的字段，不将上游对象交给调用者。 */
export function hit(provider: SourceId, key: string, data: Fields): ProviderItem {
  const title = plainText(str(data.title))
  if (!title || !key || key.length > 500 || title.length > 4096) invalid()
  const identifiers = data.identifiers ?? [identifier(data.scheme ?? provider, key)]
  const recordDoi = doi(data.doi)
  if (recordDoi) identifiers.push(identifier('doi', recordDoi))
  const metadata = data.metadata ?? {}
  const published = metadata.publishedDate
  const y = year(data.year) ?? year(published?.slice(0, 4))
  if (published && y !== Number(published.slice(0, 4))) metadata.publishedDate = null
  return {
    provider, id: provider + ':' + key, rank: null, title: truncate(title, 2048),
    url: link(data.url), snippet: truncate(plainText(str(data.snippet)), 20_000),
    identifiers, authors: [...new Set((data.authors ?? []).map(plainText).filter(Boolean))], year: y, metadata,
  }
}

export function webHit(provider: SourceId, title: unknown, url: string, snippet?: unknown): ProviderItem {
  const target = new URL(link(url))
  target.hash = ''
  const key = createHash('sha256').update(target.href).digest('hex')
  return hit(provider, key, { title, url: target.href, snippet })
}

/** 缺列表或整页损坏应报告来源失败。单条损坏时保留其余结果和丢弃数。 */
export function page<T extends object>(rows: T[], limit: number, project: (row: T) => ProviderItem,
  count?: unknown, relation?: ProviderPage['totalRelation']): ProviderPage
export function page(rows: unknown, limit: number, project: (row: Row) => ProviderItem,
  count?: unknown, relation?: ProviderPage['totalRelation']): ProviderPage
export function page(rows: unknown, limit: number, project: (row: Row) => ProviderItem,
  count?: unknown, relation: ProviderPage['totalRelation'] = null): ProviderPage {
  if (!Array.isArray(rows) || rows.length > 2_000) invalid()
  const items: ProviderItem[] = []
  let droppedRecords = 0
  for (const row of rows) {
    if (items.length >= limit) break
    try {
      const item = project(requireRecord(row))
      item.rank = items.length + 1
      items.push(item)
    } catch (error) {
      if (!(error instanceof InvalidUpstreamError)) throw error
      droppedRecords++
    }
  }
  const total = typeof count === 'number' ? digits(count) : null
  if ((rows.length && !items.length) || (total !== null && total < items.length)) invalid()
  return { items, total, totalRelation: total === null ? null : relation, droppedRecords }
}
