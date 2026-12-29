// CommonJS 公开入口。ESM 入口（esm.mts）默认导入本文件并重导出同一实现，
// 两个入口的构造函数与异常类保持同一对象，instanceof 跨入口可用。
export { SouWen } from './client.js'
export { SouWenError } from './errors.js'
export { createFetchTransport, type ApiFetch } from './transport/nodeFetch.js'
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
