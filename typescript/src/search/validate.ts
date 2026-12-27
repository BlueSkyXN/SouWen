import { SouWenError } from '../errors.js'
import { getSearchProvider } from '../providers/index.js'
import type { Domain, SearchFilters, SourceId } from '../types.js'

/** 输入校验与归一化，对照 Python `SearchRequest` 的字段约束。 */

export const DOMAIN_IDS: readonly Domain[] = ['paper', 'code']

export const QUERY_MAX_CODE_POINTS = 4096
export const LIMIT_MIN = 1
export const LIMIT_MAX = 100
export const DEFAULT_LIMIT = 8

export interface NormalizedSearchInput extends SearchFilters {
  query: string
  domain: Domain
  limit: number
  /** null 表示按领域默认顺序。 */
  providers: readonly SourceId[] | null
  signal: AbortSignal | undefined
  detailed: boolean
}

const FILTERS = ['language', 'yearFrom', 'yearTo', 'openAccess', 'resourceType'] as const
const INPUT_KEYS = new Set(['query', 'providers', 'domain', 'limit', 'signal', 'detailed', ...FILTERS])

function normalizeFilters(raw: Record<string, unknown>, providers: readonly SourceId[] | null): SearchFilters {
  const keys = FILTERS.filter(key => raw[key] !== undefined)
  if (!keys.length) return {}
  if (!providers || providers.some(id => !keys.every(key => getSearchProvider(id)?.searchFilters?.includes(key)))) {
    throw invalidRequest('Explicit providers must support every requested filter.')
  }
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
  if (Object.keys(raw).some(key => !INPUT_KEYS.has(key) && (detailed || key !== 'requestId'))) {
    throw invalidRequest('unknown search option')
  }

  // 详细模式可从点名源推断领域。没有实现通用网页搜索时不能替调用者改为论文搜索。
  let domain = raw['domain']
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
  const query = queryRaw.trim()
  if (query === '') {
    throw invalidRequest('query must not be blank')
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

  return { query, domain: normalizedDomain, limit, providers, signal, detailed, ...normalizeFilters(raw, providers) }
}
