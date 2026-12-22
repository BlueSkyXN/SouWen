import type { Domain, SourceId } from '../types.js'
import { crossrefProvider } from './crossref/source.js'
import { openalexProvider } from './openalex/source.js'
import { ietfProvider } from './ietf/source.js'
import { githubProvider } from './github/source.js'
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
 * 领域默认顺序：Python 默认候选顺序与 TS 已实现集合的交集。
 * 仅点名来源（optInOnly）不出现在默认顺序中。
 */
export function defaultSearchOrder(domain: Domain): SearchProviderDeclaration[] {
  return SEARCH_PROVIDERS.filter(
    (provider) => provider.domains.includes(domain) && !provider.optInOnly,
  ).sort((left, right) => left.defaultPriority - right.defaultPriority)
}
