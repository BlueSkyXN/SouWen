import { isIP } from 'node:net'
import { SouWenError } from './errors.js'
import { readers } from './fetch/readers.js'
import { fetchPublicPage } from './fetch/index.js'
import { getSearchProvider, SEARCH_SOURCE_IDS } from './providers/index.js'
import {
  createProviderHealthState,
  DEFAULT_MAX_BYTES,
  DEFAULT_PROVIDER_TIMEOUT_MS,
  DEFAULT_REQUEST_BUDGET_MS,
  runSearch,
  type ProviderHealthState,
  type SearchRunConfig,
} from './search/run.js'
import { createNodeApiTransport } from './transport/nodeFetch.js'
import type {
  ApiTransport,
  DetailedFetchResult,
  DetailedSearchInput,
  DetailedSearchResult,
  FetchInput,
  FetchProvider,
  FetchPage,
  HtmlExtractor,
  SearchFilters,
  SearchInput,
  SearchResult,
  SouWenOptions,
  SourceId,
} from './types.js'

/**
 * 面向使用者的实例。构造函数与导入过程不联网；`capabilities` 是本实例
 * 已实现且允许调用的来源列表，不探测网络。
 */

function positiveInteger(value: number | undefined, name: string): number | undefined {
  if (value === undefined) return undefined
  if (
    typeof value !== 'number' ||
    !Number.isInteger(value) ||
    value <= 0 ||
    !Number.isFinite(value)
  ) {
    throw new SouWenError('invalid_request', `${name} must be a positive integer of milliseconds`)
  }
  return value
}

export class SouWen {
  private readonly budgetMs: number
  private readonly providerTimeoutMs: number
  private readonly transport: ApiTransport
  private readonly enabled: ReadonlySet<SourceId>
  private readonly allowPublicFetch: boolean
  private readonly fetchSources: readonly FetchProvider[]
  private readonly fetchDnsServers?: readonly string[]
  private readonly htmlExtractor?: HtmlExtractor
  private readonly state: ProviderHealthState

  constructor(options: SouWenOptions = {}) {
    if (options === null || typeof options !== 'object' || Array.isArray(options)) {
      throw new SouWenError('invalid_request', 'options must be an object')
    }
    this.budgetMs = positiveInteger(options.timeoutMs, 'timeoutMs') ?? DEFAULT_REQUEST_BUDGET_MS
    this.providerTimeoutMs =
      positiveInteger(options.providerTimeoutMs, 'providerTimeoutMs') ?? DEFAULT_PROVIDER_TIMEOUT_MS
    if (options.apiTransport !== undefined && typeof options.apiTransport !== 'function') {
      throw new SouWenError('invalid_request', 'apiTransport must be a function')
    }
    const transport = options.apiTransport ?? createNodeApiTransport()
    const configured = new Map<SourceId, ApiTransport>()
    if (options.sourceTransports !== undefined) {
      const sources = options.sourceTransports
      if (!sources || typeof sources !== 'object' || Array.isArray(sources)) {
        throw new SouWenError('invalid_request', 'Provide a transport map keyed by source ID.')
      }
      for (const [id, send] of Object.entries(sources)) {
        const source = getSearchProvider(id)
        if (!source?.requiresTransport || typeof send !== 'function') {
          throw new SouWenError('invalid_request', 'Provide a dedicated transport for each configured source.')
        }
        configured.set(source.id, send)
      }
    }
    this.enabled = new Set(SEARCH_SOURCE_IDS.filter(id => !getSearchProvider(id)?.requiresTransport || configured.has(id)))
    this.transport = request => (configured.get(request.provider) ?? transport)(request)
    if (options.allowPublicFetch !== undefined && typeof options.allowPublicFetch !== 'boolean') {
      throw new SouWenError('invalid_request', 'allowPublicFetch must be a boolean')
    }
    if (options.fetchDnsServers !== undefined) {
      const servers = Array.isArray(options.fetchDnsServers) ? [...options.fetchDnsServers] : []
      if (!servers.length || servers.some(ip => typeof ip !== 'string' || !isIP(ip) || ip.includes('%'))) {
        throw new SouWenError('invalid_request', 'Set fetchDnsServers to a non-empty list of DNS server IP addresses.')
      }
      this.fetchDnsServers = servers
    }
    if (options.htmlExtractor !== undefined && typeof options.htmlExtractor !== 'function') {
      throw new SouWenError('invalid_request', 'htmlExtractor must be a function')
    }
    this.htmlExtractor = options.htmlExtractor
    this.allowPublicFetch = options.allowPublicFetch === true
    const extra = options.additionalReaders === undefined ? [] : options.additionalReaders
    if (!Array.isArray(extra) || extra.some(id => !readers.includes(id)) || (extra.length && !this.allowPublicFetch)) {
      throw new SouWenError('invalid_request', 'Enable public fetch and choose supported additional readers.')
    }
    this.fetchSources = this.allowPublicFetch ? ['builtin-fetch', ...readers.filter(id => extra.includes(id))] : []
    this.state = createProviderHealthState()
  }

  get capabilities(): {
    search: readonly SourceId[]
    fetch: readonly FetchProvider[]
    searchFilters: Readonly<Partial<Record<SourceId, readonly (keyof SearchFilters)[]>>>
  } {
    return {
      search: [...this.enabled],
      fetch: [...this.fetchSources],
      searchFilters: Object.fromEntries([...this.enabled].map(id => [
        id, [...(getSearchProvider(id)?.searchFilters ?? [])],
      ])),
    }
  }

  async search(input: DetailedSearchInput): Promise<DetailedSearchResult>
  async search(input: SearchInput): Promise<SearchResult>
  async search(input: SearchInput | DetailedSearchInput): Promise<SearchResult> {
    // performance.now() 是单调毫秒时钟：调度与限流状态不受系统时间回拨影响。
    const config: SearchRunConfig & { state: ProviderHealthState } = {
      budgetMs: this.budgetMs,
      providerTimeoutMs: this.providerTimeoutMs,
      transport: this.transport,
      enabled: this.enabled,
      maxBytes: DEFAULT_MAX_BYTES,
      now: () => performance.now(),
      state: this.state,
    }
    return runSearch(input, config)
  }

  async fetch(input: FetchInput & { detailed: true }): Promise<DetailedFetchResult>
  async fetch(input: FetchInput): Promise<FetchPage>
  async fetch(input: FetchInput): Promise<FetchPage> {
    if (!this.allowPublicFetch) {
      throw new SouWenError('unsupported_capability', 'Public page reading is disabled for this client')
    }
    // 固定 API 传输可能由宿主管理，不能将任意 URL 交给它。
    return fetchPublicPage(input, this.budgetMs, this.htmlExtractor, this.fetchDnsServers, this.fetchSources)
  }
}
