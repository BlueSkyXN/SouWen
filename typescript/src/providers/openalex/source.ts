import {
  InvalidUpstreamError,
  isRecord,
  jsonObject,
  reportedCount,
  requireRecord,
  type ProviderItem,
  type SearchProviderDeclaration,
} from '../provider.js'
import { doiFromLink, doiUrl, hasMarkup, languageTag, optionalText, plainText, publicationDate, truncate } from '../text.js'

const MAX_PAGE = 200

function text(value: unknown, max?: number): string {
  if (typeof value !== 'string') throw new InvalidUpstreamError('expected OpenAlex text')
  const result = value.trim()
  if (max !== undefined && truncate(result, max) !== result) {
    throw new InvalidUpstreamError('OpenAlex field exceeds limit')
  }
  return result
}

function integer(value: unknown, max?: number): number | null {
  // PaperResult 会先将布尔值、整数字符串等转成整数，再校验取值范围。
  if (value == null) return null
  if (typeof value === 'boolean') value = Number(value)
  if (typeof value === 'string' && /^[+-]?\d(?:_?\d)*(?:\.0+)?$/.test(value.trim())) {
    value = Number(value.replaceAll('_', ''))
  }
  if (typeof value !== 'number' || !Number.isInteger(value) || value < 0 || (max !== undefined && value > max)) {
    throw new InvalidUpstreamError('invalid OpenAlex integer')
  }
  return value
}

function doiValue(raw: unknown): string | null {
  if (!raw) return null
  const value = text(raw)
  if (!value) return null
  let doi: string
  try {
    doi = doiFromLink(value) ?? value
  } catch {
    throw new InvalidUpstreamError('invalid OpenAlex DOI link')
  }
  // OpenAlex 的 Python 桥只要求注册者编号为数字，长度约束与 Crossref 不同。
  if (!/^10\.\p{Decimal_Number}+\/[^\p{White_Space}\u001c-\u001f]+$/u.test(doi) || hasMarkup(doi)) {
    throw new InvalidUpstreamError('invalid OpenAlex DOI')
  }
  return text(doi, 512)
}

function sourceUrl(value: unknown = ''): string | null {
  const url = text(value, 512)
  if (!url) return null
  let parsed: URL
  try {
    parsed = new URL(url)
  } catch {
    throw new InvalidUpstreamError('invalid OpenAlex URL')
  }
  // URL 也会进入标识符，不能等到最终链接投影才检查凭据。
  if (
    parsed.protocol !== 'https:' || parsed.hostname !== 'openalex.org' ||
    !parsed.pathname.startsWith('/W') || parsed.username || parsed.password || hasMarkup(url)
  ) {
    throw new InvalidUpstreamError('invalid OpenAlex identifier')
  }
  return url
}

function authors(value: unknown = []): string[] {
  if (!Array.isArray(value)) throw new InvalidUpstreamError('invalid OpenAlex authorships')
  const names = new Set<string>()
  for (const entry of value) {
    const { author, institutions = [] } = requireRecord(entry)
    if (!Array.isArray(institutions)) throw new InvalidUpstreamError('invalid OpenAlex institutions')
    for (const institution of institutions) {
      const display = requireRecord(institution).display_name
      if (display) text(display)
    }
    const name = plainText(text(requireRecord(author).display_name))
    if (!name) throw new InvalidUpstreamError('missing OpenAlex author name')
    names.add(name)
  }
  return [...names]
}

function abstract(value: unknown): string {
  if (!value) return ''
  // 倒排位置可能稀疏、重复，按位置稳定排序，不按最大位置分配数组。
  const words: { position: number, word: string }[] = []
  let length = 0
  for (const [word, positions] of Object.entries(requireRecord(value))) {
    if (!Array.isArray(positions)) throw new InvalidUpstreamError('invalid OpenAlex abstract index')
    for (const position of positions) {
      if (typeof position !== 'number' || !Number.isInteger(position)) {
        throw new InvalidUpstreamError('invalid OpenAlex abstract position')
      }
      // 单个长词可以被重复引用很多次。拼接前按每码点最多两个 UTF-16 码元限制展开量。
      length += word.length + 1
      if (length > 40_001) throw new InvalidUpstreamError('OpenAlex abstract exceeds limit')
      words.push({ position, word })
    }
  }
  words.sort((a, b) => a.position - b.position)
  return plainText(text(words.map(({ word }) => word).join(' '), 20_000))
}

/** 与 Python PaperResult 校验同一组字段，仅映射可公开的属性。 */
function metadata(work: Record<string, unknown>): ProviderItem['metadata'] {
  if (work.type != null) text(work.type, 64)
  const citationCount = integer(work.cited_by_count)
  const access = work.open_access == null ? undefined : requireRecord(work.open_access).is_oa
  const pdf = requireRecord(work.best_oa_location || {}).pdf_url
  if (pdf != null) text(pdf)
  const source = requireRecord(work.primary_location || {}).source
  const journal = requireRecord(source || {}).display_name
  if (journal) text(journal)
  const { concepts = [] } = work
  if (!Array.isArray(concepts)) throw new InvalidUpstreamError('invalid OpenAlex concepts')
  for (const concept of concepts.slice(0, 5)) requireRecord(concept)
  return {
    citationCount, openAccess: typeof access === 'boolean' ? access : null,
    journal: optionalText(journal, 512), resourceType: optionalText(work.type, 64),
    language: languageTag(work.language),
    publishedDate: publicationDate(work.publication_date),
  }
}

function project(row: unknown, index: number): ProviderItem {
  const work = requireRecord(row)
  const attributes = metadata(work)
  const year = integer(work.publication_year, 9999)
  if (attributes?.publishedDate && year !== null && Number(attributes.publishedDate.slice(0, 4)) !== year) {
    attributes.publishedDate = null
  }
  const title = plainText(text(work.display_name === undefined ? work.title : work.display_name, 2048))
  const doi = doiValue(work.doi)
  const url = sourceUrl(work.id)
  if (!title || (!doi && !url)) throw new InvalidUpstreamError('missing OpenAlex title or identifier')
  const identifiers: ProviderItem['identifiers'] = []
  if (doi) identifiers.push({ scheme: 'doi', value: doi })
  if (url) identifiers.push({ scheme: 'openalex', value: url })
  return {
    id: text(doi ? `doi:${doi.toLowerCase()}` : `openalex:${url}`, 512),
    title,
    url: doi ? doiUrl(doi) : url,
    snippet: abstract(work.abstract_inverted_index),
    rank: index + 1,
    provider: 'openalex',
    identifiers,
    authors: authors(work.authorships),
    year: year ?? (attributes?.publishedDate ? Number(attributes.publishedDate.slice(0, 4)) : null),
    metadata: attributes,
  }
}

export const openalexProvider: SearchProviderDeclaration = {
  id: 'openalex',
  searchMatches: ['doi'],
  domains: ['paper'],
  defaultPriority: 2,
  optInOnly: false,
  reportsTotals: true,
  searchFilters: ['language', 'yearFrom', 'yearTo', 'openAccess', 'resourceType'],
  buildRequest({ query, limit, match, language, yearFrom, yearTo, openAccess, resourceType }) {
    if (match === 'doi') {
      const id = query.split('/').map(encodeURIComponent).join('/')
      return { url: `https://api.openalex.org/works/https://doi.org/${id}`, headers: {}, mediaType: 'json' }
    }
    const params = new URLSearchParams({ search: query, page: '1', per_page: String(Math.min(limit, MAX_PAGE)) })
    const filters = []
    if (yearFrom !== undefined) filters.push('from_publication_date:' + String(yearFrom).padStart(4, '0') + '-01-01')
    if (yearTo !== undefined) filters.push('to_publication_date:' + String(yearTo).padStart(4, '0') + '-12-31')
    if (language) filters.push('language:' + language)
    if (openAccess !== undefined) filters.push('is_oa:' + String(openAccess))
    if (resourceType) filters.push('type:' + resourceType)
    if (filters.length) params.set('filter', filters.join(','))
    return { url: `https://api.openalex.org/works?${params}`, headers: {}, mediaType: 'json' }
  },
  parseReply(reply, _limit, _query, match) {
    if (match === 'doi') return { items: [project(jsonObject(reply), 0)], total: null, totalRelation: null }
    const { results, meta = {} } = jsonObject(reply)
    const total = reportedCount(requireRecord(meta).count)
    if (!Array.isArray(results) || results.length > MAX_PAGE || (total !== null && total < results.length)) {
      throw new InvalidUpstreamError('invalid OpenAlex response')
    }
    return { items: results.map(project), total, totalRelation: null }
  },
}
