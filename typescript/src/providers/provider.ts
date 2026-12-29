import type { ApiReply, Domain, SearchFilters, SearchMetadata, SourceId } from '../types.js'

/** 来源适配器解析出的规范化条目；合并前的内部形态。 */
export interface ProviderItem {
  id: string
  title: string
  url: string | null
  /** 空串表示无摘要；公开投影时转成 null。 */
  snippet: string
  /** 源内名次；缺省时合并按位置计数。 */
  rank: number | null
  provider: SourceId
  identifiers: { scheme: string, value: string }[]
  authors: string[]
  year: number | null
  /** 仅供旧模式展示，不参与去重或元数据补全。 */
  legacyYear?: number
  metadata?: Partial<SearchMetadata>
}

export interface ProviderPage {
  items: ProviderItem[]
  /** 有依据的上游命中总量；无字段或字段非法时为 null（表现为 unknown）。 */
  total: number | null
  totalRelation: 'eq' | 'gte' | 'estimate' | null
  backoffSeconds?: number
  incompleteResults?: boolean
  droppedRecords?: number
  /** 来源协议明确允许的补查，沿用本次调用的预算，最多一次。 */
  followUp?: ApiRequestSpec
}

export interface ProviderQueryInput extends SearchFilters {
  query: string
  limit: number
}

export interface ApiRequestSpec {
  url: string
  headers: Record<string, string>
  method?: 'GET' | 'POST'
  body?: string
  mediaType: 'json' | 'xml' | 'html'
  /** 部分固定接口用 text/plain 交付 JSON。仍须通过相同的 JSON 结构校验。 */
  allowPlainJson?: boolean
  /** 二次请求可在本次调用内保留首个响应的计数与标识。 */
  parse?(reply: ApiReply): ProviderPage
}

/**
 * 来源声明与解析逻辑。选源与调度器只消费该声明，不按具体来源 ID 写业务分支。
 * 新增来源在一个包内新增一个 source.ts 并显式加入静态注册表。
 */
export interface SearchProviderDeclaration {
  readonly id: SourceId
  readonly domains: readonly Domain[]
  /** 领域内默认顺序，与 Python YAML 优先级一致（小者优先）。 */
  readonly defaultPriority: number
  /** 只有点名时选用（如 ietf）。 */
  readonly optInOnly: boolean
  /** 上游是否声明可采信的命中总量字段。 */
  readonly reportsTotals: boolean
  readonly requiresTransport?: boolean
  readonly followUpEndpoint?: string
  readonly acceptsPath?: (url: URL) => boolean
  readonly searchFilters?: readonly (keyof SearchFilters)[]
  buildRequest(input: ProviderQueryInput): ApiRequestSpec
  /** 解析响应并投影为内部条目；结构畸形时抛出 InvalidUpstreamError。 */
  parseReply(reply: ApiReply, limit: number, query?: string): ProviderPage | Promise<ProviderPage>
  /** 识别来源特有的限流信号。返回 undefined 时继续使用通用 HTTP 分类。 */
  rateLimit?(
    reply: ApiReply,
    retryAfterSeconds: number | undefined,
    nowMs: number,
  ): { retryAfterSeconds?: number } | undefined
}

/** 上游响应不符合原解析规则时抛出；对应 Python 的 INVALID_UPSTREAM_RESPONSE。 */
export class InvalidUpstreamError extends Error {
  constructor(message: string) {
    super(message)
    this.name = 'InvalidUpstreamError'
  }
}

/** 适配器在传输边界之前的输入或上游不变量破坏时抛出，用于单条丢弃。 */
export class ItemParseError extends Error {
  constructor(message: string) {
    super(message)
    this.name = 'ItemParseError'
  }
}

export function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

export function requireRecord(value: unknown): Record<string, unknown> {
  if (!isRecord(value)) throw new InvalidUpstreamError('expected an object')
  return value
}

export function jsonObject(reply: ApiReply): Record<string, unknown> {
  let data: unknown
  try {
    data = JSON.parse(new TextDecoder('utf-8', { fatal: true }).decode(reply.body))
  } catch {
    throw new InvalidUpstreamError('expected a JSON response')
  }
  return requireRecord(data)
}

export function reportedCount(value: unknown): number | null {
  return typeof value === 'number' && Number.isInteger(value) && value >= 0 ? value : null
}
