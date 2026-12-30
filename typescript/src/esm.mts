// ESM 入口：默认导入 CommonJS 实现，重导出同一构造函数与类型。
// 两个入口的同一异常必须能跨入口通过 instanceof。
import api from './index.js'

export const SouWen = api.SouWen
export const SouWenError = api.SouWenError
export const createFetchTransport = api.createFetchTransport
export type { ApiFetch } from './transport/nodeFetch.js'

/** 实例类型别名：业务代码可写 `let client: SouWen`。 */
export type SouWen = InstanceType<typeof api.SouWen>
export type SouWenError = InstanceType<typeof api.SouWenError>

export type {
  ApiReply,
  ApiRequest,
  ApiTransport,
  DetailedFetchResult,
  DetailedSearchInput,
  DetailedSearchResult,
  Domain,
  ErrorCode,
  ExtractedArticle,
  Failure,
  FetchInput,
  FetchPage,
  HtmlExtractor,
  IdentifierInput,
  SearchMatch,
  SearchPlan,
  Message,
  RepositoryMetadata,
  SearchFilters,
  SearchHit,
  SearchInput,
  SearchItem,
  SearchMetadata,
  SearchResult,
  SouWenOptions,
  SourceId,
} from './types.js'
