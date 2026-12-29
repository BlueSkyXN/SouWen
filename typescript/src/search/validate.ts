import { SouWenError } from '../errors.js'
import { FILTERS, hasInvalidOption } from '../options.js'
import { defaultSearchOrder, getSearchProvider, SEARCH_SOURCE_IDS } from '../providers/index.js'
import type { Domain, SearchFilters, SearchMatch, SearchPlan, SourceId } from '../types.js'

/** 输入校验与归一化，对照 Python `SearchRequest` 的字段约束。 */

export const DOMAIN_IDS: readonly Domain[] = ['paper', 'code']

export const QUERY_MAX_CODE_POINTS = 4096
export const LIMIT_MIN = 1
export const LIMIT_MAX = 100
export const DEFAULT_LIMIT = 8

export interface NormalizedSearchInput extends SearchFilters {
  match: SearchMatch
  query: string
  domain: Domain
  limit: number
  /** null 表示按领域默认顺序。 */
  providers: readonly SourceId[] | null
  signal: AbortSignal | undefined
  detailed: boolean
}

function normalizeFilters(raw: Record<string, unknown>): SearchFilters {
  const keys = FILTERS.filter(key => raw[key] !== undefined)
  if (!keys.length) return {}
  const { language, yearFrom, yearTo, openAccess, resourceType } = raw
  if (language !== undefined && (typeof language !== 'string' || !/^[a-zA-Z]{2}$/.test(language))) {
    throw invalidRequest('language must be a two-letter code')
  }
  for (const year of [yearFrom, yearTo]) {
    if (year !== undefined && (typeof year !== 'number' || !Number.isInteger(year) || year < 1 || year > 9999)) {
      throw invalidRequest('year must be an integer between 1 and 9999')
    }
  }
  if (typeof yearFrom === 'number' && typeof yearTo === 'number' && yearFrom > yearTo) {
    throw invalidRequest('yearFrom must not exceed yearTo')
  }
  if (openAccess !== undefined && typeof openAccess !== 'boolean') throw invalidRequest('openAccess must be boolean')
  if (resourceType !== undefined && (typeof resourceType !== 'string' || !/^[a-z][a-z0-9_-]{0,63}$/.test(resourceType))) {
    throw invalidRequest('invalid resource type')
  }
  return {
    language: language?.toLowerCase(), yearFrom: yearFrom as number | undefined,
    yearTo: yearTo as number | undefined, openAccess, resourceType,
  }
}

function invalidRequest(message: string): SouWenError {
  return new SouWenError('invalid_request', message)
}

function unsupportedCapability(message: string): SouWenError {
  return new SouWenError('unsupported_capability', message)
}

export function normalizeSearchInput(input: unknown): NormalizedSearchInput {
  if (input === null || typeof input !== 'object' || Array.isArray(input)) {
    throw invalidRequest('search input must be an object')
  }
  const raw = input as Record<string, unknown>
  if (raw.detailed !== undefined && typeof raw.detailed !== 'boolean') {
    throw invalidRequest('detailed must be boolean')
  }
  const detailed = raw.detailed === true
  if (hasInvalidOption('search', raw, detailed)) throw invalidRequest('unknown search option')

  // 详细模式可从点名源推断领域。没有实现通用网页搜索时不能替调用者改为论文搜索。
  let domain = raw['domain']
  const match = raw.match === undefined ? 'text' : raw.match
  if (match === 'arxiv') throw unsupportedCapability('arXiv is not implemented by this build')
  if (match !== 'text' && match !== 'doi' && match !== 'rfc') throw invalidRequest('unknown match mode')
  if (domain === undefined && match !== 'text') domain = 'paper'
  if (detailed && domain === undefined && Array.isArray(raw.providers) && typeof raw.providers[0] === 'string') {
    domain = getSearchProvider(raw.providers[0])?.domains[0]
    if (!domain) throw unsupportedCapability('source is not implemented by this build')
  }
  if (typeof domain !== 'string') {
    throw invalidRequest('domain is required and must be a string')
  }
  if (!DOMAIN_IDS.includes(domain as Domain)) {
    throw unsupportedCapability('domain is not implemented by this build')
  }
  const normalizedDomain = domain as Domain

  // query 先检查原始长度，再去除首尾空白；空白文本拒绝。
  const queryRaw = raw['query']
  if (typeof queryRaw !== 'string') {
    throw invalidRequest('query is required and must be a string')
  }
  if (Array.from(queryRaw).length > QUERY_MAX_CODE_POINTS) {
    throw invalidRequest(`query must be at most ${QUERY_MAX_CODE_POINTS} code points`)
  }
  let query = queryRaw.trim()
  if (query === '') {
    throw invalidRequest('query must not be blank')
  }
  if (match === 'rfc') {
    const value = /^(?:rfc[ -]?)?([0-9]{1,6})$/i.exec(query)
    if (!value || !Number(value[1])) throw invalidRequest('expected a single RFC number')
    query = 'rfc' + Number(value[1])
  }
  if (match === 'doi') {
    // 只解码解析器链接的路径。裸 DOI 中的百分号和分隔符保留原义。
    const link = /^https?:\/\/(?:dx\.)?doi\.org\/([^?#]*)/i.exec(query)
    try {
      query = link ? decodeURIComponent(link[1]!) : query.replace(/^doi:\s*/i, '')
    } catch {
      throw invalidRequest('invalid percent encoding in DOI link')
    }
    if (!/^10\.[0-9]{4,9}\/[^\s\\\x00-\x1f\x7f]+$/.test(query)
      || Array.from(query).length > 500 || query.split('/').some(s => !s || s === '.' || s === '..')) {
      throw invalidRequest('expected a single DOI')
    }
  }

  // limit：1–100 的整数，默认 8。
  let limit = DEFAULT_LIMIT
  const limitRaw = raw['limit']
  if (limitRaw !== undefined) {
    if (typeof limitRaw !== 'number' || !Number.isInteger(limitRaw)) {
      throw invalidRequest('limit must be an integer')
    }
    const max = detailed ? 50 : LIMIT_MAX
    if (limitRaw < LIMIT_MIN || limitRaw > max) {
      throw invalidRequest(`limit must be between ${LIMIT_MIN} and ${max}`)
    }
    limit = limitRaw
  }

  // providers：非空、无重复；未实现的来源整体拒绝，在出网前完成。
  let providers: readonly SourceId[] | null = null
  const providersRaw = raw['providers']
  if (providersRaw !== undefined) {
    if (!Array.isArray(providersRaw)) {
      throw invalidRequest('providers must be an array')
    }
    if (providersRaw.length === 0) {
      throw invalidRequest('providers must not be empty')
    }
    for (const provider of providersRaw) {
      if (typeof provider !== 'string') {
        throw invalidRequest('providers must contain source ids')
      }
    }
    if (new Set(providersRaw).size !== providersRaw.length) {
      throw invalidRequest('providers must not contain duplicate ids')
    }
    providers = [...providersRaw] as SourceId[]
  }

  const signal = raw['signal']
  if (signal !== undefined && !(signal instanceof AbortSignal)) {
    throw invalidRequest('signal must be an AbortSignal')
  }

  const filters = normalizeFilters(raw)
  if ((match !== 'text' && domain !== 'paper') ||
      (Object.keys(filters).length && (domain !== 'paper' || match !== 'text'))) {
    throw invalidRequest('filters require paper text search')
  }
  return { query, domain: normalizedDomain, match, limit, providers, signal, detailed, ...filters }
}

/** 预览和执行都按同一声明选源，点名时一个条件不支持就拒绝整条查询。 */
export function resolveSearch(input: NormalizedSearchInput) {
  const { domain, match, limit, providers } = input
  const keys = FILTERS.filter(key => input[key] !== undefined)
  const filters = Object.fromEntries(keys.map(key => [key, input[key]]))
  const excluded: SearchPlan['excluded'] = {}
  const defaults = defaultSearchOrder(domain)
  const candidates = providers ? providers.map(id => {
    const source = getSearchProvider(id)
    if (!source) throw unsupportedCapability('source is not implemented by this build')
    if (!source.domains.includes(domain)) throw invalidRequest('source does not serve the requested domain')
    return source
  }) : defaults.concat(SEARCH_SOURCE_IDS.map(id => getSearchProvider(id)!)
    .filter(source => source.optInOnly && source.domains.includes(domain)
      && !defaults.some(item => item.id === source.id)))
  const selections = candidates.filter(source => {
    const { id } = source
    if (match !== 'text' && !source.searchMatches?.includes(match)) excluded[id] = 'unsupported_match'
    else if (!keys.every(k => source.searchFilters?.includes(k))) excluded[id] = 'unsupported_filter'
    else if (!providers && source.optInOnly && match === 'text') excluded[id] = 'not_default'
    else return true
    if (providers) throw invalidRequest('source cannot satisfy the requested conditions')
    return false
  })
  const plan: SearchPlan = { domain, match, limit, filters, eligible: selections.map(s => s.id), excluded }
  return { plan, selections }
}
