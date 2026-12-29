import type { Domain, SourceId } from '../types.js'
import { crossrefProvider } from './crossref/source.js'
import { openalexProvider } from './openalex/source.js'
import { ietfProvider } from './ietf/source.js'
import { githubProvider } from './github/source.js'
import { dataciteProvider } from './datacite/source.js'
import { zenodoProvider } from './zenodo/source.js'
import { huggingfaceProvider } from './huggingface/source.js'
import { ericProvider } from './eric/source.js'
import { europepmcProvider } from './europepmc/source.js'
import { halProvider } from './hal/source.js'
import { ostiProvider } from './osti/source.js'
import { openaireProvider } from './openaire/source.js'
import { figshareProvider } from './figshare/source.js'
import { doajProvider } from './doaj/source.js'
import { arxivProvider } from './arxiv/source.js'
import { pubmedProvider } from './pubmed/source.js'
import { iacrProvider } from './iacr/source.js'
import { stackoverflowProvider } from './stackoverflow/source.js'
import { openLibraryProvider } from './open_library/source.js'
import { libraryOfCongressProvider } from './library_of_congress/source.js'
import { internetArchiveProvider } from './internet_archive/source.js'
import { wikipediaProvider } from './wikipedia/source.js'
import { googleNewsProvider } from './google_news/source.js'
import { bingNewsProvider } from './bing_news/source.js'
import { duckduckgoNewsProvider } from './duckduckgo_news/source.js'
import { baiduProvider } from './baidu/source.js'
import { so360Provider } from './so360/source.js'
import { braveProvider } from './brave/source.js'
import { yahooProvider } from './yahoo/source.js'
import { yahooJapanProvider } from './yahoo_japan/source.js'
import { juejinProvider } from './juejin/source.js'
import { coolapkProvider } from './coolapk/source.js'
import { epoOpsProvider } from './epo_ops/source.js'
import { patentsviewProvider } from './patentsview/source.js'
import { searxngProvider } from './searxng/source.js'
import { usptoOdpProvider } from './uspto_odp/source.js'
import { youtubeProvider } from './youtube/source.js'
import type { SearchProviderDeclaration } from './provider.js'

/**
 * 唯一的静态注册表。来源在一个文件里显式导入和注册，不做动态拼接模块名、
 * 递归扫描或运行时下载。选源与调度器只消费声明，不按来源 ID 写业务分支。
 */

const SEARCH_PROVIDERS: readonly SearchProviderDeclaration[] = [
  crossrefProvider,
  openalexProvider,
  ietfProvider,
  githubProvider,
  dataciteProvider,
  zenodoProvider,
  huggingfaceProvider,
  ericProvider,
  europepmcProvider,
  halProvider,
  ostiProvider,
  openaireProvider,
  figshareProvider,
  doajProvider,
  arxivProvider,
  pubmedProvider,
  iacrProvider,
  stackoverflowProvider,
  openLibraryProvider,
  libraryOfCongressProvider,
  internetArchiveProvider,
  wikipediaProvider,
  googleNewsProvider,
  bingNewsProvider,
  duckduckgoNewsProvider,
  baiduProvider,
  so360Provider,
  braveProvider,
  yahooProvider,
  yahooJapanProvider,
  juejinProvider,
  coolapkProvider,
  epoOpsProvider,
  patentsviewProvider,
  searxngProvider,
  usptoOdpProvider,
  youtubeProvider,
]

const PROVIDERS_BY_ID: ReadonlyMap<string, SearchProviderDeclaration> = new Map(
  SEARCH_PROVIDERS.map((provider) => [provider.id, provider]),
)

/** 已实现且可查询的来源清单；capabilities 由它派生。 */
export const SEARCH_SOURCE_IDS: readonly SourceId[] = SEARCH_PROVIDERS.map(
  (provider) => provider.id,
)

export function getSearchProvider(id: string): SearchProviderDeclaration | undefined {
  return PROVIDERS_BY_ID.get(id)
}

/**
 * 领域默认顺序：保留已有领域的出网范围，新领域参照 Python 顺序。
 * 仅点名来源（optInOnly）不出现在默认顺序中。
 */
export function defaultSearchOrder(domain: Domain): SearchProviderDeclaration[] {
  return SEARCH_PROVIDERS.filter(
    (provider) => provider.domains.includes(domain) && !provider.optInOnly,
  ).sort((left, right) => left.defaultPriority - right.defaultPriority)
}
