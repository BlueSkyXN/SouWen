import {
  InvalidUpstreamError,
  ItemParseError,
  type ApiRequestSpec,
  type ProviderItem,
  type ProviderPage,
  type ProviderQueryInput,
  type SearchProviderDeclaration,
} from '../provider.js'
import type { ApiReply } from '../../types.js'
import { hasMarkup, languageTag, optionalText, plainText, publicationDate } from '../text.js'

/**
 * crossref 适配器：声明 + 请求构造 + 解析 + 投影。
 * 行为对照 `src/souwen/providers/information_sources/crossref/source.py`：
 * 客户端解析阶段丢弃无法解析的单条（ParseError），投影阶段的 DOI/标题校验
 * 失败则整个响应判为 invalid_upstream_response（ValueError）。
 */

const CROSSREF_ORIGIN = 'https://api.crossref.org'
const CROSSREF_MAX_ROWS = 1000
// 对照 Python CrossrefClient 的固定 User-Agent（无 mailto 配置时）。
const USER_AGENT = 'SouWen/1.0'
const DOI_PATTERN = /^10\.\p{Decimal_Number}{4,9}\/[^\p{White_Space}\u001c-\u001f]+$/u

function isPlainObject(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

/** Python 的真值判断（None、空串、0、False、空列表都视为 falsy）。 */
function isFalsy(value: unknown): boolean {
  return (
    value === undefined ||
    value === null ||
    value === false ||
    value === 0 ||
    value === '' ||
    (Array.isArray(value) && value.length === 0) ||
    (isPlainObject(value) && Object.keys(value).length === 0)
  )
}

// Python 遍历空串和空字典得到空序列；显式 null、false 和 0 则不可迭代。
function entries(value: unknown): unknown[] {
  if (Array.isArray(value)) return value
  if (value === undefined || value === '' || (isPlainObject(value) && isFalsy(value))) return []
  throw new ItemParseError('expected an iterable of objects')
}

function parseTitle(value: unknown): string {
  // Python: titles = item.get("title", []); title = titles[0] if titles else ""
  if (isFalsy(value)) return ''
  if (typeof value === 'string') return String.fromCodePoint(value.codePointAt(0)!)
  if (Array.isArray(value)) {
    const first = value[0]
    if (typeof first !== 'string') throw new ItemParseError('title is not a string list')
    return first
  }
  // 解析失败时 Python 仍会在日志参数里取 title[0]，不可索引的标题使整页失败。
  throw new InvalidUpstreamError('crossref title cannot be indexed')
}

function parseAuthors(value: unknown): string[] {
  // Python: for a in item.get("author", []); 名称由 given/family 真值部分拼接。
  const names: string[] = []
  for (const entry of entries(value)) {
    if (!isPlainObject(entry)) throw new ItemParseError('author entry is not an object')
    const parts: string[] = []
    for (const part of [entry['given'], entry['family']]) {
      if (isFalsy(part)) continue
      if (typeof part !== 'string') throw new ItemParseError('author name part is not a string')
      parts.push(part)
    }
    const fullName = parts.join(' ').trim()
    for (const affiliation of entries(entry['affiliation'])) {
      if (!isPlainObject(affiliation)) throw new ItemParseError('affiliation entry is not an object')
      const name = affiliation['name']
      if (fullName && !isFalsy(name) && typeof name !== 'string') {
        throw new ItemParseError('affiliation name is not a string')
      }
    }
    if (fullName !== '') names.push(fullName)
  }
  return names
}

function parseAbstract(value: unknown): string {
  // Python: 仅当 abstract 为字符串才可 replace；缺失视为空串。
  if (value === undefined) return ''
  if (typeof value !== 'string') throw new ItemParseError('abstract is not a string')
  let abstract = value
  for (const tag of ['<jats:p>', '</jats:p>', '<jats:title>', '</jats:title>']) {
    abstract = abstract.replaceAll(tag, '')
  }
  return abstract.trim()
}

function publication(item: Record<string, unknown>): Pick<CrossrefDraft, 'year' | 'publishedDate' | 'legacyYear'> {
  let fallback: Pick<CrossrefDraft, 'year' | 'publishedDate'> | undefined
  for (const key of ['published-print', 'published-online', 'published', 'issued', 'created']) {
    const holder = item[key]
    if (holder == null) continue
    if (!isPlainObject(holder)) throw new ItemParseError(`${key} is not an object`)
    const parts = holder['date-parts']
    if (isFalsy(parts)) continue
    if (!Array.isArray(parts) && typeof parts !== 'string') throw new ItemParseError('invalid date-parts')
    const first = parts[0]
    if (isFalsy(first)) continue
    if (!Array.isArray(first) && typeof first !== 'string') throw new ItemParseError('invalid date')
    // Python int(part) 首项失败则年份为空，后续月、日的转换不影响年份。
    const date: number[] = []
    for (const part of first.slice(0, 3)) {
      if (typeof part === 'boolean') date.push(Number(part))
      else if (typeof part === 'number' && Number.isFinite(part)) date.push(Math.trunc(part) || 0)
      else if (typeof part === 'string' && /^[+-]?\d(?:_?\d)*$/.test(part.trim())) {
        date.push(Number(part.replaceAll('_', '')) || 0)
      } else break
    }
    if (!date.length) continue
    if (key === 'created') return fallback ?? { year: null, publishedDate: null, legacyYear: date[0] }
    const raw = date.map((part, index) => String(part).padStart(index ? 2 : 4, '0')).join('-')
    const candidate = { year: date[0]!, publishedDate: publicationDate(raw) }
    if (candidate.publishedDate !== null) return candidate
    fallback ??= candidate
  }
  return fallback ?? { year: null, publishedDate: null }
}

function parseDoiField(value: unknown): string | null {
  // Python: doi = item.get("DOI")；非字符串在 PaperResult(str|None) 处丢弃该条。
  if (value === undefined || value === null) return null
  if (typeof value !== 'string') throw new ItemParseError('DOI is not a string')
  return value
}

function parseJournal(value: unknown): string | null {
  // Python: (item.get("container-title") or [None])[0]；非字符串在模型层丢弃该条。
  if (isFalsy(value)) return null
  if (!Array.isArray(value) && typeof value !== 'string') throw new ItemParseError('journal is malformed')
  const first = value[0]
  if (first !== null && typeof first !== 'string') throw new ItemParseError('journal is not a string')
  return first
}

function parseCitationCount(value: unknown): number | null {
  // Python: citation_count=item.get("is-referenced-by-count")；非整数在模型层丢弃该条。
  if (value === undefined || value === null) return null
  if (typeof value === 'boolean') return Number(value)
  if (typeof value === 'number' && Number.isInteger(value)) return value
  if (typeof value === 'string' && /^[+-]?\d(?:_?\d)*(?:\.0+)?$/.test(value.trim())) {
    return Number(value.replaceAll('_', ''))
  }
  throw new ItemParseError('citation count is not an integer')
}

function validateLinks(value: unknown): void {
  // Python: for link in item.get("link", [])；仅校验是否影响单条丢弃。
  for (const link of entries(value)) {
    if (!isPlainObject(link)) throw new ItemParseError('link entry is not an object')
    if (link['content-type'] === 'application/pdf') {
      const url = link['URL']
      if (url !== undefined && url !== null && typeof url !== 'string') {
        throw new ItemParseError('pdf url is not a string')
      }
      break
    }
  }
}

interface CrossrefDraft {
  title: string
  doi: string | null
  snippet: string
  authors: string[]
  year: number | null
  legacyYear?: number
  citationCount: number | null
  resourceType: unknown
  journal: string | null
  publisher: string | null
  language: string | null
  publishedDate: string | null
}

/** Python CrossrefClient._parse_item 的镜像；失败返回 null 表示丢弃该条。 */
function parseItem(raw: unknown): CrossrefDraft | null {
  // Python 的 ParseError 处理也要调用 item.get，非对象会使整个响应失败。
  if (!isPlainObject(raw)) throw new InvalidUpstreamError('crossref item is not an object')
  try {
    const title = parseTitle(raw['title'])
    const journal = parseJournal(raw['container-title'])
    validateLinks(raw['link'])
    return {
      title: title.trim(),
      doi: parseDoiField(raw['DOI']),
      snippet: parseAbstract(raw['abstract']),
      authors: parseAuthors(raw['author']),
      ...publication(raw),
      journal,
      publisher: optionalText(raw.publisher, 512),
      language: languageTag(raw.language),
      citationCount: parseCitationCount(raw['is-referenced-by-count']),
      resourceType: raw['type'],
    }
  } catch (error) {
    if (error instanceof ItemParseError) return null
    throw error
  }
}

/** Pydantic 字符串上限按 Unicode 码点计算，长字段超过上限后直接停止计数。 */
function exceeds(value: string, max: number): boolean {
  if (value.length <= max) return false
  for (const _ of value) if (--max < 0) return true
  return false
}

/** 通过 PaperResult 解析的条目仍须符合 SearchItem、SearchIdentifier 和 SearchAttributes。 */
function project(draft: CrossrefDraft, rank: number): ProviderItem {
  const { doi, year, citationCount, resourceType } = draft
  if (doi === null || exceeds(doi, 512) || !DOI_PATTERN.test(doi) || hasMarkup(doi)) {
    throw new InvalidUpstreamError('crossref item has no usable DOI')
  }
  const id = `doi:${doi.toLowerCase()}`
  if (exceeds(id, 512) || exceeds(draft.title, 2048) || exceeds(draft.snippet, 20_000)) {
    throw new InvalidUpstreamError('crossref item exceeds field limits')
  }
  if (
    (year !== null && (year < 0 || year > 9999)) ||
    (draft.legacyYear !== undefined && (draft.legacyYear < 0 || draft.legacyYear > 9999)) ||
    (citationCount !== null && citationCount < 0) ||
    (resourceType != null && (typeof resourceType !== 'string' || !resourceType || exceeds(resourceType, 64))) ||
    new Set(draft.authors).size !== draft.authors.length
  ) {
    throw new InvalidUpstreamError('invalid crossref attributes')
  }

  const title = plainText(draft.title)
  if (!title) throw new InvalidUpstreamError('crossref item has a blank title')
  const authors = draft.authors.map(plainText).filter(Boolean)
  if (new Set(authors).size !== authors.length) {
    throw new InvalidUpstreamError('duplicate crossref author names')
  }
  return {
    id,
    title,
    url: `https://doi.org/${doi}`,
    snippet: plainText(draft.snippet),
    rank,
    provider: 'crossref',
    identifiers: [{ scheme: 'doi', value: doi }],
    authors,
    year,
    legacyYear: draft.legacyYear,
    metadata: {
      citationCount, resourceType: resourceType ?? null, language: draft.language,
      journal: draft.journal, publisher: draft.publisher, publishedDate: draft.publishedDate,
    },
  }
}

/** Python CrossrefClient.search/_project 的镜像。 */
function parseReply(reply: ApiReply, limit: number): ProviderPage {
  let data: unknown
  try {
    data = JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(reply.body)) as unknown
  } catch {
    throw new InvalidUpstreamError('crossref returned a body that is not JSON')
  }
  if (!isPlainObject(data)) throw new InvalidUpstreamError('crossref returned a non-object JSON body')
  const message: unknown = data['message'] === undefined ? {} : data['message']
  if (!isPlainObject(message)) throw new InvalidUpstreamError('crossref message is not an object')

  const total = normalizeTotal(message['total-results'])
  const rawItems = message['items']
  // 与 Python 一致，缺字段、空串和空字典不会产生任何迭代项。
  if (rawItems === undefined || rawItems === '' || (isPlainObject(rawItems) && isFalsy(rawItems))) {
    return { items: [], total, totalRelation: null }
  }
  if (!Array.isArray(rawItems)) {
    throw new InvalidUpstreamError('crossref items is not a list')
  }
  const items: ProviderItem[] = []
  for (const raw of rawItems) {
    const draft = parseItem(raw)
    if (draft === null) continue
    if (items.length >= limit || (total !== null && items.length >= total)) {
      throw new InvalidUpstreamError('crossref returned more items than declared or requested')
    }
    items.push(project(draft, items.length + 1))
  }
  return { items, total, totalRelation: null, droppedRecords: rawItems.length - items.length }
}

/** Python reported_count 的 JSON 通道语义：仅接受非负整数，其余视为未知。 */
function normalizeTotal(value: unknown): number | null {
  return typeof value === 'number' && Number.isInteger(value) && value >= 0 ? value : null
}

export const crossrefProvider: SearchProviderDeclaration = {
  id: 'crossref',
  domains: ['paper'],
  // census paper 默认顺序（huggingface 之后）在 TS 已实现集合中的第 1 位。
  defaultPriority: 1,
  optInOnly: false,
  reportsTotals: true,
  buildRequest({ query, limit }: ProviderQueryInput): ApiRequestSpec {
    // Python: query、rows=min(rows, 1000)、offset=0；无 mailto 配置时不附加。
    const params = new URLSearchParams()
    params.set('query', query)
    params.set('rows', String(Math.min(limit, CROSSREF_MAX_ROWS)))
    params.set('offset', '0')
    return {
      url: `${CROSSREF_ORIGIN}/works?${params.toString()}`,
      headers: { 'user-agent': USER_AGENT },
      mediaType: 'json',
    }
  },
  parseReply(reply: ApiReply, limit: number): ProviderPage {
    return parseReply(reply, limit)
  },
}
