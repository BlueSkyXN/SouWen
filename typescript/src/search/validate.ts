import { SouWenError } from '../errors.js'
import type { Domain, SearchInput, SourceId } from '../types.js'

/** 输入校验与归一化，对照 Python `SearchRequest` 的字段约束。 */

export const DOMAIN_IDS: readonly Domain[] = ['paper', 'code']

export const QUERY_MAX_CODE_POINTS = 4096
export const LIMIT_MIN = 1
export const LIMIT_MAX = 100
export const DEFAULT_LIMIT = 8

export interface NormalizedSearchInput {
  query: string
  domain: Domain
  limit: number
  /** null 表示按领域默认顺序。 */
  providers: readonly SourceId[] | null
  signal: AbortSignal | undefined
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

  // domain 显式必填；未实现的领域返回 unsupported_capability，禁止自动改领域。
  const domain = raw['domain']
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
    if (limitRaw < LIMIT_MIN || limitRaw > LIMIT_MAX) {
      throw invalidRequest(`limit must be between ${LIMIT_MIN} and ${LIMIT_MAX}`)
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
    providers = providersRaw as readonly SourceId[]
  }

  const signal = raw['signal']
  if (signal !== undefined && !(signal instanceof AbortSignal)) {
    throw invalidRequest('signal must be an AbortSignal')
  }

  return { query, domain: normalizedDomain, limit, providers, signal }
}
