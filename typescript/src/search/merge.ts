import type { ProviderItem, ProviderPage } from '../providers/provider.js'
import type { SourceId } from '../types.js'

/**
 * 合并与排序，对照 `src/souwen/modules/search/application/orchestration.py` 的
 * `_merge_items`、`_same_result`、`_stable_identifiers`、`_normalized_title_year`。
 * 按原先选源顺序归并，不依赖网络返回先后或机器区域排序。
 */

const RRF_K = 60

/** 合并后的条目：保留首条记录的展示字段，补充标识符与去重后的来源。 */
export interface MergedItem {
  id: string
  title: string
  url: string | null
  snippet: string
  rank: number
  providers: SourceId[]
  identifiers: { scheme: string, value: string }[]
  authors: string[]
  year: number | null
}

export interface MergePage {
  priority: number
  page: ProviderPage
}

interface Aggregate {
  item: ProviderItem
  score: number
  priority: number
  localRank: number
  canonicalId: string
  providers: SourceId[]
}

function stableIdentifierKey(scheme: string, value: string): string {
  // Python casefold 与 JS toLowerCase 在个别非 ASCII 字符上有差异，见 compatibility.md。
  return `${scheme.toLowerCase()}\u0000${value.trim().toLowerCase()}`
}

function stableIdentifiers(item: ProviderItem): Set<string> {
  const keys = new Set<string>()
  for (const identifier of item.identifiers) {
    keys.add(stableIdentifierKey(identifier.scheme, identifier.value))
  }
  return keys
}

function doiValues(item: ProviderItem): Set<string> {
  const values = new Set<string>()
  for (const identifier of item.identifiers) {
    if (identifier.scheme.toLowerCase() === 'doi') {
      values.add(identifier.value.trim().toLowerCase())
    }
  }
  return values
}

/** 稳定标识符、URL、再到规范化题名/年份的去重顺序；DOI 冲突优先。 */
export function sameResult(left: ProviderItem, right: ProviderItem): boolean {
  const leftDois = doiValues(left)
  const rightDois = doiValues(right)
  if (leftDois.size > 0 && rightDois.size > 0) {
    for (const value of leftDois) {
      if (rightDois.has(value)) return true
    }
    return false
  }
  const leftKeys = stableIdentifiers(left)
  const rightKeys = stableIdentifiers(right)
  for (const key of leftKeys) {
    if (rightKeys.has(key)) return true
  }
  if (left.url !== null && right.url !== null && left.url === right.url) return true
  if (left.url && right.url && !left.year) return false
  if (left.authors.length > 0 && right.authors.length > 0) {
    if (left.authors[0]!.toLowerCase() !== right.authors[0]!.toLowerCase()) return false
  }
  return normalizedTitleYear(left) === normalizedTitleYear(right)
}

function normalizedTitleYear(item: ProviderItem): string {
  // Python 返回 (title, year) 元组比较；序列化时加分隔符避免歧义。
  const title = item.title.toLowerCase().split(/\s+/).filter(Boolean).join(' ')
  return `${JSON.stringify(title)}\u0000${item.year === null ? 'null' : String(item.year)}`
}

export function mergeProviderPages(pages: readonly MergePage[]): MergedItem[] {
  const aggregates: Aggregate[] = []
  for (const { priority, page } of pages) {
    for (const [position, item] of page.items.entries()) {
      const localRank = item.rank ?? position + 1
      const contribution = 1 / (RRF_K + localRank)
      let aggregate: Aggregate | undefined
      for (const candidate of aggregates) {
        if (sameResult(candidate.item, item)) {
          aggregate = candidate
          break
        }
      }
      if (aggregate === undefined) {
        aggregates.push({
          item,
          score: contribution,
          priority,
          localRank,
          canonicalId: item.id,
          providers: [item.provider],
        })
        continue
      }
      // 首条记录缺少的标识符由后续记录补齐，避免第三条跨 DOI 误合并。
      const mergedIdentifiers = [...aggregate.item.identifiers]
      for (const identifier of item.identifiers) {
        if (
          !mergedIdentifiers.some(
            (existing) =>
              existing.scheme === identifier.scheme && existing.value === identifier.value,
          )
        ) {
          mergedIdentifiers.push(identifier)
        }
      }
      aggregate.item = { ...aggregate.item, identifiers: mergedIdentifiers }
      aggregate.score += contribution
      aggregate.priority = Math.min(aggregate.priority, priority)
      aggregate.localRank = Math.min(aggregate.localRank, localRank)
      if (!aggregate.providers.includes(item.provider)) {
        aggregate.providers.push(item.provider)
      }
    }
  }
  aggregates.sort((left, right) => {
    if (left.score !== right.score) return right.score - left.score
    if (left.priority !== right.priority) return left.priority - right.priority
    if (left.localRank !== right.localRank) return left.localRank - right.localRank
    if (left.canonicalId !== right.canonicalId) {
      return left.canonicalId < right.canonicalId ? -1 : 1
    }
    return 0
  })
  return aggregates.map((aggregate, index) => ({
    id: aggregate.item.id,
    title: aggregate.item.title,
    url: aggregate.item.url,
    snippet: aggregate.item.snippet,
    rank: index + 1,
    providers: aggregate.providers,
    identifiers: aggregate.item.identifiers,
    authors: aggregate.item.authors,
    year: aggregate.item.year,
  }))
}
