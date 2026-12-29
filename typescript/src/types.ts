/**
 * 公共类型。TS 公开字段使用 camelCase；来源 ID、领域名与错误值保留 Python 拼写。
 * 只公开稳定字段，不透传上游原始对象。
 */

/** 需要专用传输的自建实例或认证来源。 */
export type ConfiguredSource = 'epo_ops' | 'patentsview' | 'searxng' | 'uspto_odp' | 'youtube'
export type SourceId = ConfiguredSource | 'crossref' | 'openalex' | 'ietf' | 'github'
  | 'datacite' | 'zenodo' | 'huggingface' | 'eric' | 'europepmc' | 'hal'
  | 'osti' | 'openaire' | 'figshare' | 'doaj' | 'arxiv' | 'pubmed'
  | 'iacr' | 'stackoverflow' | 'open_library' | 'library_of_congress' | 'internet_archive' | 'wikipedia'
  | 'google_news' | 'bing_news' | 'duckduckgo_news' | 'baidu' | 'so360' | 'brave'
  | 'yahoo' | 'yahoo_japan' | 'juejin' | 'coolapk'

/** 查询领域。各领域的可用来源由注册表声明。 */
export type Domain = 'paper' | 'code' | 'book' | 'wiki' | 'news' | 'web' | 'community' | 'patent' | 'videos'

export interface SearchFilters {
  language?: string
  yearFrom?: number
  yearTo?: number
  openAccess?: boolean
  resourceType?: string
}

export interface SearchInput extends SearchFilters {
  /** 检索文本；先检查原始长度（1–4096 个码点）再去除首尾空白，空白文本拒绝。 */
  query: string
  /** 显式必填；未实现的领域返回 `unsupported_capability`。 */
  domain: Domain
  /** 结果条数，默认 8，范围 1–100 的整数。 */
  limit?: number
  /** 点名来源；须非空、无重复且与领域相符。缺省按领域默认顺序。 */
  providers?: readonly SourceId[]
  /** 详细模式与 CLI、HTTP 共享 1–50 条的范围。 */
  detailed?: boolean
  /** 取消信号；取消后立即中止请求并返回 `cancelled`。 */
  signal?: AbortSignal
}

export type DetailedSearchInput = { detailed: true } & (
  SearchInput | (Omit<SearchInput, 'domain'> & { providers: readonly SourceId[] })
)

export interface Message {
  code: 'partial_results' | 'early_stop' | 'more_matches' | 'result_limit' | 'no_results'
    | 'incomplete_results' | 'records_dropped'
    | 'archive_snapshot' | 'low_quality' | 'source_truncated' | 'more_content'
  level: 'info' | 'warning'
  message: string
}

export interface RepositoryMetadata {
  stars: number | null
  forks: number | null
  programmingLanguage: string | null
  updatedAt: string | null
  license: string | null
  topics: string[]
  archived: boolean | null
}

export interface SearchMetadata {
  resourceType: string | null
  language: string | null
  openAccess: boolean | null
  citationCount: number | null
  journal: string | null
  publisher: string | null
  publishedDate: string | null
  repository: RepositoryMetadata | null
}

export interface SearchItem {
  id: string
  title: string
  /** 仅保留可用的 HTTP(S) 结果链接，渲染为普通文本。 */
  url: string | null
  snippet: string | null
  /** 合并排序后从 1 开始的名次。 */
  rank: number
  /** 贡献本条结果的来源，按首次出现去重。 */
  sources: SourceId[]
  identifiers: { scheme: string, value: string }[]
  authors: string[]
  year: number | null
}

export type ErrorCode =
  | 'invalid_request'
  | 'unsupported_capability'
  | 'policy_blocked'
  | 'rate_limited'
  | 'provider_timeout'
  | 'deadline_exceeded'
  | 'provider_unavailable'
  | 'invalid_upstream_response'
  | 'cancelled'
  | 'payload_too_large'
  | 'unsupported_media_type'

export interface Failure {
  provider: SourceId
  code: ErrorCode
  retryAfterSeconds?: number | null
}

export interface SearchResult {
  items: SearchItem[]
  meta: {
    requested: SourceId[]
    succeeded: SourceId[]
    failed: Failure[]
    /** 至少一个源成功时 `partial` 由 `failed.length > 0` 决定。 */
    partial: boolean
  }
  /** 只列成功源；`matched` 是有依据的上游命中量，不能跨源相加。 */
  counts: {
    provider: SourceId
    /** 该源合并前的本页条数。 */
    returned: number
    matched: number | null
    status: 'reported' | 'unknown' | 'unsupported'
    relation: 'eq' | 'gte' | 'estimate' | null
  }[]
}

export interface SearchHit extends SearchItem {
  metadata: SearchMetadata
  /** 首条记录缺失、由其他记录补全的字段名及其来源。 */
  fieldSources: Record<string, SourceId>
  citationCounts: Partial<Record<SourceId, number>>
}

export interface DetailedSearchResult extends SearchResult {
  items: SearchHit[]
  meta: Omit<SearchResult['meta'], 'failed'> & {
    domain: Domain
    limit: number
    attempted: SourceId[]
    failed: (Failure & { retryAfterSeconds: number | null })[]
    skipped: SourceId[]
    cancelled: SourceId[]
  }
  stats: {
    received: number
    unique: number
    duplicates: number
    returned: number
    omitted: number
    durationMs: number
  }
  messages: Message[]
}

export type FetchProvider = 'builtin-fetch' | 'arxiv_fulltext' | 'jina_reader' | 'wayback'

export interface FetchInput {
  url: string
  maxChars?: number
  start?: number
  provider?: FetchProvider
  detailed?: boolean
  signal?: AbortSignal
}

export interface DetailedFetchResult extends FetchPage {
  meta: {
    requestedUrl: string
    attempted: string[]
    cached: false
    partial: boolean
    quality: 'high' | 'low'
    format: 'text' | 'markdown' | null
    mediaType: string
    charset: string | null
    retrievedAt: string
    author: string | null
    publishedDate: string | null
    language: string | null
    siteName: string | null
    archived: boolean
    archivedAt: string | null
    archiveUrl: string | null
  }
  stats: { returnedChars: number, durationMs: number }
  messages: Message[]
}

export interface FetchPage {
  title: string | null
  url: string
  content: string
  totalChars: number
  start: number
  nextStart: number | null
  truncated: boolean
  egress: 'direct'
  sources: string[]
}

/**
 * 注入式 API 传输边界。只接收验证后的固定来源请求；宿主适配器须兑现取消、
 * 大小限制和禁止自动跳转。离线测试在此处注入固定响应。
 */
export interface ApiRequest {
  readonly provider: SourceId
  readonly url: string
  readonly method: 'GET' | 'POST'
  readonly body?: string
  readonly headers: Readonly<Record<string, string>>
  readonly signal: AbortSignal
  readonly maxBytes: number
}

export interface ApiReply {
  status: number
  /** 头名称统一小写，只保留类型、状态解释和限流需要的字段。 */
  headers: Readonly<Record<string, string>>
  body: Uint8Array
}

export type ApiTransport = (request: ApiRequest) => Promise<ApiReply>

/** 对已经下载并通过基础检查的 HTML 做本地提取。返回 null 时使用内置正文。 */
export type HtmlExtractor = (input: {
  readonly html: string
  readonly url: string
  readonly signal: AbortSignal
}) => ExtractedArticle | null | Promise<ExtractedArticle | null>

export interface ExtractedArticle {
  /** 省略时沿用基础标题，null 表示没有标题。 */
  title?: string | null
  content: string
}

export interface SouWenOptions {
  /** 总预算毫秒数，有限正整数，默认 25000。 */
  timeoutMs?: number
  /** 单源超时毫秒数，有限正整数，默认 10000。 */
  providerTimeoutMs?: number
  /** 缺省使用 Node 内置 fetch 的直连传输。 */
  apiTransport?: ApiTransport
  /** 各自建或鉴权来源单独授权。传输由宿主提供，负责固定实例、认证与连接策略。 */
  sourceTransports?: Partial<Record<ConfiguredSource, ApiTransport>>
  /** 显式允许通过独立直连读取公开静态网页和纯文本。默认关闭。 */
  allowPublicFetch?: boolean
  /** 额外授权的正文来源。Jina 和 Wayback 会接收目标网址，必须逐次点名。 */
  additionalReaders?: readonly Exclude<FetchProvider, 'builtin-fetch'>[]
  /** 仅用于公开网页读取的可信 DNS 服务器 IP。省略时使用系统解析。 */
  fetchDnsServers?: readonly string[]
  /** 只处理 HTML，不改变网络传输，也不会自动启用网页读取。 */
  htmlExtractor?: HtmlExtractor
}
